"""Random check sequences run through the real alert logic (delivery replaced, fixed seeds).

Invariants that must hold for any history: alerts alternate down/recovered starting with down; a DOWN alert only ever follows at
least FAILURE_THRESHOLD failures in a row; no alert is attempted more than MAX_ATTEMPTS times; a delivered alert is delivered
exactly once; the number of alerts never exceeds the number of checks. Evidence for these sequences, not a proof for all.
"""

import random
from datetime import datetime, timedelta, timezone

import pytest

from app import alerts, database, ssrf

BASE = datetime(2026, 12, 6, 0, 0, tzinfo=timezone.utc)


class Fetch:
    def __init__(self, rng, failure_rate):
        self.rng, self.failure_rate, self.calls = rng, failure_rate, 0

    def __call__(self, url, method, timeout, **kwargs):
        self.calls += 1
        if self.rng.random() < self.failure_rate:
            return ssrf.FetchResult(status=500, error=None, hops=1, final_url="https://hooks.example.com/x")
        return ssrf.FetchResult(status=200, error=None, hops=1, final_url="https://hooks.example.com/x")


def add(minute, ok):
    with database.connect() as db:
        db.execute(
            "INSERT INTO checks(endpoint_id,timestamp,status_code,response_time_ms,success,error_message) VALUES(1,?,?,?,?,?)",
            ((BASE + timedelta(minutes=minute)).isoformat(), 200 if ok else None, 10.0, int(ok), None if ok else "timeout"),
        )


@pytest.mark.parametrize("seed", range(40))
def test_alert_invariants_hold_for_random_histories(seed):
    rng = random.Random(seed)
    with database.connect() as db:
        db.execute("INSERT INTO endpoints(id,name,url,method,timeout,created_at,webhook_url) VALUES(1,'e','https://example.com/h','GET',5,'t','https://hooks.example.com/x')")
    fetch = Fetch(rng, failure_rate=rng.choice([0.0, 0.3, 0.8]))
    steps = rng.randint(5, 60)
    pattern = rng.choice([0.2, 0.5, 0.8])
    for minute in range(steps):
        ok = rng.random() < pattern
        add(minute, ok)
        before = {a["id"] for a in database.alerts_for(1)}
        alerts.process(database.endpoint(1), BASE + timedelta(minutes=minute), fetch)
        for event in database.alerts_for(1):
            if event["id"] not in before and event["kind"] == "down":
                recent = database.checks_for(1, limit=10)
                assert alerts.leading_failures(recent) >= alerts.FAILURE_THRESHOLD
    history = list(reversed(database.alerts_for(1)))  # oldest first
    kinds = [a["kind"] for a in history]
    assert all(a != b for a, b in zip(kinds, kinds[1:])), kinds
    assert not kinds or kinds[0] == "down"
    assert len(history) <= steps
    for event in history:
        assert 1 <= event["attempts"] <= alerts.MAX_ATTEMPTS
        assert not (event["delivered"] and event["abandoned"])
    assert fetch.calls == sum(a["attempts"] for a in history)  # every call belongs to a recorded attempt: no hidden or duplicate sends
