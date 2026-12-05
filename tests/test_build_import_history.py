from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

import build_db
from catalog_import_history import (
    HISTORY_TABLE,
    LEGACY_SNAPSHOT_TABLE,
    latest_successful_import,
)


def _make_existing_db(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE equipment_model (id INTEGER PRIMARY KEY, model TEXT)")
        connection.execute("INSERT INTO equipment_model VALUES (7, 'PRESERVE-ME')")
        connection.execute("CREATE TABLE _metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        connection.execute(
            "INSERT INTO _metadata VALUES ('qdmt_sha256', 'old-historical-hash')"
        )


def _populate_staged_qdmt(connection: sqlite3.Connection, _workbook: Path) -> dict[str, int]:
    connection.execute("CREATE TABLE equipment_model (id INTEGER PRIMARY KEY, model TEXT)")
    connection.execute("INSERT INTO equipment_model VALUES (1, 'BUILT-MODEL')")
    for name in (
        "airflow_point", "cooling_performance", "heating_performance", "sound_level",
    ):
        connection.execute(f"CREATE TABLE {name} (id INTEGER PRIMARY KEY)")
    return {"BUILT-MODEL": 1}


def test_successful_build_records_current_provenance_and_snapshots_legacy_metadata(
    tmp_path, monkeypatch,
):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    qdmt = data_dir / "qdmt.xlsx"
    qdmt.write_bytes(b"new-source")
    miraco = data_dir / "miraco.xlsx"
    db = tmp_path / "hvac.sqlite"
    _make_existing_db(db)
    original_source = qdmt.read_bytes()

    monkeypatch.setattr(build_db, "load_qdmt_tables", _populate_staged_qdmt)
    monkeypatch.setattr(build_db, "load_manual_unit_overrides", lambda *_args: None)
    monkeypatch.setattr(build_db, "build_rooftop_tables", None)
    monkeypatch.setattr(build_db, "create_indexes", lambda *_args: None)
    monkeypatch.setattr(build_db, "validate_database", lambda *_args, **_kwargs: None)

    build_db.build_database(qdmt, miraco, db, skip_miraco=True)

    with sqlite3.connect(db) as connection:
        success = latest_successful_import(connection, "qdmt")
        assert success is not None
        assert success["records_imported"] == 1
        assert success["validation_summary"] == {"validation_status": "passed"}
        assert any(source["sha256"] for source in success["sources"] if source["key"] == "qdmt_workbook")
        assert connection.execute(
            "SELECT model FROM equipment_model"
        ).fetchone()[0] == "BUILT-MODEL"
        assert connection.execute(
            "SELECT value FROM _metadata WHERE key='qdmt_sha256'"
        ).fetchone()[0] != "old-historical-hash"
        assert connection.execute(
            f"SELECT metadata_value FROM {LEGACY_SNAPSHOT_TABLE} "
            "WHERE metadata_key='qdmt_sha256'"
        ).fetchone()[0] == "old-historical-hash"
        assert connection.execute(
            f"SELECT COUNT(*) FROM {HISTORY_TABLE} WHERE import_status='FAILED'"
        ).fetchone()[0] == 0
    assert qdmt.read_bytes() == original_source


def test_failed_build_preserves_existing_catalog_data_and_records_failure(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    qdmt = data_dir / "qdmt.xlsx"
    qdmt.write_bytes(b"broken-source")
    db = tmp_path / "hvac.sqlite"
    _make_existing_db(db)
    original_source = qdmt.read_bytes()

    def fail_after_staging(*_args, **_kwargs):
        raise build_db.BuildError("synthetic QDMT failure")

    monkeypatch.setattr(build_db, "load_qdmt_tables", fail_after_staging)
    monkeypatch.setattr(build_db, "build_rooftop_tables", None)

    with pytest.raises(build_db.BuildError, match="synthetic QDMT failure"):
        build_db.build_database(qdmt, data_dir / "miraco.xlsx", db, skip_miraco=True)

    with sqlite3.connect(db) as connection:
        assert connection.execute(
            "SELECT model FROM equipment_model"
        ).fetchone()[0] == "PRESERVE-ME"
        assert connection.execute(
            "SELECT value FROM _metadata WHERE key='qdmt_sha256'"
        ).fetchone()[0] == "old-historical-hash"
        statuses = connection.execute(
            f"SELECT import_status, error_message FROM {HISTORY_TABLE}"
        ).fetchall()
        assert statuses == [("FAILED", "BuildError: synthetic QDMT failure")]
        assert latest_successful_import(connection, "qdmt") is None
    assert qdmt.read_bytes() == original_source
    assert not list(tmp_path.glob(".*.tmp.sqlite"))


def test_missing_qdmt_preflight_records_failed_attempt_without_touching_catalog(
    tmp_path,
):
    db = tmp_path / "hvac.sqlite"
    _make_existing_db(db)

    with pytest.raises(build_db.BuildError, match="QDMT workbook was not found"):
        build_db.build_database(
            tmp_path / "missing.xlsx", tmp_path / "miraco.xlsx", db, skip_miraco=True,
        )

    with sqlite3.connect(db) as connection:
        assert connection.execute(
            "SELECT model FROM equipment_model"
        ).fetchone()[0] == "PRESERVE-ME"
        row = connection.execute(
            f"SELECT import_status, error_message FROM {HISTORY_TABLE}"
        ).fetchone()
        assert row[0] == "FAILED"
        assert "QDMT workbook was not found" in row[1]
        source_status = connection.execute(
            "SELECT source_status FROM catalog_import_sources s "
            "JOIN catalog_import_history h USING(import_id) "
            "WHERE h.catalog_id='qdmt' AND s.source_key='qdmt_workbook'"
        ).fetchone()[0]
        assert source_status == "MISSING"


def test_source_mutation_during_import_prevents_success_and_replacement(
    tmp_path, monkeypatch,
):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    qdmt = data_dir / "qdmt.xlsx"
    qdmt.write_bytes(b"source-before-import")
    db = tmp_path / "hvac.sqlite"
    _make_existing_db(db)

    def load_and_change_source(connection, workbook):
        result = _populate_staged_qdmt(connection, workbook)
        workbook.write_bytes(b"source-changed-during-import")
        return result

    monkeypatch.setattr(build_db, "load_qdmt_tables", load_and_change_source)
    monkeypatch.setattr(build_db, "load_manual_unit_overrides", lambda *_args: None)
    monkeypatch.setattr(build_db, "build_rooftop_tables", None)
    monkeypatch.setattr(build_db, "create_indexes", lambda *_args: None)
    monkeypatch.setattr(build_db, "validate_database", lambda *_args, **_kwargs: None)

    with pytest.raises(build_db.BuildError, match="source files changed during import"):
        build_db.build_database(qdmt, data_dir / "miraco.xlsx", db, skip_miraco=True)

    with sqlite3.connect(db) as connection:
        assert connection.execute(
            "SELECT model FROM equipment_model"
        ).fetchone()[0] == "PRESERVE-ME"
        assert connection.execute(
            f"SELECT import_status FROM {HISTORY_TABLE}"
        ).fetchone()[0] == "FAILED"
        assert latest_successful_import(connection, "qdmt") is None
