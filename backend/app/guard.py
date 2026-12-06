"""Optional shared-key authentication, a request-size cap and a per-client rate limit for the API.

All three are off or generous by default so a local single-user install works unchanged:

  APIWATCH_API_KEY       if set, every /api request except /api/health must send it in the X-API-Key header (compared in constant time)
  APIWATCH_RATE_LIMIT    changing requests (POST, DELETE) allowed per minute per client address; default 600, 0 turns it off
  APIWATCH_MAX_ENDPOINTS endpoints that may be created; default 500 (checked in main.py)
  APIWATCH_ALLOWED_HOSTS host names served, comma separated; default localhost,127.0.0.1,[::1]. "*" turns the check off. Stops DNS rebinding.

The rate limit is in memory and per process, and "client address" is the TCP peer: behind a reverse proxy every request shares the proxy's
address, so put the limit in the proxy instead. Request size is judged from Content-Length; a changing request without one (chunked) is refused with 411.
"""

from __future__ import annotations

import hmac
import os
import time

from fastapi import Request
from fastapi.responses import JSONResponse

MAX_BODY_BYTES = 64 * 1024
MAX_KEYS = 10_000
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def api_key() -> str | None:
    return os.environ.get("APIWATCH_API_KEY") or None


def allowed_hosts() -> set[str]:
    raw = os.environ.get("APIWATCH_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]")
    return {h.strip().lower() for h in raw.split(",") if h.strip()}


def host_name(header: str) -> str:
    """The host without its port; understands [::1]:8000."""
    header = header.strip().lower()
    if header.startswith("["):
        end = header.find("]")
        return header[: end + 1] if end != -1 else header
    return header.split(":", 1)[0]


def key_ok(provided: str | None, expected: str) -> bool:
    return provided is not None and hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def rate_limit_per_minute() -> int:
    try:
        return max(0, int(os.environ.get("APIWATCH_RATE_LIMIT", "600")))
    except ValueError:
        return 600


def max_endpoints() -> int:
    try:
        return max(1, int(os.environ.get("APIWATCH_MAX_ENDPOINTS", "500")))
    except ValueError:
        return 500


class SlidingWindow:
    """At most `limit` hits per `window` seconds per key. Old hits are dropped on each call, and empty keys are removed."""

    def __init__(self, window: float = 60.0):
        self.window = window
        self.hits: dict[str, list[float]] = {}

    def allow(self, key: str, limit: int, now: float | None = None) -> bool:
        if limit <= 0:
            return True
        now = time.monotonic() if now is None else now
        recent = [t for t in self.hits.get(key, []) if now - t < self.window]
        if len(recent) >= limit:
            self.hits[key] = recent
            return False
        recent.append(now)
        self.hits[key] = recent
        if len(self.hits) > MAX_KEYS:  # a flood of distinct addresses must not grow memory without bound
            self.hits = {k: v for k, v in self.hits.items() if v and now - v[-1] < self.window}
            while len(self.hits) > MAX_KEYS:
                self.hits.pop(next(iter(self.hits)))  # forget the longest-tracked client; its next request starts a fresh window
        return True


window = SlidingWindow()


async def guard(request: Request, call_next):
    hosts = allowed_hosts()
    if "*" not in hosts and host_name(request.headers.get("host", "")) not in hosts:
        return JSONResponse({"detail": "Invalid host header."}, status_code=400)
    path = request.url.path
    if path.startswith("/api") and path != "/api/health":
        expected = api_key()
        if expected and not key_ok(request.headers.get("x-api-key"), expected):
            return JSONResponse({"detail": "A valid X-API-Key header is required."}, status_code=401)
        if request.method in WRITE_METHODS:
            if "chunked" in request.headers.get("transfer-encoding", "").lower():
                return JSONResponse({"detail": "Send a Content-Length; chunked uploads are not accepted."}, status_code=411)
            try:
                size = int(request.headers.get("content-length", "0"))
            except ValueError:
                return JSONResponse({"detail": "Invalid Content-Length."}, status_code=400)
            if size > MAX_BODY_BYTES:
                return JSONResponse({"detail": "Request body too large."}, status_code=413)
            client = request.client.host if request.client else "unknown"
            if not window.allow(client, rate_limit_per_minute()):
                return JSONResponse({"detail": "Too many requests. Try again in a minute."}, status_code=429, headers={"Retry-After": "60"})
    return await call_next(request)
