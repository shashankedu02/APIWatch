"""Run one health check: fetch the endpoint through the pinned, SSRF-guarded client and record the result."""

import asyncio
from datetime import datetime, timezone
from time import perf_counter

from . import security, ssrf
from .database import connect, prune, retention_days

MAX_BYTES = ssrf.MAX_BYTES


async def check(item: dict) -> dict:
    security.validate_url(item["url"])  # refuse early with a 422 for a stored URL that is no longer allowed
    started = perf_counter()
    result = await asyncio.to_thread(
        ssrf.fetch,
        item["url"],
        item["method"],
        item["timeout"],
        resolver=lambda host, port: security.resolver(host, port),
    )
    success = result.error is None and result.status is not None and 200 <= result.status < 400
    elapsed = round((perf_counter() - started) * 1000, 2)
    timestamp = datetime.now(timezone.utc).isoformat()
    with connect() as db:
        db.execute(
            "INSERT INTO checks(endpoint_id,timestamp,status_code,response_time_ms,success,error_message) VALUES(?,?,?,?,?,?)",
            (item["id"], timestamp, result.status, elapsed, int(success), result.error),
        )
    days = retention_days()
    if days:
        prune(days)
    return {
        "endpoint_id": item["id"],
        "timestamp": timestamp,
        "status_code": result.status,
        "response_time_ms": elapsed,
        "success": success,
        "error_message": result.error,
    }
