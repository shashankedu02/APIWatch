"""Shared key, request-size cap, rate limit and endpoint cap. Needs FastAPI (runs in CI)."""

import pytest
from fastapi.testclient import TestClient

from app import guard
from app.main import app

client = TestClient(app)
BODY = {"name": "x", "url": "https://example.com"}


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    monkeypatch.setattr("app.security.resolver", lambda host, port: ["93.184.216.34"])
    guard.window.hits.clear()


def test_without_a_key_configured_everything_works_as_before():
    assert client.get("/api/endpoints").status_code == 200
    assert client.post("/api/endpoints", json=BODY).status_code == 201


def test_with_a_key_configured_requests_without_it_are_refused_but_health_stays_open(monkeypatch):
    monkeypatch.setenv("APIWATCH_API_KEY", "s3cret-key")
    assert client.get("/api/health").status_code == 200
    for method, path in (("get", "/api/endpoints"), ("post", "/api/check-all"), ("delete", "/api/history")):
        assert getattr(client, method)(path).status_code == 401
    assert client.get("/api/endpoints", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/api/endpoints", headers={"X-API-Key": "s3cret-key"}).status_code == 200
    assert client.post("/api/endpoints", json=BODY, headers={"X-API-Key": "s3cret-key"}).status_code == 201


def test_key_comparison_handles_missing_and_non_ascii_values():
    assert guard.key_ok(None, "k") is False
    assert guard.key_ok("k", "k") is True
    assert guard.key_ok("ké", "ké") is True and guard.key_ok("ke", "ké") is False


def test_oversized_body_is_refused_before_it_is_read():
    response = client.post("/api/endpoints", content=b"x" * (guard.MAX_BODY_BYTES + 1), headers={"content-type": "application/json"})
    assert response.status_code == 413


def test_rate_limit_applies_to_changing_requests_only(monkeypatch):
    monkeypatch.setenv("APIWATCH_RATE_LIMIT", "3")
    codes = [client.post("/api/endpoints", json=BODY).status_code for _ in range(5)]
    assert codes == [201, 201, 201, 429, 429]
    assert client.get("/api/endpoints").status_code == 200  # reads are not limited
    assert client.post("/api/endpoints", json=BODY).headers.get("retry-after") == "60"


def test_rate_limit_zero_turns_it_off(monkeypatch):
    monkeypatch.setenv("APIWATCH_RATE_LIMIT", "0")
    assert all(client.post("/api/endpoints", json=BODY).status_code == 201 for _ in range(8))


def test_endpoint_cap(monkeypatch):
    monkeypatch.setenv("APIWATCH_MAX_ENDPOINTS", "2")
    assert [client.post("/api/endpoints", json=BODY).status_code for _ in range(3)] == [201, 201, 409]


def test_sliding_window_expires_old_hits_and_bounds_memory():
    w = guard.SlidingWindow(window=10)
    assert [w.allow("a", 2, now=t) for t in (0, 1, 2)] == [True, True, False]
    assert w.allow("a", 2, now=11.5)  # the first hit has aged out
    for i in range(10_005):
        w.allow(f"ip{i}", 5, now=100)
    assert len(w.hits) <= guard.MAX_KEYS  # a flood of distinct clients cannot grow memory without bound


def test_bad_configuration_values_fall_back_to_defaults(monkeypatch):
    monkeypatch.setenv("APIWATCH_RATE_LIMIT", "lots")
    monkeypatch.setenv("APIWATCH_MAX_ENDPOINTS", "-4")
    assert guard.rate_limit_per_minute() == 600 and guard.max_endpoints() == 1


def test_unknown_host_is_refused_but_star_allows_any(monkeypatch):
    """DNS rebinding: a hostile page reaches 127.0.0.1 but sends its own host name."""
    assert client.get("/api/health", headers={"host": "evil.example.com"}).status_code == 400
    assert client.get("/api/endpoints", headers={"host": "localhost:8000"}).status_code == 200
    assert client.get("/api/endpoints", headers={"host": "[::1]:8000"}).status_code == 200
    monkeypatch.setenv("APIWATCH_ALLOWED_HOSTS", "*")
    assert client.get("/api/health", headers={"host": "anything.example"}).status_code == 200


def test_host_name_parsing():
    assert guard.host_name("LocalHost:8000") == "localhost"
    assert guard.host_name("[::1]:8000") == "[::1]"
    assert guard.host_name("") == ""


def test_chunked_writes_are_refused():
    response = client.post("/api/endpoints", content=b"{}", headers={"transfer-encoding": "chunked", "content-type": "application/json"})
    assert response.status_code == 411
