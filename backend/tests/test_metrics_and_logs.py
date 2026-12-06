"""Metrics expose ids and counts only; logs and stored errors never carry the URL, its query string or credentials."""

import asyncio
import logging
from datetime import datetime, timezone

from app import database, metrics, scheduler

SECRET_URL = "https://user:hunter2@example.com/path?token=SECRET123"


def add(url=SECRET_URL, interval=30):
    with database.connect() as db:
        db.execute("INSERT INTO endpoints(name,url,method,timeout,created_at,interval_seconds) VALUES(?,?,?,?,?,?)", ("Billing prod", url, "GET", 5, "2026-01-01T00:00:00+00:00", interval))


def test_metrics_text_has_counts_and_ids_only():
    add()
    add("https://example.org/")
    with database.connect() as db:
        db.execute("INSERT INTO checks(endpoint_id,timestamp,status_code,response_time_ms,success) VALUES(1,'2026-01-01T00:00:00+00:00',200,10,1)")
        db.execute("INSERT INTO checks(endpoint_id,timestamp,status_code,response_time_ms,success) VALUES(2,'2026-01-01T00:00:00+00:00',500,10,0)")
        db.execute("INSERT INTO alert_events(endpoint_id,kind,created_at,updated_at) VALUES(2,'down','2026-01-01','2026-01-01')")
    text = metrics.collect()
    assert 'apiwatch_endpoints{state="up"} 1' in text and 'apiwatch_endpoints{state="down"} 1' in text
    assert "apiwatch_checks_total 2" in text and "apiwatch_alerts_undelivered 1" in text
    assert 'apiwatch_endpoint_up{endpoint_id="1"} 1' in text and 'apiwatch_endpoint_up{endpoint_id="2"} 0' in text
    for secret in ("SECRET123", "hunter2", "Billing", "example.com", "example.org"):
        assert secret not in text


def test_unchecked_endpoints_are_counted_and_have_no_per_endpoint_series():
    add()
    text = metrics.collect()
    assert 'apiwatch_endpoints{state="unchecked"} 1' in text and "apiwatch_endpoint_up{endpoint_id" not in text


def test_scheduler_logs_never_contain_the_url(caplog):
    add()

    async def failing_check(endpoint):
        raise RuntimeError(f"could not reach {endpoint['url']}")  # the exception text itself contains the secret

    with caplog.at_level(logging.DEBUG, logger="apiwatch"):
        asyncio.run(scheduler.run_once(failing_check, now=datetime(2026, 6, 1, tzinfo=timezone.utc), notify=lambda e: None))
    assert caplog.records, "the failure should have been logged"
    for record in caplog.records:
        assert "SECRET123" not in record.getMessage() and "hunter2" not in record.getMessage()
    with database.connect() as db:
        stored = db.execute("SELECT error_message FROM checks").fetchone()[0]
    assert "SECRET123" not in stored and "hunter2" not in stored
