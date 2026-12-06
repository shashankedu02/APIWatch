"""Fill a fresh database with clearly labelled DEMO data for screenshots. Never run it against a database you care about.

    APIWATCH_DB_PATH=/tmp/demo.db python scripts/seed_demo.py

Every endpoint name starts with DEMO and every URL is on example.com. The checks are synthetic (generated, not measured).
"""

from __future__ import annotations

import os
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from app import database  # noqa: E402

DEMO = [
    ("DEMO payments API", "https://example.com/payments/health", 0.99, 90),
    ("DEMO search service", "https://example.com/search/ping", 0.97, 140),
    ("DEMO login service", "https://example.com/auth/status", 1.0, 60),
    ("DEMO reports (slow)", "https://example.com/reports/health", 0.93, 420),
    ("DEMO legacy gateway (down)", "https://example.com/legacy/health", 0.0, 0),
]


def main() -> None:
    if not os.environ.get("APIWATCH_DB_PATH"):
        sys.exit("Set APIWATCH_DB_PATH to a throw-away file first.")
    rng = random.Random(7)
    now = datetime.now(timezone.utc)
    with database.connect() as db:
        for name, url, up, base in DEMO:
            eid = db.execute(
                "INSERT INTO endpoints(name,url,method,timeout,created_at,interval_seconds) VALUES(?,?,?,?,?,?)", (name, url, "GET", 5, (now - timedelta(days=2)).isoformat(), 60)
            ).lastrowid
            for i in range(72, 0, -1):
                ok = rng.random() < up
                when = (now - timedelta(minutes=20 * i)).isoformat()
                db.execute(
                    "INSERT INTO checks(endpoint_id,timestamp,status_code,response_time_ms,success,error_message) VALUES(?,?,?,?,?,?)",
                    (eid, when, 200 if ok else 503, round(base * rng.uniform(0.7, 1.5), 2) if ok else None, int(ok), None if ok else "HTTP 503"),
                )
            if up == 0.0:
                stamp = (now - timedelta(hours=1)).isoformat()
                db.execute("INSERT INTO alert_events(endpoint_id,kind,created_at,updated_at,attempts,delivered) VALUES(?,?,?,?,1,1)", (eid, "down", stamp, stamp))
    print(f"seeded {len(DEMO)} DEMO endpoints")


if __name__ == "__main__":
    main()
