"""Phase 1 integration: legacy catalogs, provenance retention, DB copies.

This module checks the seams between the four Phase 1 pieces:

* the legacy catalogs (QDMT, Miraco, rooftop, diffusers) reachable through the
  registry without changing their data;
* a project selection keeping its provenance across a re-import and a version
  bump;
* the working and packaged database copies staying identical.
"""
from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from catalog.adapters import default_adapter_registry
from catalog.existing import (
    bootstrap_registry,
    compare_database_copies,
    sync_database_copies,
    verify_registry_consistency,
)
from catalog.import_engine import ImportEngine
from catalog.registry import CatalogRegistry, SqliteRegistryStore
from equipment_selection.registry_repository import RegistryCatalogSource

ROOT = Path(__file__).resolve().parents[1]

CSV = """\
Model,Category,Nominal Class kBTU,Rated Cooling BTUH,Sensible Capacity BTUH,\
Rated Heating BTUH,Airflow CFM,ESP inwg,Sound dBA,Power Supply,Refrigerant,\
Liquid Line,Gas Line,Dimensions mm,Weight kg,EER,Source Page
AU-24K,duct_split,24,24000,16800,26000,800,0.30,45.5,220-240/1/50,R410A,\
3/8",5/8",1000 x 250 x 700 mm,32,11.5,12
"""


@pytest.fixture()
def workspace(tmp_path):
    database = tmp_path / "hvac_equipment.sqlite"
    shutil.copy(ROOT / "hvac_equipment.sqlite", database)
    connection = sqlite3.connect(database)
    registry = CatalogRegistry(SqliteRegistryStore(connection))
    bootstrap_registry(connection, registry, replace_existing=True)
    source = tmp_path / "aurora.csv"
    source.write_text(CSV, encoding="utf-8")
    return connection, registry, source


def test_legacy_catalogs_are_registered_and_consistent(workspace):
    connection, registry, _ = workspace
    catalog_ids = {entry.catalog_id for entry in registry.list(latest_only=False)}
    assert {"qdmt", "miraco", "rooftop", "al_andalosia_diffusers"} <= catalog_ids
    assert verify_registry_consistency(connection, registry) == []


def test_legacy_carrier_selection_still_works_through_the_registry(workspace):
    connection, registry, _ = workspace
    source_layer = RegistryCatalogSource(registry)
    results = source_layer.select(
        connection, "qdmt", required_capacity=24000, required_esp=0.04,
        required_esp_source_reference="test HAP report: SYS-1",
        required_esp_source_kind="HAP_IMPORT",
        indoor_db_c=27.0, indoor_wb_c=19.0, outdoor_db_c=43.0,
    )
    assert results
    assert all(result.model_number for result in results)


def test_legacy_prefixes_are_preserved(workspace):
    _, registry, _ = workspace
    assert registry.resolve_prefix("qdmt") == ""
    assert registry.resolve_prefix("miraco") == "miraco_"
    assert registry.resolve_prefix("rooftop") == "rooftop_"


def test_selection_provenance_survives_a_reimport(workspace):
    connection, registry, source = workspace
    engine = ImportEngine(connection, registry, adapters=default_adapter_registry())
    kwargs = dict(
        catalog_id="aurora", catalog_name="Aurora Ducted Split",
        manufacturer="Aurora", category="duct_split", adapter_id="generic",
    )
    engine.apply(engine.plan(source, **kwargs))

    source_layer = RegistryCatalogSource(registry)
    first = source_layer.select(
        connection, "aurora", required_capacity=24000, required_esp=0.30,
        required_esp_source_reference="Aurora test equipment schedule",
        required_esp_source_kind="USER_ENTERED",
        indoor_db_c=27.0, indoor_wb_c=19.0, outdoor_db_c=43.0,
    )
    saved_provenance = first[0].source["catalog_sha256"]
    assert saved_provenance

    # Re-importing the identical file changes nothing.
    second = engine.apply(engine.plan(source, **kwargs))
    assert second.status == "unchanged"
    again = source_layer.select(
        connection, "aurora", required_capacity=24000, required_esp=0.30,
        required_esp_source_reference="Aurora test equipment schedule",
        required_esp_source_kind="USER_ENTERED",
        indoor_db_c=27.0, indoor_wb_c=19.0, outdoor_db_c=43.0,
    )
    assert again[0].source["catalog_sha256"] == saved_provenance


def test_selection_provenance_survives_a_version_bump(workspace):
    connection, registry, source = workspace
    engine = ImportEngine(connection, registry, adapters=default_adapter_registry())
    base = dict(
        catalog_id="aurora", catalog_name="Aurora Ducted Split",
        manufacturer="Aurora", category="duct_split", adapter_id="generic",
    )
    engine.apply(engine.plan(source, **base))
    source_layer = RegistryCatalogSource(registry)
    v1 = source_layer.select(
        connection, "aurora", version="1", required_capacity=24000,
        required_esp=0.30,
        required_esp_source_reference="Aurora test equipment schedule",
        required_esp_source_kind="USER_ENTERED",
        indoor_db_c=27.0, indoor_wb_c=19.0, outdoor_db_c=43.0,
    )
    v1_sha = v1[0].source["catalog_sha256"]

    # A newer version lands alongside the old one.
    engine.apply(engine.plan(source, version="2", **base))
    assert registry.get("aurora").version == "2"

    # The old version is still selectable and still reports its own provenance.
    still_v1 = source_layer.select(
        connection, "aurora", version="1", required_capacity=24000,
        required_esp=0.30,
        required_esp_source_reference="Aurora test equipment schedule",
        required_esp_source_kind="USER_ENTERED",
        indoor_db_c=27.0, indoor_wb_c=19.0, outdoor_db_c=43.0,
    )
    assert still_v1[0].source["catalog_sha256"] == v1_sha
    assert still_v1[0].source["catalog_version"] == "1"


def test_registry_survives_a_reconnect(workspace, tmp_path):
    connection, registry, source = workspace
    engine = ImportEngine(connection, registry, adapters=default_adapter_registry())
    engine.apply(engine.plan(
        source, catalog_id="aurora", catalog_name="Aurora Ducted Split",
        manufacturer="Aurora", category="duct_split", adapter_id="generic",
    ))
    reopened = CatalogRegistry.from_sqlite(connection)
    assert reopened.get("aurora").record_count == 1


def test_database_copies_are_byte_identical():
    report = compare_database_copies()
    assert report["root_exists"] and report["packaged_exists"]
    assert report["identical"], report
    assert report["row_count_differences"] == {}


def test_sync_database_copies_is_a_no_op_when_already_identical(tmp_path):
    root = tmp_path / "root.sqlite"
    packaged = tmp_path / "pkg" / "packaged.sqlite"
    shutil.copy(ROOT / "hvac_equipment.sqlite", root)
    packaged.parent.mkdir(parents=True)
    shutil.copy(root, packaged)
    result = sync_database_copies(root, packaged)
    assert result["changed"] is False
    assert result["identical"] is True


def test_sync_database_copies_repairs_a_stale_copy(tmp_path):
    root = tmp_path / "root.sqlite"
    packaged = tmp_path / "pkg" / "packaged.sqlite"
    shutil.copy(ROOT / "hvac_equipment.sqlite", root)
    packaged.parent.mkdir(parents=True)
    packaged.write_bytes(b"stale")

    dry = sync_database_copies(root, packaged, dry_run=True)
    assert dry["changed"] is False
    assert packaged.read_bytes() == b"stale"

    result = sync_database_copies(root, packaged)
    assert result["changed"] is True
    assert result["identical"] is True
