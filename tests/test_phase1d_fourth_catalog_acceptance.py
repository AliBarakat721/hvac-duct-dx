"""Phase 1d mandatory acceptance test.

A brand-new manufacturer ("Aurora") that nobody wrote an adapter for must be
able to travel the whole pipeline:

    register -> import -> validate -> store -> retrieve -> select

...without a single change to the equipment selection engine. This is the test
that proves the catalog layer is generic rather than a Carrier/Miraco special
case.
"""
from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from catalog.adapters import default_adapter_registry
from catalog.existing import bootstrap_registry, verify_registry_consistency
from catalog.import_engine import ImportEngine, load_canonical_catalog
from catalog.registry import CatalogRegistry, SqliteRegistryStore
from equipment_selection.registry_repository import RegistryCatalogSource

ROOT = Path(__file__).resolve().parents[1]

AURORA_CSV = """\
Model,Category,Nominal Class kBTU,Rated Cooling BTUH,Sensible Capacity BTUH,\
Rated Heating BTUH,Airflow CFM,ESP inwg,Sound dBA,Power Supply,Refrigerant,\
Liquid Line,Gas Line,Dimensions mm,Weight kg,EER,Source Page,Fan Speed,Indoor DB C,Indoor WB C,Outdoor DB C,Heating Outdoor Condition
AU-24K,duct_split,24,24000,16800,26000,800,0.30,45.5,220-240/1/50,R410A,\
3/8",5/8",1000 x 250 x 700 mm,32,11.5,12,High,27,19,43,2/1°C
AU-36K,duct_split,36,36000,25200,38000,1200,0.40,49.0,380-415/3/50,R410A,\
3/8",3/4",1200 x 300 x 800 mm,45,10.9,13,High,27,19,43,2/1°C
"""


@pytest.fixture()
def workspace(tmp_path):
    database = tmp_path / "hvac_equipment.sqlite"
    shutil.copy(ROOT / "hvac_equipment.sqlite", database)
    connection = sqlite3.connect(database)
    registry = CatalogRegistry(SqliteRegistryStore(connection))
    bootstrap_registry(connection, registry, replace_existing=True)
    source = tmp_path / "aurora.csv"
    source.write_text(AURORA_CSV, encoding="utf-8")
    return connection, registry, source


def test_fourth_catalog_travels_the_whole_pipeline(workspace):
    connection, registry, source = workspace
    engine = ImportEngine(connection, registry, adapters=default_adapter_registry())

    # 1. The registry does not know Aurora yet, and the file has no adapter.
    assert not registry.exists("aurora")

    # 2. Plan: the engine discovers the generic adapter from the headings alone.
    #    No adapter_id is supplied, so this also proves that a vendor adapter
    #    cannot hijack a brand-new manufacturer's file.
    plan = engine.plan(
        source,
        catalog_id="aurora",
        catalog_name="Aurora Ducted Split",
        manufacturer="Aurora",
        category="duct_split",
        source_document="Aurora 2024 Catalogue",
    )
    assert plan.adapter_id == "generic"
    assert plan.can_apply
    assert len(plan.records) == 2

    # 3. Validate: every record passes schema validation.
    assert not plan.blocking_issues

    # 4. Apply: transactional write plus registry registration.
    result = engine.apply(plan)
    assert result.ok
    assert result.integrity == "ok"

    # 5. Registered: discoverable through the registry's stable interface.
    entry = registry.get("aurora")
    assert entry.table_prefix == "aurora_"
    assert entry.record_count == 2
    assert entry.validation_status == "valid"
    assert "aurora" in {e.catalog_id for e in registry.list(manufacturer="Aurora")}

    # 6. Stored + retrieved: canonical records with provenance.
    records = load_canonical_catalog(connection, entry.table_prefix, catalog_id="aurora")
    assert [record.values["model"] for record in records] == ["AU-24K", "AU-36K"]
    assert records[0].values["liquid_line_in"] == "3/8"
    assert records[0].provenance.manufacturer == "Aurora"

    # 7. Selected: the untouched selection engine runs against the new catalog.
    source_layer = RegistryCatalogSource(registry)
    results = source_layer.select(
        connection, "aurora", required_capacity=24000, required_airflow=800,
        required_esp=0.30,
        required_esp_source_reference="Aurora test equipment schedule",
        required_esp_source_kind="USER_ENTERED",
        indoor_db_c=27.0,
        indoor_wb_c=19.0,
        outdoor_db_c=43.0,
    )
    assert results
    best = results[0]
    assert best.model_number == "AU-24K"
    assert best.source["catalog_prefix"] == "aurora_"

    # 8. Provenance survives into the selection result.
    annotated = source_layer.annotate_results(results, "aurora")
    assert annotated[0].source["catalog_id"] == "aurora"
    assert annotated[0].source["catalog_sha256"] == entry.source_sha256
    assert annotated[0].source["manufacturer"] == "Aurora"

    # 9. The registry agrees with what is physically stored.
    assert verify_registry_consistency(connection, registry) == []


def test_fourth_catalog_is_selectable_through_the_ui_catalog_list(workspace):
    connection, registry, source = workspace
    engine = ImportEngine(connection, registry, adapters=default_adapter_registry())
    engine.apply(engine.plan(
        source, catalog_id="aurora", catalog_name="Aurora Ducted Split",
        manufacturer="Aurora", category="duct_split", adapter_id="generic",
    ))
    source_layer = RegistryCatalogSource(registry)
    labels = [spec.label for spec in source_layer.catalog_specs()]
    assert "Aurora Ducted Split" in labels
    assert labels[0] == "All Catalogs"
    assert source_layer.entry_for_label("Aurora Ducted Split").catalog_id == "aurora"


def test_selection_engine_has_no_catalog_layer_dependency():
    """The selection engine must stay free of registry/adapter knowledge."""
    engine_source = (ROOT / "equipment_selection" / "engine.py").read_text(
        encoding="utf-8"
    )
    for forbidden in ("catalog.registry", "catalog.adapters", "ImportEngine",
                      "openpyxl", "pandas"):
        assert forbidden not in engine_source


def test_disabled_catalog_is_refused_by_the_selection_interface(workspace):
    connection, registry, source = workspace
    engine = ImportEngine(connection, registry, adapters=default_adapter_registry())
    engine.apply(engine.plan(
        source, catalog_id="aurora", catalog_name="Aurora Ducted Split",
        manufacturer="Aurora", category="duct_split", adapter_id="generic",
    ))
    registry.disable("aurora")
    source_layer = RegistryCatalogSource(registry)
    with pytest.raises(ValueError):
        source_layer.select(connection, "aurora", required_capacity=24000)
    assert "Aurora Ducted Split" not in [
        spec.label for spec in source_layer.catalog_specs()
    ]


def test_generic_import_does_not_invent_performance_conditions(tmp_path):
    database = tmp_path / "minimal.sqlite"
    shutil.copy(ROOT / "hvac_equipment.sqlite", database)
    connection = sqlite3.connect(database)
    registry = CatalogRegistry(SqliteRegistryStore(connection))
    bootstrap_registry(connection, registry, replace_existing=True)
    source = tmp_path / "minimal.csv"
    source.write_text(
        "Model,Category,Nominal Class kBTU,Rated Cooling BTUH,Sensible Capacity BTUH,Rated Heating BTUH,Airflow CFM,ESP inwg\\n"
        "MIN-24,duct_split,24,24000,16800,26000,800,0.30\\n",
        encoding="utf-8",
    )
    importer = ImportEngine(connection, registry, adapters=default_adapter_registry())
    result = importer.apply(importer.plan(
        source, catalog_id="minimal", catalog_name="Minimal",
        manufacturer="Minimal", category="duct_split", adapter_id="generic",
    ))
    assert result.ok
    assert connection.execute("SELECT COUNT(*) FROM minimal_airflow_point").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM minimal_cooling_performance").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM minimal_heating_performance").fetchone()[0] == 0
    connection.close()