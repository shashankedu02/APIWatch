"""Statistics computed ONLY from recorded checks. No estimate, no smoothing, no extrapolation.

Definitions (also in the README, so a reader can reproduce a number by hand):
  * window       a trailing period ending at `now`: 1 hour, 24 hours, 7 days.
  * availability successful checks / all checks in the window, as a percentage. It describes the checks APIWatch made, not
                 the true uptime of the service: a service that failed between two checks is not seen. With no checks in the
                 window the value is None, never 100.
  * latency      percentiles of response time over the SUCCESSFUL checks in the window. Failed checks are left out because a
                 timeout's elapsed time says nothing about how fast the service answers; they are counted separately.
  * percentile   nearest-rank: the value at rank ceil(p/100 * n) of the sorted values. No interpolation, so p95 of 20 values
                 is the 19th smallest.
  * incident     a run of consecutive failed checks. It starts at the first failed check and ends at the next successful one
                 (or is "ongoing"). The duration is limited by how often checks run; it is not a measured outage length.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

WINDOWS = {"1h": timedelta(hours=1), "24h": timedelta(hours=24), "7d": timedelta(days=7)}
MAX_INCIDENTS = 20


def percentile(values: list[float], p: float) -> float | None:
    """Nearest-rank percentile. `p` is 0 to 100. Returns None for no data."""
    if not values:
        return None
    if not 0 <= p <= 100:
        raise ValueError("p must be between 0 and 100")
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def window_stats(checks: list[dict[str, Any]], now: datetime, span: timedelta) -> dict[str, Any]:
    start = now - span
    inside = [c for c in checks if start < parse_time(c["timestamp"]) <= now]
    ok = [c for c in inside if c["success"]]
    times = [c["response_time_ms"] for c in ok if c["response_time_ms"] is not None]
    return {
        "checks": len(inside),
        "successes": len(ok),
        "failures": len(inside) - len(ok),
        "availability_percent": round(100 * len(ok) / len(inside), 2) if inside else None,
        "latency_samples": len(times),
        "p50_ms": percentile(times, 50),
        "p95_ms": percentile(times, 95),
        "max_ms": max(times) if times else None,
    }


def incidents(checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Runs of consecutive failures, newest first. `checks` may be in any order."""
    ordered = sorted(checks, key=lambda c: parse_time(c["timestamp"]))
    found: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for c in ordered:
        if not c["success"]:
            if current is None:
                current = {"started_at": c["timestamp"], "failed_checks": 0, "last_error": None}
            current["failed_checks"] += 1
            current["last_error"] = c.get("error_message") or (f"HTTP {c['status_code']}" if c.get("status_code") else None)
        elif current is not None:
            current["ended_at"] = c["timestamp"]
            current["ongoing"] = False
            current["duration_seconds"] = round((parse_time(c["timestamp"]) - parse_time(current["started_at"])).total_seconds(), 1)
            found.append(current)
            current = None
    if current is not None:
        current["ended_at"] = None
        current["ongoing"] = True
        current["duration_seconds"] = None
        found.append(current)
    return list(reversed(found))[:MAX_INCIDENTS]


def summarize(checks: list[dict[str, Any]], now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    return {
        "as_of": now.isoformat(),
        "windows": {name: window_stats(checks, now, span) for name, span in WINDOWS.items()},
        "incidents": incidents(checks),
        "note": "Computed from the checks APIWatch recorded. Availability is the share of those checks that succeeded; it is not the service's true uptime.",
    }
