"""Generic import engine tests: plan, apply, rollback, idempotence, history."""
from __future__ import annotations

import sqlite3

import pytest

from catalog.adapters import default_adapter_registry
from catalog.errors import CatalogImportError, CatalogValidationError, SourceFormatError
from catalog.import_engine import (
    STATUS_DRY_RUN,
    STATUS_IMPORTED,
    STATUS_UNCHANGED,
    ImportEngine,
    load_canonical_catalog,
)
from catalog.registry import CatalogRegistry, SqliteRegistryStore
from catalog.storage import count_records, ensure_tables, read_records, write_records

CSV_HEADER = (
    "Model,Category,Nominal Class kBTU,Rated Cooling BTUH,Sensible Capacity BTUH,"
    "Rated Heating BTUH,Airflow CFM,ESP inwg,Sound dBA,Power Supply,Refrigerant,"
    "Liquid Line,Gas Line,Dimensions mm,Weight kg,EER,Source Page\n"
)


def _csv(path, rows, header=CSV_HEADER):
    path.write_text(header + "".join(rows), encoding="utf-8")
    return path


def _row(model, kbtu, btuh, cfm):
    return (
        f"{model},duct_split,{kbtu},{btuh},{int(btuh * 0.7)},{int(btuh * 1.05)},"
        f"{cfm},0.30,45.5,220-240/1/50,R410A,3/8\",5/8\",1000 x 250 x 700 mm,32,11.5,12\n"
    )


@pytest.fixture()
def engine(tmp_path):
    connection = sqlite3.connect(tmp_path / "catalog.sqlite")
    registry = CatalogRegistry(SqliteRegistryStore(connection))
    return ImportEngine(connection, registry, adapters=default_adapter_registry())


@pytest.fixture()
def source(tmp_path):
    return _csv(tmp_path / "aurora.csv", [_row("AU-24K", 24, 24000, 800),
                                          _row("AU-36K", 36, 36000, 1200)])


def _plan(engine, source, **overrides):
    kwargs = {
        "catalog_id": "aurora",
        "catalog_name": "Aurora Ducted Split",
        "manufacturer": "Aurora",
        "category": "duct_split",
        "adapter_id": "generic",
        "source_document": "Aurora 2024 Catalogue",
    }
    kwargs.update(overrides)
    return engine.plan(source, **kwargs)


def test_plan_builds_records_without_writing(engine, source):
    plan = _plan(engine, source)
    assert plan.can_apply
    assert len(plan.records) == 2
    assert plan.adapter_id == "generic"
    assert plan.table_prefix == "aurora_"
    assert plan.preview()
    assert engine.connection.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE name='aurora_equipment_model'"
    ).fetchone()[0] == 0


def test_apply_writes_canonical_rows_and_registers_the_catalog(engine, source):
    plan = _plan(engine, source)
    result = engine.apply(plan)
    assert result.ok and result.status == STATUS_IMPORTED
    assert result.integrity == "ok"
    assert count_records(engine.connection, "aurora_") == 2
    entry = engine.registry.get("aurora")
    assert entry.record_count == 2
    assert entry.source_sha256 == plan.source_sha256
    assert entry.adapter_id == "generic"
    assert entry.import_status == STATUS_IMPORTED


def test_stored_rows_keep_full_provenance(engine, source):
    engine.apply(_plan(engine, source))
    records = read_records(engine.connection, "aurora_", catalog_id="aurora")
    assert len(records) == 2
    provenance = records[0].provenance
    assert provenance is not None
    assert provenance.catalog_id == "aurora"
    assert provenance.manufacturer == "Aurora"
    assert provenance.catalog_version == "1"
    assert len(provenance.source_sha256) == 64
    assert provenance.adapter_id == "generic"
    assert provenance.import_run_id


def test_dry_run_reports_without_writing(engine, source):
    plan = _plan(engine, source)
    result = engine.apply(plan, dry_run=True)
    assert result.status == STATUS_DRY_RUN
    assert result.row_count == 2
    assert not engine.registry.exists("aurora")
    assert count_records(engine.connection, "aurora_") == 0


def test_reimporting_identical_content_is_idempotent(engine, source):
    engine.apply(_plan(engine, source))
    second = engine.apply(_plan(engine, source))
    assert second.status == STATUS_UNCHANGED
    assert count_records(engine.connection, "aurora_") == 2
    assert len(engine.history("aurora")) == 1


def test_changed_content_is_detected_and_applied(engine, source, tmp_path):
    engine.apply(_plan(engine, source))
    changed = _csv(tmp_path / "aurora2.csv",
                   [_row("AU-24K", 24, 24000, 800),
                    _row("AU-36K", 36, 36000, 1200),
                    _row("AU-48K", 48, 48000, 1600)])
    plan = _plan(engine, changed)
    assert not plan.unchanged
    result = engine.apply(plan)
    assert result.status == STATUS_IMPORTED
    assert count_records(engine.connection, "aurora_") == 3


def test_apply_rejects_source_changed_after_plan(engine, source):
    plan = _plan(engine, source)
    source.write_text(source.read_text(encoding="utf-8") + _row("AU-48K", 48, 48000, 1600),
                      encoding="utf-8")

    with pytest.raises(CatalogImportError, match="source changed after planning"):
        engine.apply(plan)

    assert count_records(engine.connection, "aurora_") == 0
    assert not engine.registry.exists("aurora")
    assert engine.history("aurora") == []


def test_source_hash_mismatch_preserves_existing_catalog(engine, source):
    engine.apply(_plan(engine, source))
    before_rows = engine.connection.execute(
        'SELECT system_model, rated_cooling_btuh FROM "aurora_equipment_model" ORDER BY id'
    ).fetchall()
    before_entry = engine.registry.get("aurora")
    plan = _plan(engine, source)
    source.write_text(source.read_text(encoding="utf-8") + _row("AU-48K", 48, 48000, 1600),
                      encoding="utf-8")

    with pytest.raises(CatalogImportError, match="source changed after planning"):
        engine.apply(plan)

    after_rows = engine.connection.execute(
        'SELECT system_model, rated_cooling_btuh FROM "aurora_equipment_model" ORDER BY id'
    ).fetchall()
    assert after_rows == before_rows
    assert engine.registry.get("aurora") == before_entry
    assert len(engine.history("aurora")) == 1


def test_version_bump_is_additive_and_leaves_the_old_version_intact(
    engine, source, tmp_path
):
    engine.apply(_plan(engine, source))
    v2 = _csv(tmp_path / "aurora_v2.csv",
              [_row("AU-24K", 24, 24000, 800),
               _row("AU-36K", 36, 36000, 1200),
               _row("AU-48K", 48, 48000, 1600)])
    plan = _plan(engine, v2, version="2")
    assert plan.table_prefix == "aurora_v2_"
    engine.apply(plan)
    assert count_records(engine.connection, "aurora_") == 2
    assert count_records(engine.connection, "aurora_v2_") == 3
    assert [entry.version for entry in engine.registry.versions("aurora")] == ["1", "2"]
    assert engine.registry.get("aurora").version == "2"


def test_duplicate_rows_inside_one_file_block_the_import(engine, tmp_path):
    source = _csv(tmp_path / "dup.csv", [_row("AU-24K", 24, 24000, 800)] * 2)
    plan = _plan(engine, source)
    assert plan.duplicates
    assert not plan.can_apply
    with pytest.raises(CatalogImportError):
        engine.apply(plan)
    assert count_records(engine.connection, "aurora_") == 0


def test_invalid_records_block_the_import_before_anything_is_written(engine, tmp_path):
    source = _csv(
        tmp_path / "negative.csv",
        ["AU-24K,duct_split,24,-24000,16800,26000,800,0.30,45.5,"
         "220-240/1/50,R410A,3/8\",5/8\",1000 x 250 x 700 mm,32,11.5,12\n"],
    )
    plan = _plan(engine, source)
    assert plan.blocking_issues
    with pytest.raises(CatalogValidationError):
        engine.apply(plan)
    assert count_records(engine.connection, "aurora_") == 0
    assert not engine.registry.exists("aurora")


def test_unsupported_file_format_is_rejected(engine, tmp_path):
    bogus = tmp_path / "catalog.pdf"
    bogus.write_bytes(b"%PDF-1.4")
    with pytest.raises(SourceFormatError):
        _plan(engine, bogus)


def test_rollback_restores_the_previous_state(engine, source, tmp_path):
    engine.apply(_plan(engine, source))
    before = count_records(engine.connection, "aurora_")
    changed = _csv(tmp_path / "aurora2.csv",
                   [_row("AU-24K", 24, 24000, 800)])
    result = engine.apply(_plan(engine, changed))
    assert count_records(engine.connection, "aurora_") == 1
    rolled = engine.rollback(result.run_id)
    assert rolled.status == "rolled_back"
    assert count_records(engine.connection, "aurora_") == before


def test_rollback_of_a_first_import_removes_the_catalog(engine, source):
    result = engine.apply(_plan(engine, source))
    engine.rollback(result.run_id)
    assert count_records(engine.connection, "aurora_") == 0
    assert not engine.registry.exists("aurora")


def test_history_and_issues_are_recorded(engine, source):
    result = engine.apply(_plan(engine, source))
    history = engine.history("aurora")
    assert len(history) == 1
    assert history[0]["run_id"] == result.run_id
    assert history[0]["status"] == STATUS_IMPORTED
    assert history[0]["row_count"] == 2
    assert isinstance(engine.issues_for(result.run_id), list)


def test_manual_mapping_overrides_default_column_detection(engine, tmp_path):
    source = tmp_path / "odd.csv"
    source.write_text(
        "Unit,Cap,Air\nAU-24K,24000,800\n", encoding="utf-8"
    )
    plan = _plan(engine, source, mapping={
        "model": "Unit", "total_capacity_btuh": "Cap", "airflow_cfm": "Air",
    })
    assert plan.mapping["model"] == "Unit"
    assert plan.records[0].values["airflow_cfm"] == 800.0


def test_mapping_to_a_missing_column_is_rejected(engine, source):
    from catalog.errors import MappingError

    with pytest.raises(MappingError):
        _plan(engine, source, mapping={"model": "No Such Column"})


def test_load_canonical_catalog_round_trips_every_field(engine, source):
    engine.apply(_plan(engine, source))
    records = load_canonical_catalog(engine.connection, "aurora_", catalog_id="aurora")
    values = records[0].values
    assert values["model"] == "AU-24K"
    assert values["total_capacity_btuh"] == 24000.0
    assert values["airflow_cfm"] == 800.0
    assert values["liquid_line_in"] == "3/8"
    assert values["refrigerant"] == "R410A"
    assert values["weight_kg"] == 32.0


def test_round_trip_preserves_required_identity_fields(engine, source):
    """A required canonical field must survive storage, not become NULL.

    Regression guard: ``category`` is required by the canonical schema, so a
    read-back that returned ``None`` would make a stored catalog fail its own
    validation and would hide the equipment family from consumers.
    """
    engine.apply(_plan(engine, source))
    records = load_canonical_catalog(engine.connection, "aurora_", catalog_id="aurora")
    for record in records:
        assert record.values["category"] == "duct_split"
        assert record.values["manufacturer"] == "Aurora"
        assert record.values["equipment_id"].startswith("aurora:")
        assert record.missing_required == ()


def test_older_catalog_tables_are_upgraded_additively(engine, source, tmp_path):
    """Tables created before the identity columns existed are migrated in place."""
    engine.apply(_plan(engine, source))
    engine.connection.execute('ALTER TABLE "aurora_equipment_model" DROP COLUMN category')
    engine.connection.execute('ALTER TABLE "aurora_equipment_model" DROP COLUMN manufacturer')
    engine.connection.commit()

    from catalog.storage import ensure_tables

    ensure_tables(engine.connection, "aurora_")
    columns = {
        row[1]
        for row in engine.connection.execute('PRAGMA table_info("aurora_equipment_model")')
    }
    assert {"category", "manufacturer", "extensions_json"} <= columns
    # Existing rows are preserved; only the new columns are NULL until rewritten.
    assert count_records(engine.connection, "aurora_") == 2



def test_al_andalosia_namespaced_audit_extensions_round_trip_sqlite(tmp_path):
    from catalog.adapters import AlAndalosiaAdapter
    from catalog.adapters.base import AdapterContext

    connection = sqlite3.connect(tmp_path / "andalosia.sqlite")
    adapter = AlAndalosiaAdapter()
    row = next(
        item for item in adapter.catalog_rows()
        if item["model"] == "4SCD-15" and item["neck_velocity_fpm"] == 500
    )
    mapping = adapter.default_mapping(row.keys())
    context = AdapterContext(
        catalog_id="al_andalosia",
        catalog_name="Al-Andalosia Diffuser Catalog",
        catalog_version="1",
        source_document="diffuser.pdf",
        default_manufacturer="Al-Andalosia",
        default_category="diffuser",
    )
    record = adapter.build_record(row, mapping, context, row_number=1)

    ensure_tables(connection, "andalosia_")
    write_records(connection, "andalosia_", [record])
    restored = read_records(connection, "andalosia_", catalog_id="al_andalosia")

    assert len(restored) == 1
    assert restored[0].extensions["al_andalosia:directional_flow_cfm_each"] == 159
    assert restored[0].extensions["al_andalosia:directional_flow_cfm_each_expected"] == 195
    assert restored[0].extensions["al_andalosia:directional_flow_balance_ok"] is False
    assert (
        restored[0].extensions["al_andalosia:catalog_ak_raw_ft2"]
        == row["catalog_ak_raw_ft2"]
    )
