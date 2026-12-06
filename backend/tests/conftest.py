import pytest


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    """Every test gets its own SQLite file, so tests never touch a developer's real monitoring history and can run in any order."""
    monkeypatch.setenv("APIWATCH_DB_PATH", str(tmp_path / "test.db"))


@pytest.fixture(autouse=True)
def allowed_test_hosts(monkeypatch):
    monkeypatch.setenv("APIWATCH_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1],testserver")  # the test client calls itself "testserver"
