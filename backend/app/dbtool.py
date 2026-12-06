"""Back up and restore the APIWatch database.

    python -m app.dbtool backup backup.db            # a consistent copy, safe while APIWatch is running
    python -m app.dbtool restore backup.db [--force] # replace the live database; stop APIWatch first

`backup` refuses to overwrite a file. `restore` checks the backup (integrity, schema version, required tables) before touching anything, writes
to a temporary file next to the live database and swaps it in atomically, and refuses to replace a database that already holds endpoints unless
`--force` is given. Only the standard library is used.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

from . import database

REQUIRED_TABLES = {"endpoints", "checks", "alert_events"}


class ToolError(Exception):
    pass


def backup(dest: Path) -> Path:
    dest = Path(dest)
    if dest.exists():
        raise ToolError(f"{dest} already exists; choose a new name.")
    with database.connect() as live:  # also creates and migrates the live file if it does not exist yet
        out = sqlite3.connect(dest)
        try:
            live.backup(out)
        finally:
            out.close()
    return dest


def check_backup(src: Path) -> int:
    """Return the number of endpoints in a valid backup, or raise ToolError."""
    src = Path(src)
    if not src.is_file():
        raise ToolError(f"{src} is not a file.")
    try:
        conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
        try:
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ToolError("The backup failed SQLite's integrity check.")
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not REQUIRED_TABLES <= tables:
                raise ToolError(f"The file is not an APIWatch database (missing {sorted(REQUIRED_TABLES - tables)}).")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version > database.SCHEMA_VERSION:
                raise ToolError(f"The backup has schema version {version}; this APIWatch understands up to {database.SCHEMA_VERSION}.")
            return conn.execute("SELECT COUNT(*) FROM endpoints").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        raise ToolError(f"The file is not a readable SQLite database: {exc}") from exc


def restore(src: Path, force: bool = False) -> Path:
    check_backup(src)
    live = database.db_path()
    if live.exists() and not force:
        with database.connect() as db:
            if db.execute("SELECT COUNT(*) FROM endpoints").fetchone()[0]:
                raise ToolError("The live database already holds endpoints. Restoring replaces them; use --force if that is what you want.")
    live.parent.mkdir(parents=True, exist_ok=True)
    tmp = live.with_name(live.name + ".restore-tmp")
    tmp.unlink(missing_ok=True)
    source = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    target = sqlite3.connect(tmp)
    try:
        source.backup(target)
    finally:
        source.close()
        target.close()
    for suffix in ("-wal", "-shm"):
        Path(str(live) + suffix).unlink(missing_ok=True)  # stale journals of the replaced file must not be applied to the new one
    os.replace(tmp, live)
    with database.connect() as db:  # opens the restored file once so an older backup is migrated now
        db.execute("SELECT 1")
    return live


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="apiwatch-db")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("backup").add_argument("file")
    r = sub.add_parser("restore")
    r.add_argument("file")
    r.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "backup":
            print(f"backup written to {backup(Path(args.file))}")
        else:
            print(f"restored into {restore(Path(args.file), args.force)}")
    except ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
