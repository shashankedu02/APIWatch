import os
import sqlite3
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parents[1] / "apiwatch.db"


def db_path() -> Path:
    """Read on every call so tests can point each test at its own file with APIWATCH_DB_PATH."""
    return Path(os.environ.get("APIWATCH_DB_PATH", DEFAULT_DB))


SCHEMA_VERSION = 2  # 0: first release; 1: + interval_seconds; 2: + webhook_url (also recorded in PRAGMA user_version)


class SchemaTooNew(RuntimeError):
    """The file was written by a newer APIWatch. Running on it could corrupt or hide data, so it is refused."""


def connect():
    db = sqlite3.connect(db_path())
    db.row_factory = sqlite3.Row
    db.executescript(
        """CREATE TABLE IF NOT EXISTS endpoints(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,url TEXT NOT NULL,method TEXT NOT NULL,timeout REAL NOT NULL,created_at TEXT NOT NULL); CREATE TABLE IF NOT EXISTS checks(id INTEGER PRIMARY KEY AUTOINCREMENT,endpoint_id INTEGER NOT NULL,timestamp TEXT NOT NULL,status_code INTEGER,response_time_ms REAL,success INTEGER NOT NULL,error_message TEXT,FOREIGN KEY(endpoint_id) REFERENCES endpoints(id) ON DELETE CASCADE); CREATE INDEX IF NOT EXISTS idx_checks_endpoint_time ON checks(endpoint_id,timestamp DESC); CREATE TABLE IF NOT EXISTS alert_events(id INTEGER PRIMARY KEY AUTOINCREMENT,endpoint_id INTEGER NOT NULL,kind TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,delivered INTEGER NOT NULL DEFAULT 0,abandoned INTEGER NOT NULL DEFAULT 0,last_error TEXT,FOREIGN KEY(endpoint_id) REFERENCES endpoints(id) ON DELETE CASCADE);"""
    )
    _migrate(db)
    return db


def _migrate(db) -> None:
    """Add the columns introduced after the first release. Old databases keep working; existing rows get NULL (manual checks only, no webhook)."""
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        db.close()
        raise SchemaTooNew(f"This database has schema version {version}; this APIWatch understands up to {SCHEMA_VERSION}. Upgrade APIWatch or restore an older backup.")
    have = {r["name"] for r in db.execute("PRAGMA table_info(endpoints)")}
    if "interval_seconds" not in have:
        db.execute("ALTER TABLE endpoints ADD COLUMN interval_seconds INTEGER")
    if "webhook_url" not in have:
        db.execute("ALTER TABLE endpoints ADD COLUMN webhook_url TEXT")
    if version != SCHEMA_VERSION:
        db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")  # an int constant, never user input
        db.commit()


def row(row):
    return dict(row) if row else None


def endpoint(id):
    with connect() as db:
        return row(db.execute("SELECT * FROM endpoints WHERE id=?", (id,)).fetchone())


def endpoints():
    with connect() as db:
        return [
            row(x)
            for x in db.execute(
                "SELECT e.*,c.status_code,c.response_time_ms,c.success,c.timestamp last_checked FROM endpoints e LEFT JOIN checks c ON c.id=(SELECT id FROM checks WHERE endpoint_id=e.id ORDER BY timestamp DESC LIMIT 1) ORDER BY e.id DESC"
            )
        ]


def history(id=None):
    with connect() as db:
        sql = "SELECT c.*,e.name endpoint_name FROM checks c JOIN endpoints e ON e.id=c.endpoint_id"
        args = ()
        if id:
            sql += " WHERE endpoint_id=?"
            args = (id,)
        return [row(x) for x in db.execute(sql + " ORDER BY timestamp DESC LIMIT 200", args)]


STATS_MAX_CHECKS = 20000  # newest checks read for statistics; keeps the work bounded


def checks_for(id: int, limit: int = STATS_MAX_CHECKS):
    with connect() as db:
        return [row(x) for x in db.execute("SELECT * FROM checks WHERE endpoint_id=? ORDER BY timestamp DESC LIMIT ?", (id, limit))]


def retention_days() -> float | None:
    """APIWATCH_RETENTION_DAYS: delete checks older than this many days. Unset or invalid means keep everything."""
    raw = os.environ.get("APIWATCH_RETENTION_DAYS")
    try:
        days = float(raw) if raw else None
    except ValueError:
        return None
    return days if days and days > 0 else None


def prune(days: float, now=None) -> int:
    """Delete checks older than `days`. Returns how many were deleted."""
    from datetime import datetime, timedelta, timezone

    cutoff = ((now or datetime.now(timezone.utc)) - timedelta(days=days)).isoformat()
    with connect() as db:
        # Compare parsed times, not strings: isoformat() drops the fraction when it is zero.
        stale = [r["id"] for r in db.execute("SELECT id, timestamp FROM checks") if datetime.fromisoformat(r["timestamp"]) < datetime.fromisoformat(cutoff)]
        db.executemany("DELETE FROM checks WHERE id=?", [(i,) for i in stale])
        return len(stale)


def last_alert(endpoint_id: int):
    with connect() as db:
        return row(db.execute("SELECT * FROM alert_events WHERE endpoint_id=? ORDER BY id DESC LIMIT 1", (endpoint_id,)).fetchone())


def record_alert(endpoint_id: int, kind: str, now: str) -> int:
    with connect() as db:
        return db.execute("INSERT INTO alert_events(endpoint_id,kind,created_at,updated_at) VALUES(?,?,?,?)", (endpoint_id, kind, now, now)).lastrowid


def update_alert(alert_id: int, *, delivered: bool, error: str | None, abandoned: bool, now: str) -> None:
    with connect() as db:
        db.execute("UPDATE alert_events SET attempts=attempts+1,delivered=?,last_error=?,abandoned=?,updated_at=? WHERE id=?", (int(delivered), error, int(abandoned), now, alert_id))


def alerts_for(endpoint_id: int, limit: int = 50):
    with connect() as db:
        return [row(x) for x in db.execute("SELECT * FROM alert_events WHERE endpoint_id=? ORDER BY id DESC LIMIT ?", (endpoint_id, limit))]


def mark_abandoned(alert_id: int, now: str) -> None:
    with connect() as db:
        db.execute("UPDATE alert_events SET abandoned=1,updated_at=? WHERE id=?", (now, alert_id))
