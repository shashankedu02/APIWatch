"""Schema versioning, backup and restore. Standard library only, so this runs anywhere."""

import sqlite3

import pytest

from app import database, dbtool

FIRST_RELEASE = """CREATE TABLE endpoints(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,url TEXT NOT NULL,method TEXT NOT NULL,timeout REAL NOT NULL,created_at TEXT NOT NULL);
CREATE TABLE checks(id INTEGER PRIMARY KEY AUTOINCREMENT,endpoint_id INTEGER NOT NULL,timestamp TEXT NOT NULL,status_code INTEGER,response_time_ms REAL,success INTEGER NOT NULL,error_message TEXT);"""


def add_endpoint(name="a"):
    with database.connect() as db:
        db.execute("INSERT INTO endpoints(name,url,method,timeout,created_at) VALUES(?,?,?,?,?)", (name, "https://example.com", "GET", 5, "2026-01-01T00:00:00+00:00"))


def test_new_database_records_the_current_schema_version():
    with database.connect() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == database.SCHEMA_VERSION


def test_first_release_database_is_migrated_and_keeps_its_rows(tmp_path, monkeypatch):
    old = tmp_path / "old.db"
    conn = sqlite3.connect(old)
    conn.executescript(FIRST_RELEASE)
    conn.execute("INSERT INTO endpoints(name,url,method,timeout,created_at) VALUES('keep','https://example.com','GET',5,'2025-01-01')")
    conn.commit()
    conn.close()
    monkeypatch.setenv("APIWATCH_DB_PATH", str(old))
    rows = database.endpoints()
    assert [r["name"] for r in rows] == ["keep"] and rows[0]["interval_seconds"] is None
    with database.connect() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == database.SCHEMA_VERSION


def test_a_database_from_a_newer_version_is_refused_not_modified(tmp_path, monkeypatch):
    newer = tmp_path / "newer.db"
    conn = sqlite3.connect(newer)
    conn.executescript(FIRST_RELEASE)
    conn.execute(f"PRAGMA user_version = {database.SCHEMA_VERSION + 1}")
    conn.commit()
    conn.close()
    monkeypatch.setenv("APIWATCH_DB_PATH", str(newer))
    with pytest.raises(database.SchemaTooNew):
        database.connect()
    with sqlite3.connect(newer) as check:
        assert check.execute("PRAGMA user_version").fetchone()[0] == database.SCHEMA_VERSION + 1


def test_backup_then_restore_into_a_fresh_database_gives_the_same_data(tmp_path, monkeypatch):
    add_endpoint("one")
    add_endpoint("two")
    backup_file = tmp_path / "backup.db"
    dbtool.backup(backup_file)
    monkeypatch.setenv("APIWATCH_DB_PATH", str(tmp_path / "fresh.db"))  # a brand-new, empty live database
    dbtool.restore(backup_file)
    assert sorted(r["name"] for r in database.endpoints()) == ["one", "two"]


def test_backup_refuses_to_overwrite(tmp_path):
    target = tmp_path / "b.db"
    dbtool.backup(target)
    with pytest.raises(dbtool.ToolError, match="already exists"):
        dbtool.backup(target)


def test_restore_over_a_populated_database_needs_force(tmp_path, monkeypatch):
    add_endpoint("live")
    backup_file = tmp_path / "b.db"
    dbtool.backup(backup_file)
    add_endpoint("later")
    with pytest.raises(dbtool.ToolError, match="--force"):
        dbtool.restore(backup_file)
    assert len(database.endpoints()) == 2  # nothing changed
    dbtool.restore(backup_file, force=True)
    assert [r["name"] for r in database.endpoints()] == ["live"]


def test_restore_rejects_files_that_are_not_valid_backups(tmp_path):
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"this is not a database" * 50)
    with pytest.raises(dbtool.ToolError):
        dbtool.restore(junk)
    other = tmp_path / "other.db"
    sqlite3.connect(other).executescript("CREATE TABLE unrelated(x);")
    with pytest.raises(dbtool.ToolError, match="not an APIWatch database"):
        dbtool.restore(other)
    with pytest.raises(dbtool.ToolError, match="not a file"):
        dbtool.restore(tmp_path / "missing.db")


def test_restore_rejects_a_newer_schema_without_touching_the_live_database(tmp_path):
    add_endpoint("live")
    newer = tmp_path / "newer.db"
    dbtool.backup(newer)
    conn = sqlite3.connect(newer)
    conn.execute(f"PRAGMA user_version = {database.SCHEMA_VERSION + 1}")
    conn.commit()
    conn.close()
    with pytest.raises(dbtool.ToolError, match="schema version"):
        dbtool.restore(newer, force=True)
    assert [r["name"] for r in database.endpoints()] == ["live"]


def test_cli_returns_a_non_zero_exit_code_and_a_message_on_error(tmp_path, capsys):
    assert dbtool.main(["restore", str(tmp_path / "nope.db")]) == 1
    assert "error:" in capsys.readouterr().err
    assert dbtool.main(["backup", str(tmp_path / "ok.db")]) == 0
