"""Regression tests: a failed Rooftop import must never destroy catalog data.

The Rooftop catalog is an optional overlay on the QDMT database. Before the
Phase 1b safety fix, a failed Rooftop load dropped every ``rooftop_*`` table in
the staging database and then promoted that staging database over the
operational one, permanently deleting a previously verified Rooftop catalog.
These tests pin the new contract:

* previous ``rooftop_*`` tables are carried forward when a rebuild fails;
* if they cannot be carried forward faithfully the whole build aborts;
* the failure stays visible in the import history;
* a failed Rooftop load is never recorded as a successful import;
* QDMT/Miraco updates still apply when only the Rooftop overlay fails.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

import build_db
from catalog_import_history import HISTORY_TABLE, latest_successful_import


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _make_operational_db(path: Path, rooftop_models: tuple[str, ...] = ()) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE equipment_model (id INTEGER PRIMARY KEY, model TEXT NOT NULL)"
        )
        connection.execute("INSERT INTO equipment_model VALUES (7, 'PRESERVE-ME')")
        connection.execute(
            "CREATE TABLE _metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO _metadata VALUES ('qdmt_sha256', 'old-historical-hash')"
        )
        if rooftop_models:
            connection.execute(
                "CREATE TABLE rooftop_equipment_model ("
                "id INTEGER PRIMARY KEY, model TEXT NOT NULL)"
            )
            connection.executemany(
                "INSERT INTO rooftop_equipment_model (model) VALUES (?)",
                [(model,) for model in rooftop_models],
            )
            connection.execute(
                "CREATE INDEX idx_rooftop_model ON rooftop_equipment_model(model)"
            )
        connection.commit()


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


def _populate_staged_miraco(connection: sqlite3.Connection, *_args, **_kwargs) -> bool:
    connection.execute(
        "CREATE TABLE miraco_equipment_model (id INTEGER PRIMARY KEY, model TEXT NOT NULL)"
    )
    connection.execute("INSERT INTO miraco_equipment_model VALUES (1, 'MIRACO-MODEL')")
    for name in (
        "miraco_electrical_spec",
        "miraco_airflow_point",
        "miraco_cooling_performance",
        "miraco_heating_performance",
        "miraco_sound_level",
    ):
        connection.execute(f"CREATE TABLE {name} (id INTEGER PRIMARY KEY)")
        connection.execute(f"INSERT INTO {name} VALUES (1)")
    return True


def _rooftop_loader(models: tuple[str, ...]):
    def loader(connection, _data_dir, source_files=None):
        connection.execute(
            "CREATE TABLE rooftop_equipment_model ("
            "id INTEGER PRIMARY KEY, model TEXT NOT NULL)"
        )
        connection.executemany(
            "INSERT INTO rooftop_equipment_model (model) VALUES (?)",
            [(model,) for model in models],
        )
        return len(models)

    return loader


def _failing_rooftop_loader(partial_models: tuple[str, ...] = ()):
    def loader(connection, _data_dir, source_files=None):
        if partial_models:
            connection.execute(
                "CREATE TABLE rooftop_equipment_model ("
                "id INTEGER PRIMARY KEY, model TEXT NOT NULL)"
            )
            connection.executemany(
                "INSERT INTO rooftop_equipment_model (model) VALUES (?)",
                [(model,) for model in partial_models],
            )
        raise ValueError("synthetic Rooftop source corruption")

    return loader


def _patch_build(monkeypatch, rooftop_loader) -> None:
    monkeypatch.setattr(build_db, "load_qdmt_tables", _populate_staged_qdmt)
    monkeypatch.setattr(build_db, "load_manual_unit_overrides", lambda *_args: None)
    monkeypatch.setattr(build_db, "load_miraco_tables", _populate_staged_miraco)
    monkeypatch.setattr(build_db, "build_rooftop_tables", rooftop_loader)
    monkeypatch.setattr(build_db, "create_indexes", lambda *_args: None)
    monkeypatch.setattr(build_db, "validate_database", lambda *_args, **_kwargs: None)


def _rooftop_models(db_path: Path) -> list[str]:
    with sqlite3.connect(db_path) as connection:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='rooftop_equipment_model'"
        ).fetchone()
        if not exists:
            return []
        columns = {
            row[1] for row in connection.execute(
                "PRAGMA table_info(rooftop_equipment_model)"
            )
        }
        model_column = "model" if "model" in columns else "system_model"
        return [
            row[0]
            for row in connection.execute(
                f"SELECT {model_column} FROM rooftop_equipment_model ORDER BY id"
            )
        ]


def _rooftop_events(db_path: Path) -> list[tuple[str, dict, str | None]]:
    with sqlite3.connect(db_path) as connection:
        rows = connection.execute(
            f"SELECT import_status, validation_summary_json, error_message "
            f"FROM {HISTORY_TABLE} WHERE catalog_id='rooftop' "
            "ORDER BY imported_at_utc, rowid"
        ).fetchall()
    return [
        (status, json.loads(summary or "{}"), error)
        for status, summary, error in rows
    ]


def _qdmt_model(db_path: Path) -> str:
    with sqlite3.connect(db_path) as connection:
        return connection.execute("SELECT model FROM equipment_model").fetchone()[0]


# --------------------------------------------------------------------------- #
# tests
# --------------------------------------------------------------------------- #
def test_failed_rooftop_rebuild_preserves_previously_verified_catalog(
    tmp_path, monkeypatch,
):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    qdmt = data_dir / "qdmt.xlsx"
    qdmt.write_bytes(b"qdmt-source")
    db = tmp_path / "hvac.sqlite"
    _make_operational_db(db, rooftop_models=("OLD-50TJ-A", "OLD-50TJ-B"))

    _patch_build(monkeypatch, _failing_rooftop_loader(partial_models=("PARTIAL",)))

    build_db.build_database(qdmt, data_dir / "miraco.xlsx", db, skip_miraco=True)

    assert _rooftop_models(db) == ["OLD-50TJ-A", "OLD-50TJ-B"]
    assert _qdmt_model(db) == "BUILT-MODEL"
    events = _rooftop_events(db)
    assert [status for status, _, _ in events] == ["FAILED"]
    assert events[0][1]["preserved_previous_tables"] is True
    assert "synthetic Rooftop source corruption" in (events[0][2] or "")
    with sqlite3.connect(db) as connection:
        assert latest_successful_import(connection, "rooftop") is None


def test_missing_rooftop_workbook_preserves_previous_catalog(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    qdmt = data_dir / "qdmt.xlsx"
    qdmt.write_bytes(b"qdmt-source")
    db = tmp_path / "hvac.sqlite"
    _make_operational_db(db, rooftop_models=("OLD-50TJS-1",))

    # Use the real loader: with no workbook and no CSV fallbacks it raises, which
    # is exactly the "missing workbook" scenario.
    from rooftop_loader import build_rooftop_tables as real_loader

    _patch_build(monkeypatch, real_loader)

    build_db.build_database(qdmt, data_dir / "miraco.xlsx", db, skip_miraco=True)

    assert _rooftop_models(db) == ["OLD-50TJS-1"]
    assert [status for status, _, _ in _rooftop_events(db)] == ["FAILED"]


def test_invalid_rooftop_source_data_preserves_previous_catalog(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    qdmt = data_dir / "qdmt.xlsx"
    qdmt.write_bytes(b"qdmt-source")
    db = tmp_path / "hvac.sqlite"
    _make_operational_db(db, rooftop_models=("OLD-50TFF-1",))

    _patch_build(monkeypatch, _failing_rooftop_loader())

    build_db.build_database(qdmt, data_dir / "miraco.xlsx", db, skip_miraco=True)

    assert _rooftop_models(db) == ["OLD-50TFF-1"]
    events = _rooftop_events(db)
    assert events[0][0] == "FAILED"
    assert "ValueError" in (events[0][2] or "")


def test_zero_row_rooftop_load_preserves_previous_catalog(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    qdmt = data_dir / "qdmt.xlsx"
    qdmt.write_bytes(b"qdmt-source")
    db = tmp_path / "hvac.sqlite"
    _make_operational_db(db, rooftop_models=("OLD-50TJ-Z",))

    def empty_loader(connection, _data_dir, source_files=None):
        connection.execute(
            "CREATE TABLE rooftop_equipment_model ("
            "id INTEGER PRIMARY KEY, model TEXT NOT NULL)"
        )
        return 0

    _patch_build(monkeypatch, empty_loader)

    build_db.build_database(qdmt, data_dir / "miraco.xlsx", db, skip_miraco=True)

    assert _rooftop_models(db) == ["OLD-50TJ-Z"]
    events = _rooftop_events(db)
    assert events[0][0] == "FAILED"
    assert "no equipment records" in (events[0][2] or "")


def test_csv_fallback_success_records_successful_rooftop_import(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    qdmt = data_dir / "qdmt.xlsx"
    qdmt.write_bytes(b"qdmt-source")
    db = tmp_path / "hvac.sqlite"
    _make_operational_db(db, rooftop_models=("OLD-50TJ-A",))

    from rooftop_loader import build_rooftop_tables as real_loader
    from tests.test_rooftop_provenance import _csv_fallbacks

    _csv_fallbacks(data_dir)
    _patch_build(monkeypatch, real_loader)

    build_db.build_database(qdmt, data_dir / "miraco.xlsx", db, skip_miraco=True)

    with sqlite3.connect(db) as connection:
        success = latest_successful_import(connection, "rooftop")
        count = connection.execute(
            "SELECT COUNT(*) FROM rooftop_equipment_model"
        ).fetchone()[0]
    assert success is not None
    assert count == 3
    assert success["records_imported"] == 3
    assert len(success["validation_summary"]["source_files_read"]) == 7
    assert _rooftop_models(db) != ["OLD-50TJ-A"]


def test_csv_fallback_failure_preserves_previous_catalog(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    qdmt = data_dir / "qdmt.xlsx"
    qdmt.write_bytes(b"qdmt-source")
    db = tmp_path / "hvac.sqlite"
    _make_operational_db(db, rooftop_models=("OLD-50TJ-A", "OLD-50TJ-B"))

    from rooftop_loader import build_rooftop_tables as real_loader

    # Present but unusable CSV fallbacks: the real loader fails on the malformed
    # schema, which must not cost us the existing Rooftop catalog.
    (data_dir / "50TJS_Models.csv").write_text("Wrong,Columns\n1,2\n", encoding="utf-8")
    _patch_build(monkeypatch, real_loader)

    build_db.build_database(qdmt, data_dir / "miraco.xlsx", db, skip_miraco=True)

    assert _rooftop_models(db) == ["OLD-50TJ-A", "OLD-50TJ-B"]
    assert [status for status, _, _ in _rooftop_events(db)] == ["FAILED"]


def test_qdmt_and_miraco_success_with_rooftop_failure_keeps_rooftop_data(
    tmp_path, monkeypatch,
):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    qdmt = data_dir / "qdmt.xlsx"
    qdmt.write_bytes(b"qdmt-source")
    miraco = data_dir / "miraco.xlsx"
    miraco.write_bytes(b"miraco-source")
    db = tmp_path / "hvac.sqlite"
    _make_operational_db(db, rooftop_models=("OLD-50TJ-A",))

    _patch_build(monkeypatch, _failing_rooftop_loader())

    build_db.build_database(qdmt, miraco, db)

    with sqlite3.connect(db) as connection:
        qdmt_success = latest_successful_import(connection, "qdmt")
        miraco_success = latest_successful_import(connection, "miraco")
        miraco_count = connection.execute(
            "SELECT COUNT(*) FROM miraco_equipment_model"
        ).fetchone()[0]
    assert qdmt_success is not None
    assert miraco_success is not None
    assert miraco_count == 1
    assert _rooftop_models(db) == ["OLD-50TJ-A"]
    assert [status for status, _, _ in _rooftop_events(db)] == ["FAILED"]


def test_unpreservable_rooftop_catalog_aborts_whole_build(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    qdmt = data_dir / "qdmt.xlsx"
    qdmt.write_bytes(b"qdmt-source")
    db = tmp_path / "hvac.sqlite"
    _make_operational_db(db, rooftop_models=("OLD-50TJ-A", "OLD-50TJ-B"))

    _patch_build(monkeypatch, _failing_rooftop_loader())

    def refuse(*_args, **_kwargs):
        raise build_db.BuildError("cannot reproduce previous rooftop tables")

    monkeypatch.setattr(build_db, "_restore_catalog_tables", refuse)

    with pytest.raises(build_db.BuildError, match="cannot reproduce previous"):
        build_db.build_database(qdmt, data_dir / "miraco.xlsx", db, skip_miraco=True)

    # Nothing in the operational catalog may change when the build aborts.
    assert _rooftop_models(db) == ["OLD-50TJ-A", "OLD-50TJ-B"]
    assert _qdmt_model(db) == "PRESERVE-ME"
    with sqlite3.connect(db) as connection:
        assert connection.execute(
            "SELECT value FROM _metadata WHERE key='qdmt_sha256'"
        ).fetchone()[0] == "old-historical-hash"
        assert latest_successful_import(connection, "qdmt") is None
    assert not list(tmp_path.glob(".*.tmp.sqlite"))


def test_incomplete_restoration_aborts_whole_build(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    qdmt = data_dir / "qdmt.xlsx"
    qdmt.write_bytes(b"qdmt-source")
    db = tmp_path / "hvac.sqlite"
    _make_operational_db(db, rooftop_models=("OLD-50TJ-A",))

    _patch_build(monkeypatch, _failing_rooftop_loader())
    # Report zero tables restored while the operational DB still has one.
    monkeypatch.setattr(build_db, "_restore_catalog_tables", lambda *_args: 0)

    with pytest.raises(build_db.BuildError, match="could not be preserved"):
        build_db.build_database(qdmt, data_dir / "miraco.xlsx", db, skip_miraco=True)

    assert _rooftop_models(db) == ["OLD-50TJ-A"]
    assert _qdmt_model(db) == "PRESERVE-ME"


def test_no_previous_rooftop_catalog_allows_build_without_rooftop_tables(
    tmp_path, monkeypatch,
):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    qdmt = data_dir / "qdmt.xlsx"
    qdmt.write_bytes(b"qdmt-source")
    db = tmp_path / "hvac.sqlite"
    _make_operational_db(db)

    _patch_build(monkeypatch, _failing_rooftop_loader())

    build_db.build_database(qdmt, data_dir / "miraco.xlsx", db, skip_miraco=True)

    assert _rooftop_models(db) == []
    assert _qdmt_model(db) == "BUILT-MODEL"
    events = _rooftop_events(db)
    assert events[0][0] == "FAILED"
    assert events[0][1]["preserved_previous_tables"] is False
