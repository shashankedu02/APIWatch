"""Bounded background checks. Off unless APIWATCH_SCHEDULER=1, so a default install only checks when you ask.

Guarantees (each has a test):
  * only endpoints with an interval are scheduled; the interval has a floor (MIN_INTERVAL_SECONDS);
  * an endpoint is never checked twice at once (one in-flight check per endpoint, one loop);
  * at most MAX_PER_TICK endpoints are checked per tick, most overdue first, so one slow endpoint cannot starve the rest
    or turn the tick into a burst of requests;
  * every check goes through the same pinned, SSRF-guarded client as a manual check;
  * a crash inside one check is recorded as a failed check and the loop carries on.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

from . import alerts, database
from .stats import parse_time

MIN_INTERVAL_SECONDS = 30
MAX_INTERVAL_SECONDS = 86_400
MAX_PER_TICK = 5
TICK_SECONDS = 5.0

log = logging.getLogger("apiwatch.scheduler")
_in_flight: set[int] = set()


def enabled() -> bool:
    return os.environ.get("APIWATCH_SCHEDULER") == "1"


def pick_due(endpoints: list[dict[str, Any]], now: datetime, limit: int = MAX_PER_TICK) -> list[dict[str, Any]]:
    """Endpoints whose interval has elapsed since their last check, most overdue first, at most `limit`."""
    due: list[tuple[float, dict[str, Any]]] = []
    for e in endpoints:
        interval = e.get("interval_seconds")
        if not interval or interval < MIN_INTERVAL_SECONDS or e["id"] in _in_flight:
            continue
        last = e.get("last_checked")
        try:
            overdue = float("inf") if not last else (now - parse_time(last)).total_seconds() - interval
        except (TypeError, ValueError):  # an unreadable timestamp must not stop every other endpoint: treat it as never checked
            overdue = float("inf")
        if overdue >= 0:
            due.append((overdue, e))
    due.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    return [e for _, e in due[:limit]]


def _record_failure(endpoint_id: int, message: str, now: datetime) -> None:
    with database.connect() as db:
        db.execute(
            "INSERT INTO checks(endpoint_id,timestamp,status_code,response_time_ms,success,error_message) VALUES(?,?,?,?,0,?)",
            (endpoint_id, now.isoformat(), None, None, message),
        )


async def run_once(check: Callable[[dict[str, Any]], Awaitable[Any]], now: datetime | None = None, notify: Callable[[dict[str, Any]], Any] = alerts.process) -> list[int]:
    """Check every due endpoint (bounded) and send any alert. Returns the ids that were checked."""
    now = now or datetime.now(timezone.utc)
    ran: list[int] = []
    for endpoint in pick_due(database.endpoints(), now):
        _in_flight.add(endpoint["id"])
        try:
            try:
                await check(endpoint)
            except Exception as exc:  # e.g. a stored URL that no longer passes the guard
                log.warning("scheduled check %s failed to run: %s", endpoint["id"], type(exc).__name__)
                _record_failure(endpoint["id"], f"The scheduled check could not run ({type(exc).__name__}).", datetime.now(timezone.utc))
            ran.append(endpoint["id"])
            await asyncio.to_thread(notify, endpoint)
        finally:
            _in_flight.discard(endpoint["id"])
    return ran


async def loop(check: Callable[[dict[str, Any]], Awaitable[Any]], tick: float = TICK_SECONDS) -> None:
    while True:
        try:
            await run_once(check)
        except Exception:  # never let the loop die
            log.exception("scheduler tick failed")
        await asyncio.sleep(tick)
