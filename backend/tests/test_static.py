from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.static import mount_static


def make_app(tmp_path, with_index=True):
    app = FastAPI()

    @app.get("/api/ping")
    def ping():
        return {"ok": True}

    if with_index:
        (tmp_path / "index.html").write_text("<h1>ui</h1>")
        (tmp_path / "app.js").write_text("console.log(1)")
    return app, mount_static(app, str(tmp_path))


def test_serves_ui_and_api_keeps_priority(tmp_path):
    app, mounted = make_app(tmp_path)
    client = TestClient(app)
    assert mounted
    assert client.get("/").text == "<h1>ui</h1>"
    assert client.get("/app.js").status_code == 200
    assert client.get("/api/ping").json() == {"ok": True}


def test_not_mounted_without_index_or_setting(tmp_path, monkeypatch):
    app, mounted = make_app(tmp_path, with_index=False)
    assert not mounted and TestClient(app).get("/").status_code == 404
    monkeypatch.delenv("APIWATCH_STATIC_DIR", raising=False)
    assert mount_static(FastAPI()) is False


def test_unknown_api_path_is_not_the_ui(tmp_path):
    app, _ = make_app(tmp_path)
    response = TestClient(app).get("/api/nope")
    assert response.status_code == 404 and "ui" not in response.text


def test_main_app_unchanged_when_setting_absent():
    from app.main import app

    assert not any(getattr(r, "name", "") == "ui" for r in app.routes)
