import os
import sqlite3
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parents[1] / "apiwatch.db"


def db_path() -> Path:
    """Read on every call so tests can point each test at its own file with APIWATCH_DB_PATH."""
    return Path(os.environ.get("APIWATCH_DB_PATH", DEFAULT_DB))


def connect():
    db = sqlite3.connect(db_path())
    db.row_factory = sqlite3.Row
    db.executescript(
        """CREATE TABLE IF NOT EXISTS endpoints(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,url TEXT NOT NULL,method TEXT NOT NULL,timeout REAL NOT NULL,created_at TEXT NOT NULL); CREATE TABLE IF NOT EXISTS checks(id INTEGER PRIMARY KEY AUTOINCREMENT,endpoint_id INTEGER NOT NULL,timestamp TEXT NOT NULL,status_code INTEGER,response_time_ms REAL,success INTEGER NOT NULL,error_message TEXT,FOREIGN KEY(endpoint_id) REFERENCES endpoints(id) ON DELETE CASCADE); CREATE INDEX IF NOT EXISTS idx_checks_endpoint_time ON checks(endpoint_id,timestamp DESC);"""
    )
    return db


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
