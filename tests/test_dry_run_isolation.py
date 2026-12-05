"""Regression tests: a dry run must never modify the operational database.

These tests take a complete snapshot (schema, every table's rows, pragmas and
file timestamps) of a temporary operational SQLite database, execute a
successful dry run and a failing dry run, and assert the snapshot is identical
afterwards. They also cover the failure paths that previously bypassed the
guard: the QDMT preflight failure and the staging-database creation failure.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

import build_db


def _make_operational_db(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA application_id = 0x48564143")
        connection.execute("PRAGMA user_version = 7")
        connection.execute(
            "CREATE TABLE equipment_model (id INTEGER PRIMARY KEY, model TEXT NOT NULL)"
        )
        connection.execute("INSERT INTO equipment_model VALUES (7, 'PRESERVE-ME')")
        connection.execute(
            "CREATE TABLE airflow_point (id INTEGER PRIMARY KEY, equipment_model_id INTEGER)"
        )
        connection.execute("INSERT INTO airflow_point VALUES (1, 7)")
        connection.execute(
            "CREATE TABLE _metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO _metadata VALUES ('qdmt_sha256', 'old-historical-hash')"
        )
        connection.execute(
            "CREATE INDEX idx_equipment_model_model ON equipment_model(model)"
        )
        connection.commit()


def _snapshot(db_path: Path) -> dict[str, object]:
    """Capture schema, full contents, pragmas and file state of a database."""
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        schema = connection.execute(
            "SELECT type, name, tbl_name, COALESCE(sql, '') "
            "FROM sqlite_master ORDER BY type, name"
        ).fetchall()
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            )
        ]
        contents: dict[str, list[tuple]] = {}
        for table in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            contents[table] = connection.execute(
                f"SELECT * FROM {quoted} ORDER BY rowid"
            ).fetchall()
        pragmas = {
            "user_version": connection.execute("PRAGMA user_version").fetchone()[0],
            "application_id": connection.execute(
                "PRAGMA application_id"
            ).fetchone()[0],
            "journal_mode": connection.execute("PRAGMA journal_mode").fetchone()[0],
        }
    stat = db_path.stat()
    return {
        "schema": schema,
        "contents": contents,
        "pragmas": pragmas,
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
    }


def _populate_staged_qdmt(connection: sqlite3.Connection, _workbook: Path) -> dict[str, int]:
    connection.execute(
        "CREATE TABLE equipment_model (id INTEGER PRIMARY KEY, model TEXT NOT NULL)"
    )
    connection.execute("INSERT INTO equipment_model VALUES (1, 'BUILT-MODEL')")
    for name in (
        "airflow_point",
        "cooling_performance",
        "heating_performance",
        "sound_level",
    ):
        connection.execute(f"CREATE TABLE {name} (id INTEGER PRIMARY KEY)")
        connection.execute(f"INSERT INTO {name} VALUES (1)")
    return {"BUILT-MODEL": 1}


def _patch_success_path(monkeypatch) -> None:
    monkeypatch.setattr(build_db, "load_qdmt_tables", _populate_staged_qdmt)
    monkeypatch.setattr(build_db, "load_manual_unit_overrides", lambda *_args: None)
    monkeypatch.setattr(build_db, "build_rooftop_tables", None)
    monkeypatch.setattr(build_db, "create_indexes", lambda *_args: None)
    monkeypatch.setattr(build_db, "validate_database", lambda *_args, **_kwargs: None)


def test_successful_dry_run_leaves_operational_database_byte_identical(
    tmp_path, monkeypatch,
):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    qdmt = data_dir / "qdmt.xlsx"
    qdmt.write_bytes(b"dry-run-source")
    db = tmp_path / "hvac.sqlite"
    _make_operational_db(db)
    before = _snapshot(db)
    source_before = qdmt.read_bytes()

    _patch_success_path(monkeypatch)

    result = build_db.build_database(
        qdmt, data_dir / "miraco.xlsx", db, skip_miraco=True, dry_run=True,
    )

    assert result == db
    assert _snapshot(db) == before
    assert qdmt.read_bytes() == source_before
    assert not list(tmp_path.glob(".*.tmp.sqlite"))


def test_failed_dry_run_leaves_operational_database_byte_identical(
    tmp_path, monkeypatch,
):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    qdmt = data_dir / "qdmt.xlsx"
    qdmt.write_bytes(b"dry-run-source")
    db = tmp_path / "hvac.sqlite"
    _make_operational_db(db)
    before = _snapshot(db)

    def fail_after_staging(*_args, **_kwargs):
        raise build_db.BuildError("synthetic dry-run failure")

    monkeypatch.setattr(build_db, "load_qdmt_tables", fail_after_staging)
    monkeypatch.setattr(build_db, "build_rooftop_tables", None)

    with pytest.raises(build_db.BuildError, match="synthetic dry-run failure"):
        build_db.build_database(
            qdmt, data_dir / "miraco.xlsx", db, skip_miraco=True, dry_run=True,
        )

    assert _snapshot(db) == before
    assert not list(tmp_path.glob(".*.tmp.sqlite"))


def test_failed_dry_run_does_not_create_history_schema(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    qdmt = data_dir / "qdmt.xlsx"
    qdmt.write_bytes(b"dry-run-source")
    db = tmp_path / "hvac.sqlite"
    _make_operational_db(db)

    def fail_after_staging(*_args, **_kwargs):
        raise build_db.BuildError("synthetic dry-run failure")

    monkeypatch.setattr(build_db, "load_qdmt_tables", fail_after_staging)
    monkeypatch.setattr(build_db, "build_rooftop_tables", None)

    with pytest.raises(build_db.BuildError):
        build_db.build_database(
            qdmt, data_dir / "miraco.xlsx", db, skip_miraco=True, dry_run=True,
        )

    with sqlite3.connect(db) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert "catalog_import_history" not in tables
    assert "catalog_import_sources" not in tables


def test_missing_qdmt_dry_run_does_not_record_failed_attempt(tmp_path):
    db = tmp_path / "hvac.sqlite"
    _make_operational_db(db)
    before = _snapshot(db)

    with pytest.raises(build_db.BuildError, match="QDMT workbook was not found"):
        build_db.build_database(
            tmp_path / "missing.xlsx",
            tmp_path / "miraco.xlsx",
            db,
            skip_miraco=True,
            dry_run=True,
        )

    assert _snapshot(db) == before


def test_append_failed_imports_guard_is_first_statement(tmp_path, monkeypatch):
    db = tmp_path / "hvac.sqlite"
    _make_operational_db(db)
    before = _snapshot(db)

    def explode(*_args, **_kwargs):
        raise AssertionError("dry run must not open the operational database")

    monkeypatch.setattr(build_db.sqlite3, "connect", explode)

    build_db._append_failed_imports(
        db,
        {},
        source_root=tmp_path,
        error_message="synthetic failure",
        dry_run=True,
    )

    monkeypatch.undo()
    assert _snapshot(db) == before
