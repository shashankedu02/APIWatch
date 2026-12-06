"""HTTP API behaviour. DNS and the network are replaced, so these run offline and in any order."""

import ipaddress

import pytest
from fastapi.testclient import TestClient

import app.services as services
from app import database, ssrf
from app.main import app

client = TestClient(app)
PUBLIC = "93.184.216.34"


def fake_dns(host, port):
    """Names resolve to a public address; an IP literal resolves to itself, as with the real resolver."""
    try:
        ipaddress.ip_address(host)
        return [host]
    except ValueError:
        return [PUBLIC]


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    monkeypatch.setattr("app.security.resolver", fake_dns)


def add(name="Public", url="https://example.com", **extra):
    return client.post("/api/endpoints", json={"name": name, "url": url, **extra})


def test_health_and_crud():
    assert client.get("/api/health").status_code == 200
    created = add("Docs", "https://example.com", timeout=2)
    assert created.status_code == 201
    endpoint_id = created.json()["id"]
    assert len(client.get("/api/endpoints").json()) == 1
    assert client.get(f"/api/endpoints/{endpoint_id}").json()["name"] == "Docs"
    assert client.delete(f"/api/endpoints/{endpoint_id}").status_code == 204
    assert client.delete(f"/api/endpoints/{endpoint_id}").status_code == 404


@pytest.mark.parametrize("url", ["http://127.0.0.1", "http://localhost", "http://169.254.169.254/latest", "ftp://example.com", "http://u:p@example.com"])
def test_blocked_targets_are_rejected_with_422(url):
    assert add("bad", url).status_code == 422


def test_private_dns_answer_is_rejected(monkeypatch):
    monkeypatch.setattr("app.security.resolver", lambda host, port: ["10.0.0.7"])
    response = add("internal", "https://intranet.example.com")
    assert response.status_code == 422 and "Private" in response.json()["detail"]


def test_input_validation():
    assert add("", "https://example.com").status_code == 422
    assert add("x", "https://example.com", timeout=0).status_code == 422
    assert add("x", "https://example.com", timeout=31).status_code == 422
    assert add("x", "https://example.com", method="DELETE").status_code == 422


def test_check_records_a_successful_result(monkeypatch):
    endpoint_id = add().json()["id"]
    seen = {}

    def fake_fetch(url, method, timeout, **kwargs):
        seen.update(url=url, method=method, timeout=timeout)
        return ssrf.FetchResult(200, None, [f"example.com -> {PUBLIC}"], url)

    monkeypatch.setattr(services.ssrf, "fetch", fake_fetch)
    body = client.post(f"/api/endpoints/{endpoint_id}/check").json()
    assert body["success"] is True and body["status_code"] == 200 and body["error_message"] is None
    assert seen == {"url": "https://example.com", "method": "GET", "timeout": 5}
    assert client.get(f"/api/endpoints/{endpoint_id}/history").json()[0]["status_code"] == 200
    stats = client.get("/api/dashboard/stats").json()
    assert stats["healthy_endpoints"] == 1 and stats["success_count"] == 1


def test_check_records_failures_and_server_errors(monkeypatch):
    endpoint_id = add().json()["id"]
    monkeypatch.setattr(services.ssrf, "fetch", lambda *a, **k: ssrf.FetchResult(503, None, [], "u"))
    assert client.post(f"/api/endpoints/{endpoint_id}/check").json()["success"] is False
    monkeypatch.setattr(services.ssrf, "fetch", lambda *a, **k: ssrf.FetchResult(None, "ConnectionRefusedError: x", [], "u"))
    failed = client.post(f"/api/endpoints/{endpoint_id}/check").json()
    assert failed["success"] is False and failed["error_message"].startswith("ConnectionRefusedError")
    assert client.get("/api/dashboard/stats").json()["failure_count"] == 2


def test_stored_url_that_becomes_private_is_refused_at_check_time(monkeypatch):
    endpoint_id = add().json()["id"]
    monkeypatch.setattr("app.security.resolver", lambda host, port: ["127.0.0.1"])  # DNS changed after registration
    fetched = []
    monkeypatch.setattr(services.ssrf, "fetch", lambda *a, **k: fetched.append(1))
    assert client.post(f"/api/endpoints/{endpoint_id}/check").status_code == 422
    assert fetched == [], "no request may be made once the address is no longer public"


def test_check_all_survives_one_failing_endpoint(monkeypatch):
    for name in ("a", "b"):
        add(name)

    async def boom(item):
        raise RuntimeError("boom")

    monkeypatch.setattr("app.main.check", boom)
    results = client.post("/api/check-all").json()
    assert len(results) == 2 and all(r["success"] is False for r in results)


def test_unknown_ids_return_404():
    assert client.get("/api/endpoints/999").status_code == 404
    assert client.post("/api/endpoints/999/check").status_code == 404
    assert client.get("/api/endpoints/999/history").status_code == 404


def test_each_test_gets_its_own_database(tmp_path):
    assert str(database.db_path()).startswith(str(tmp_path))
    assert client.get("/api/endpoints").json() == []


def test_endpoint_stats_from_recorded_checks():
    from datetime import datetime, timedelta, timezone

    endpoint_id = add("Docs").json()["id"]
    assert client.get(f"/api/endpoints/{endpoint_id}/stats").json()["windows"]["1h"]["availability_percent"] is None  # no checks yet: not 100
    now = datetime.now(timezone.utc)
    rows = [(now - timedelta(minutes=m), code, ms, int(ok)) for m, code, ms, ok in [(5, 200, 100.0, True), (10, 200, 300.0, True), (15, 500, 50.0, False), (20, 200, 200.0, True)]]
    with database.connect() as db:
        for t, code, ms, ok in rows:
            db.execute("INSERT INTO checks(endpoint_id,timestamp,status_code,response_time_ms,success,error_message) VALUES(?,?,?,?,?,NULL)", (endpoint_id, t.isoformat(), code, ms, ok))
    body = client.get(f"/api/endpoints/{endpoint_id}/stats").json()
    hour = body["windows"]["1h"]
    assert (hour["checks"], hour["successes"], hour["availability_percent"]) == (4, 3, 75.0)
    assert hour["p50_ms"] == 200.0 and hour["p95_ms"] == 300.0
    assert len(body["incidents"]) == 1 and body["incidents"][0]["ongoing"] is False
    assert client.get("/api/endpoints/9999/stats").status_code == 404


def test_webhook_url_is_validated_and_never_returned():
    bad = add("Hooked", webhook_url="http://127.0.0.1/hook")
    assert bad.status_code == 422
    good = add("Hooked", webhook_url="https://hooks.example.com/T123/SECRETPATH", interval_seconds=60)
    assert good.status_code == 201
    body = good.json()
    assert body["has_webhook"] is True and body["webhook_url"] == "https://hooks.example.com/…"
    assert "SECRETPATH" not in good.text
    assert "SECRETPATH" not in client.get("/api/endpoints").text
    assert "SECRETPATH" not in client.get(f"/api/endpoints/{body['id']}").text
    assert database.endpoint(body["id"])["webhook_url"].endswith("SECRETPATH")  # stored in full, used only server-side


def test_interval_has_a_floor_and_a_ceiling():
    assert add("Fast", interval_seconds=5).status_code == 422
    assert add("Slow", interval_seconds=10**7).status_code == 422
    assert add("Ok", interval_seconds=30).json()["interval_seconds"] == 30
    assert add("Manual").json()["interval_seconds"] is None


def test_alert_history_endpoint():
    endpoint_id = add("Docs", webhook_url="https://hooks.example.com/x").json()["id"]
    assert client.get(f"/api/endpoints/{endpoint_id}/alerts").json() == []
    database.record_alert(endpoint_id, "down", "2026-12-06T10:00:00+00:00")
    assert client.get(f"/api/endpoints/{endpoint_id}/alerts").json()[0]["kind"] == "down"
    assert client.get("/api/endpoints/9999/alerts").status_code == 404


def test_an_old_database_is_upgraded_without_losing_rows(tmp_path, monkeypatch):
    import sqlite3

    old = tmp_path / "old.db"
    db = sqlite3.connect(old)
    db.execute("CREATE TABLE endpoints(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,url TEXT NOT NULL,method TEXT NOT NULL,timeout REAL NOT NULL,created_at TEXT NOT NULL)")
    db.execute("INSERT INTO endpoints(name,url,method,timeout,created_at) VALUES('legacy','https://example.com','GET',5,'t')")
    db.commit()
    db.close()
    monkeypatch.setenv("APIWATCH_DB_PATH", str(old))
    rows = client.get("/api/endpoints").json()
    assert rows[0]["name"] == "legacy" and rows[0]["interval_seconds"] is None and rows[0]["has_webhook"] is False
