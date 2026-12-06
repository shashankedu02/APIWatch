"""Failure and recovery alerts, sent to an optional webhook through the same pinned, SSRF-guarded client as health checks.

Rules (each one has a test):
  * A DOWN alert needs FAILURE_THRESHOLD consecutive failed checks, so one blip does not page anyone.
  * One DOWN alert per outage. A RECOVERED alert follows the first successful check after it.
  * A delivery that fails is retried on a later check, at most MAX_ATTEMPTS times per alert, then abandoned. Alerts never
    loop and never queue up.
  * The webhook is called with a fixed JSON body (endpoint name and URL without its query string, event, time, failure count,
    last error). No headers from the user, and redirects are not followed, so a webhook cannot bounce the request elsewhere.
  * The webhook URL itself is never returned by the API (it often contains a secret token): only its host is shown.
  * The webhook URL passes the SSRF guard when it is saved and again, with address pinning, every time it is called.
    Local and private webhook receivers are therefore refused by design.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from . import database, ssrf

FAILURE_THRESHOLD = 2
MAX_ATTEMPTS = 3
WEBHOOK_TIMEOUT = 5.0


def leading_failures(recent_newest_first: list[dict[str, Any]]) -> int:
    count = 0
    for c in recent_newest_first:
        if c["success"]:
            break
        count += 1
    return count


def decide(recent_newest_first: list[dict[str, Any]], last_event: dict[str, Any] | None, threshold: int = FAILURE_THRESHOLD) -> tuple[str, dict[str, Any] | None] | None:
    """Return ("down", None), ("recovered", None), ("retry", event) or None."""
    failures = leading_failures(recent_newest_first)
    if last_event and not last_event["delivered"] and not last_event["abandoned"]:
        still_true = (last_event["kind"] == "down" and failures >= 1) or (last_event["kind"] == "recovered" and failures == 0 and bool(recent_newest_first))
        if still_true and last_event["attempts"] < MAX_ATTEMPTS:
            return "retry", last_event
        return None if still_true else _next(failures, recent_newest_first, last_event, threshold)
    return _next(failures, recent_newest_first, last_event, threshold)


def _next(failures: int, recent: list[dict[str, Any]], last_event: dict[str, Any] | None, threshold: int):
    was_down = bool(last_event) and last_event["kind"] == "down"
    if not was_down and failures >= threshold:
        return "down", None
    if was_down and recent and failures == 0:
        return "recovered", None
    return None


def without_query(url: str) -> str:
    """Drop the query string and fragment: a monitored URL may carry a token, and the webhook is a third party."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def build_payload(endpoint: dict[str, Any], kind: str, recent_newest_first: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    latest = recent_newest_first[0] if recent_newest_first else {}
    failed = next((c for c in recent_newest_first if not c["success"]), None)
    return {
        "service": "APIWatch",
        "event": "endpoint_down" if kind == "down" else "endpoint_recovered",
        "endpoint": {"id": endpoint["id"], "name": endpoint["name"], "url": without_query(endpoint["url"])},
        "time": now.isoformat(),
        "consecutive_failures": leading_failures(recent_newest_first),
        "last_status_code": latest.get("status_code"),
        "last_error": (failed or {}).get("error_message") if kind == "down" else None,
    }


Fetch = Callable[..., ssrf.FetchResult]


def deliver(webhook_url: str, payload: dict[str, Any], fetch: Fetch = ssrf.fetch, resolver=None) -> tuple[bool, str | None]:
    body = json.dumps(payload, separators=(",", ":")).encode()
    kwargs: dict[str, Any] = {"body": body, "content_type": "application/json", "max_redirects": 0}
    if resolver is not None:
        kwargs["resolver"] = resolver
    result = fetch(webhook_url, "POST", WEBHOOK_TIMEOUT, **kwargs)
    if result.error:
        return False, result.error
    if result.status is None or not 200 <= result.status < 300:
        return False, f"Webhook answered HTTP {result.status}."
    return True, None


def process(endpoint: dict[str, Any], now: datetime | None = None, fetch: Fetch = ssrf.fetch, resolver=None) -> str | None:
    """Decide and deliver for one endpoint after a check. Returns the action taken, or None. Never raises."""
    now = now or datetime.now(timezone.utc)
    webhook = endpoint.get("webhook_url")
    if not webhook:
        return None
    try:
        recent = database.checks_for(endpoint["id"], limit=10)
        last = database.last_alert(endpoint["id"])
        decision = decide(recent, last)
        if decision is None:
            if last and not last["delivered"] and not last["abandoned"]:
                database.mark_abandoned(last["id"], now.isoformat())  # the situation changed before it could be delivered
            return None
        action, event = decision
        if action == "retry":
            alert_id, kind = event["id"], event["kind"]
        else:
            kind = action
            alert_id = database.record_alert(endpoint["id"], kind, now.isoformat())
        ok, error = deliver(webhook, build_payload(endpoint, kind, recent, now), fetch, resolver)
        attempts = (event["attempts"] if event else 0) + 1
        database.update_alert(alert_id, delivered=ok, error=error, abandoned=(not ok and attempts >= MAX_ATTEMPTS), now=now.isoformat())
        return f"{kind}:{'delivered' if ok else 'failed'}"
    except Exception:  # an alert problem must never stop monitoring
        return None


def mask_webhook(url: str | None) -> str | None:
    """What the API shows instead of the webhook URL: scheme and host only."""
    if not url:
        return None
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.hostname}/…"
