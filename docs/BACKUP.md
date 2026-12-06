# Backup and restore

```
python -m app.dbtool backup backup.db             # run from backend/; consistent even while APIWatch runs
python -m app.dbtool restore backup.db [--force]  # stop APIWatch first
```
`backup` never overwrites a file. `restore` checks the backup (SQLite integrity, required tables, schema version no newer than this APIWatch) before touching the live database, swaps the file in atomically, and refuses to replace a database that already holds endpoints unless you pass `--force`. A database from a newer APIWatch is refused at startup instead of being modified. `PRAGMA user_version` records the schema version (currently 2). Tested end to end, including restore into an empty database (`backend/tests/test_dbtool.py`).

In Docker, run the same commands inside the container against the mounted data folder.
