"""FastAPI-facing wrapper around the SSRF guard in `ssrf.py`.

`resolver` is a module-level function so tests can replace DNS without touching the network.
"""

from fastapi import HTTPException

from . import ssrf


def resolver(host: str, port: int) -> list[str]:
    return ssrf.system_resolver(host, port)


def validate_url(value: str) -> str:
    """Return the URL unchanged if it is allowed, otherwise raise a 422 with a user-safe message."""
    try:
        ssrf.validate_target(value, lambda host, port: resolver(host, port))
    except ssrf.SSRFError as exc:
        raise HTTPException(422, exc.message) from exc
    return value
