"""Statistics from recorded checks, using fixed data so every number can be checked by hand. Needs no network or server."""

from datetime import datetime, timedelta, timezone

import pytest

from app import database, stats

NOW = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)


def check(minutes_ago, success=True, ms=100.0, status=200, error=None):
    t = NOW - timedelta(minutes=minutes_ago)
    return {"timestamp": t.isoformat(), "success": int(success), "response_time_ms": ms, "status_code": status, "error_message": error}


def test_percentile_is_nearest_rank():
    twenty = list(range(1, 21))
    assert stats.percentile(twenty, 95) == 19  # ceil(0.95 * 20) = 19th smallest
    assert stats.percentile(twenty, 50) == 10
    assert stats.percentile(twenty, 100) == 20
    assert stats.percentile(twenty, 0) == 1
    assert stats.percentile([5], 95) == 5
    assert stats.percentile([3, 1, 2], 50) == 2  # input order does not matter
    assert stats.percentile([], 50) is None
    with pytest.raises(ValueError):
        stats.percentile([1], 101)


def test_availability_and_latency_use_only_checks_inside_the_window():
    checks = [check(10, ms=100), check(20, ms=200), check(30, False, ms=5000, status=None, error="timeout"), check(90, ms=999)]
    one_hour = stats.window_stats(checks, NOW, timedelta(hours=1))
    assert (one_hour["checks"], one_hour["successes"], one_hour["failures"]) == (3, 2, 1)
    assert one_hour["availability_percent"] == 66.67
    assert one_hour["p50_ms"] == 100 and one_hour["p95_ms"] == 200 and one_hour["max_ms"] == 200  # the failed 5000 ms is excluded
    assert one_hour["latency_samples"] == 2
    day = stats.window_stats(checks, NOW, timedelta(hours=24))
    assert day["checks"] == 4 and day["max_ms"] == 999


def test_empty_window_is_none_not_a_perfect_score():
    w = stats.window_stats([check(60 * 30)], NOW, timedelta(hours=1))
    assert w["checks"] == 0 and w["availability_percent"] is None and w["p95_ms"] is None


def test_window_edges():
    exactly_on_start = check(60)  # exactly 1 h ago: outside (the window is open at its start)
    exactly_now = check(0)
    w = stats.window_stats([exactly_on_start, exactly_now], NOW, timedelta(hours=1))
    assert w["checks"] == 1


def test_naive_timestamps_are_treated_as_utc():
    naive = {"timestamp": (NOW - timedelta(minutes=5)).replace(tzinfo=None).isoformat(), "success": 1, "response_time_ms": 50.0, "status_code": 200, "error_message": None}
    assert stats.window_stats([naive], NOW, timedelta(hours=1))["checks"] == 1


def test_incidents_are_runs_of_consecutive_failures():
    checks = [
        check(100, True),
        check(90, False, status=500),
        check(80, False, status=None, error="timeout"),
        check(70, True),
        check(60, True),
        check(50, False, status=503),
    ]
    found = stats.incidents(checks)
    assert len(found) == 2
    ongoing, closed = found  # newest first
    assert ongoing["ongoing"] is True and ongoing["failed_checks"] == 1 and ongoing["ended_at"] is None and ongoing["duration_seconds"] is None
    assert closed["ongoing"] is False and closed["failed_checks"] == 2 and closed["duration_seconds"] == 20 * 60  # first failure to next success
    assert closed["last_error"] == "timeout"
    assert ongoing["last_error"] == "HTTP 503"


def test_incidents_input_order_does_not_matter_and_all_success_has_none():
    checks = [check(10), check(20), check(30)]
    assert stats.incidents(checks) == []
    mixed = [check(50, False), check(40, True), check(60, True)]
    assert stats.incidents(mixed) == stats.incidents(list(reversed(mixed)))


def test_incident_list_is_capped():
    checks = []
    for i in range(60):
        checks.append(check(1000 - i * 10, False))
        checks.append(check(1000 - i * 10 - 5, True))
    assert len(stats.incidents(checks)) == stats.MAX_INCIDENTS


def test_summarize_shape_and_note():
    out = stats.summarize([check(5)], NOW)
    assert set(out["windows"]) == {"1h", "24h", "7d"}
    assert out["as_of"] == NOW.isoformat()
    assert "not the service's true uptime" in out["note"]


# ---------------------------------------------------------------- retention


def seed(db_checks):
    with database.connect() as db:
        db.execute("INSERT INTO endpoints(id,name,url,method,timeout,created_at) VALUES(1,'x','https://example.com','GET',5,'t')")
        for c in db_checks:
            db.execute(
                "INSERT INTO checks(endpoint_id,timestamp,status_code,response_time_ms,success,error_message) VALUES(1,?,?,?,?,?)",
                (c["timestamp"], c["status_code"], c["response_time_ms"], c["success"], c["error_message"]),
            )


def test_prune_deletes_only_old_checks_even_without_fractional_seconds():
    old = {**check(60 * 24 * 10), "timestamp": (NOW - timedelta(days=10)).replace(microsecond=0).isoformat()}
    recent = {**check(60), "timestamp": (NOW - timedelta(hours=1)).replace(microsecond=123456).isoformat()}
    seed([old, recent])
    assert database.prune(7, now=NOW) == 1
    left = database.checks_for(1)
    assert [c["timestamp"] for c in left] == [recent["timestamp"]]


def test_retention_days_reads_the_environment(monkeypatch):
    monkeypatch.delenv("APIWATCH_RETENTION_DAYS", raising=False)
    assert database.retention_days() is None
    for bad in ("", "abc", "0", "-3"):
        monkeypatch.setenv("APIWATCH_RETENTION_DAYS", bad)
        assert database.retention_days() is None
    monkeypatch.setenv("APIWATCH_RETENTION_DAYS", "14")
    assert database.retention_days() == 14.0


def test_checks_for_is_bounded_and_newest_first():
    seed([check(i) for i in range(1, 6)])
    got = database.checks_for(1, limit=3)
    assert len(got) == 3
    assert stats.parse_time(got[0]["timestamp"]) > stats.parse_time(got[-1]["timestamp"])
