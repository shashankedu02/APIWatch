"""Scheduler guarantees: bounded, no overlap, interval floor, failures recorded, loop survives. No network, no real clock."""

import asyncio
from datetime import datetime, timedelta, timezone

from app import database, scheduler

NOW = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)


def ep(id, interval=60, last=None):
    return {"id": id, "interval_seconds": interval, "last_checked": None if last is None else (NOW - timedelta(seconds=last)).isoformat()}


def test_only_endpoints_with_an_elapsed_interval_are_due():
    endpoints = [ep(1, 60, last=30), ep(2, 60, last=61), ep(3, None, last=9999), ep(4, 60, last=None), ep(5, 60, last=60)]
    assert [e["id"] for e in scheduler.pick_due(endpoints, NOW)] == [4, 2, 5]  # never checked first, then most overdue


def test_interval_below_the_floor_is_ignored():
    assert scheduler.pick_due([ep(1, interval=scheduler.MIN_INTERVAL_SECONDS - 1, last=9999)], NOW) == []
    assert scheduler.pick_due([ep(1, interval=scheduler.MIN_INTERVAL_SECONDS, last=9999)], NOW)


def test_at_most_max_per_tick_most_overdue_first():
    endpoints = [ep(i, 60, last=100 + i) for i in range(1, 12)]
    due = scheduler.pick_due(endpoints, NOW)
    assert len(due) == scheduler.MAX_PER_TICK
    assert [e["id"] for e in due] == [11, 10, 9, 8, 7]


def test_an_in_flight_endpoint_is_skipped():
    scheduler._in_flight.add(1)
    try:
        assert scheduler.pick_due([ep(1, 60, last=999)], NOW) == []
    finally:
        scheduler._in_flight.discard(1)


def seed(n=3, interval=60):
    with database.connect() as db:
        for i in range(1, n + 1):
            db.execute("INSERT INTO endpoints(id,name,url,method,timeout,created_at,interval_seconds) VALUES(?,?,?,?,?,?,?)", (i, f"e{i}", "https://example.com", "GET", 5, "t", interval))


def test_run_once_checks_due_endpoints_and_notifies():
    seed(3)
    checked, notified = [], []

    async def check(endpoint):
        checked.append(endpoint["id"])

    assert asyncio.run(scheduler.run_once(check, NOW, notify=lambda e: notified.append(e["id"]))) == [1, 2, 3]
    assert sorted(checked) == sorted(notified) == [1, 2, 3]
    assert scheduler._in_flight == set()


def test_a_crashing_check_is_recorded_as_failed_and_the_rest_still_run():
    seed(3)
    seen = []

    async def check(endpoint):
        seen.append(endpoint["id"])
        if endpoint["id"] == 2:
            raise ValueError("no longer allowed")

    ran = asyncio.run(scheduler.run_once(check, NOW, notify=lambda e: None))
    assert ran == [1, 2, 3] and seen == [1, 2, 3]
    rows = database.checks_for(2)
    assert len(rows) == 1 and rows[0]["success"] == 0 and "ValueError" in rows[0]["error_message"]
    assert "no longer allowed" not in rows[0]["error_message"]  # the raw message is not stored
    assert scheduler._in_flight == set()


def test_no_endpoint_is_checked_twice_at_once():
    seed(1)
    running = []
    peak = []

    async def slow_check(endpoint):
        running.append(endpoint["id"])
        peak.append(len(running))
        await asyncio.sleep(0.05)
        running.remove(endpoint["id"])

    async def two_ticks():
        await asyncio.gather(scheduler.run_once(slow_check, NOW, notify=lambda e: None), scheduler.run_once(slow_check, NOW, notify=lambda e: None))

    asyncio.run(two_ticks())
    assert max(peak) == 1


def test_loop_survives_a_failing_tick(monkeypatch):
    calls = []

    async def flaky(check, now=None, notify=None):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("tick failed")
        return []

    monkeypatch.setattr(scheduler, "run_once", flaky)

    async def go():
        task = asyncio.create_task(scheduler.loop(lambda e: None, tick=0.01))
        await asyncio.sleep(0.08)
        task.cancel()

    asyncio.run(go())
    assert len(calls) >= 2


def test_enabled_only_when_asked(monkeypatch):
    monkeypatch.delenv("APIWATCH_SCHEDULER", raising=False)
    assert scheduler.enabled() is False
    monkeypatch.setenv("APIWATCH_SCHEDULER", "1")
    assert scheduler.enabled() is True
    monkeypatch.setenv("APIWATCH_SCHEDULER", "yes")
    assert scheduler.enabled() is False


def test_an_unreadable_last_checked_does_not_stop_the_other_endpoints():
    """Found by probing: a corrupt timestamp made pick_due raise, so every tick failed and nothing was ever checked."""
    endpoints = [{"id": 1, "interval_seconds": 60, "last_checked": "garbage"}, ep(2, 60, last=999)]
    assert [e["id"] for e in scheduler.pick_due(endpoints, NOW)] == [1, 2]  # the broken one counts as never checked


def test_a_last_check_in_the_future_is_not_due():
    future = {"id": 1, "interval_seconds": 60, "last_checked": (NOW + timedelta(hours=1)).isoformat()}
    assert scheduler.pick_due([future], NOW) == []


def test_cancelling_a_run_mid_check_releases_the_endpoint_so_the_next_run_checks_it_again():
    """A shutdown or restart while a check is running must not leave the endpoint marked 'in flight' forever."""
    import asyncio
    from datetime import datetime, timezone

    from app import database, scheduler

    with database.connect() as db:
        db.execute("INSERT INTO endpoints(name,url,method,timeout,created_at,interval_seconds) VALUES('a','https://example.com','GET',5,'2026-01-01T00:00:00+00:00',30)")
    now = datetime(2026, 6, 1, tzinfo=timezone.utc)
    started = asyncio.Event()

    async def slow(endpoint):
        started.set()
        await asyncio.sleep(60)

    async def scenario():
        task = asyncio.create_task(scheduler.run_once(slow, now=now, notify=lambda e: None))
        await started.wait()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        assert scheduler._in_flight == set()
        seen = []

        async def quick(endpoint):
            seen.append(endpoint["id"])

        await scheduler.run_once(quick, now=now, notify=lambda e: None)
        return seen

    assert asyncio.run(scenario()) == [1]
