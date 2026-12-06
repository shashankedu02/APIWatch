import pytest


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    """Every test gets its own SQLite file, so tests never touch a developer's real monitoring history and can run in any order."""
    monkeypatch.setenv("APIWATCH_DB_PATH", str(tmp_path / "test.db"))
