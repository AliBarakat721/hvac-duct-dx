"""Integration tests for the combined Phase 1a + Phase 1b stack.

Phase 1a extracted equipment selection into ``equipment_selection`` and Phase 1b
added read-only catalog provenance verification. Both touch ``main.py`` startup,
so these tests pin the combined behaviour:

* the selection engine still selects from the same catalog families;
* catalog identity is consistent between the selection and verification layers;
* startup verification is a single read-only pass and never rebuilds anything;
* a failed Rooftop import leaves the preserved Rooftop tables queryable.
"""
from __future__ import annotations

import shutil
import sqlite3
import time
from pathlib import Path

import pytest

import build_db
from catalog_verification import VerificationStatus, verify_all_catalogs
from equipment_selection import (
    CATALOGS,
    EquipmentRepository,
    EquipmentSelectionEngine,
    EquipmentSelectionRequest,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
BUNDLED_DB = REPO_ROOT / "hap" / "resources" / "hvac_equipment.sqlite"


@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _read_only(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)
    connection.execute("PRAGMA query_only = ON")
    return connection


def _snapshot(db_path: Path) -> tuple[list[tuple], dict[str, list[tuple]]]:
    with _read_only(db_path) as connection:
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
        contents = {}
        for table in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            contents[table] = connection.execute(
                f"SELECT * FROM {quoted} ORDER BY rowid"
            ).fetchall()
    return schema, contents


@pytest.mark.skipif(not BUNDLED_DB.is_file(), reason="bundled catalog database missing")
def test_selection_engine_selects_from_bundled_catalog_with_provenance_layer():
    with _read_only(BUNDLED_DB) as connection:
        engine = EquipmentSelectionEngine(EquipmentRepository(connection))
        request = EquipmentSelectionRequest(
            catalog_label="QDMT Duct Split (12-60 kBTU)",
            catalog_prefix="",
            required_capacity=24000.0,
            required_airflow=800.0,
            required_esp=0.2,
            required_esp_source_reference="G01.RTF#system-esp",
            required_esp_source_kind="HAP_IMPORT",
            fan_speed="Any",
            phase_filter="Any",
            indoor_db_c=27.0,
            indoor_wb_c=19.0,
            outdoor_db_c=43.0,
        )
        first = engine.select(request)
        second = engine.select(request)

    assert first, "selection engine returned no candidates from the bundled catalog"
    assert [result.to_legacy_row() for result in first] == [
        result.to_legacy_row() for result in second
    ]


def test_selection_catalog_families_align_with_verification_catalog_ids():
    prefixes = {spec.prefix for spec in CATALOGS}
    assert prefixes == {None, "", "miraco_", "rooftop_"}

    with _read_only(BUNDLED_DB) as connection:
        results = verify_all_catalogs(BUNDLED_DB, REPO_ROOT / "data")
        assert {result.catalog_id for result in results} == {"qdmt", "miraco", "rooftop"}
        assert all(
            result.status in set(VerificationStatus) for result in results
        )
        assert connection.execute("PRAGMA query_only").fetchone()[0] == 1


@pytest.mark.skipif(not BUNDLED_DB.is_file(), reason="bundled catalog database missing")
def test_startup_verification_is_read_only_and_does_not_rebuild(tmp_path):
    database = tmp_path / "hvac_equipment.sqlite"
    shutil.copyfile(BUNDLED_DB, database)
    before = _snapshot(database)

    results = verify_all_catalogs(database, REPO_ROOT / "data")

    assert len(results) == 3
    assert _snapshot(database) == before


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


def _failing_rooftop_loader():
    def loader(connection, _data_dir, source_files=None):
        raise ValueError("synthetic Rooftop corruption")

    return loader


def test_failed_rooftop_import_keeps_preserved_tables_queryable(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    qdmt = data_dir / "qdmt.xlsx"
    qdmt.write_bytes(b"qdmt-source")
    db = tmp_path / "hvac.sqlite"

    monkeypatch.setattr(build_db, "load_qdmt_tables", _populate_staged_qdmt)
    monkeypatch.setattr(build_db, "load_manual_unit_overrides", lambda *_args: None)
    monkeypatch.setattr(build_db, "create_indexes", lambda *_args: None)
    monkeypatch.setattr(build_db, "validate_database", lambda *_args, **_kwargs: None)

    from rooftop_loader import build_rooftop_tables as real_rooftop_loader
    from tests.test_rooftop_provenance import _csv_fallbacks

    _csv_fallbacks(data_dir)
    monkeypatch.setattr(build_db, "build_rooftop_tables", real_rooftop_loader)
    build_db.build_database(qdmt, data_dir / "miraco.xlsx", db, skip_miraco=True)

    monkeypatch.setattr(build_db, "build_rooftop_tables", _failing_rooftop_loader())
    build_db.build_database(qdmt, data_dir / "miraco.xlsx", db, skip_miraco=True)

    with _read_only(db) as connection:
        rows = connection.execute(
            "SELECT system_model FROM rooftop_equipment_model ORDER BY id"
        ).fetchall()
        engine = EquipmentSelectionEngine(EquipmentRepository(connection))
        clause, flag = engine.repository.anomaly_filter("rooftop_cooling_performance")
        assert isinstance(clause, str) and isinstance(flag, bool)
    assert len(rows) == 3

    results = verify_all_catalogs(db, data_dir)
    rooftop = next(result for result in results if result.catalog_id == "rooftop")
    assert rooftop.status is not VerificationStatus.MATCH


def test_app_startup_runs_one_read_only_verification_pass(qapp, monkeypatch):
    import main

    calls = []

    def verify(*args, **kwargs):
        calls.append((args, kwargs))
        return ()

    monkeypatch.setattr(main, "verify_all_catalogs", verify)
    window = main.App()
    try:
        window.show()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            from PySide6.QtWidgets import QApplication

            QApplication.processEvents()
            time.sleep(0.025)
            worker = window._catalog_verification_worker
            if calls and worker is not None and worker.isFinished():
                QApplication.processEvents()
                break
        assert len(calls) == 1
        assert window.selection_engine is not None
        assert window.catalog_status_indicator.text() == "Catalogs: no data"
        assert window.catalog_status_indicator.toolTip() == ""
    finally:
        window.close()
