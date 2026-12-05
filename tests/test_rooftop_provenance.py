from __future__ import annotations

import sqlite3
from pathlib import Path

from catalog_provenance import default_catalog_definitions, hash_catalog_sources
from rooftop_loader import build_rooftop_tables, rooftop_source_specs


def _write_csv(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    return path


def _csv_fallbacks(data_dir: Path) -> set[Path]:
    paths = {
        _write_csv(data_dir / "50TJS_Models.csv", (
            "Model,Nominal tons,Net cooling Btuh,Input kW,EER,Standard CFM,Compressor type,Refrigerant\n"
            "50TJS006,5,60000,6,10,2000,Scroll,R-410A\n"
        )),
        _write_csv(data_dir / "50TJS_Physical_English.csv", "Model,Unit weight lb\n50TJS006,700\n"),
        _write_csv(data_dir / "50TJS_Sound_Power.csv", "Model,Sound rating Bels\n50TJS006,8.4\n"),
        _write_csv(data_dir / "50TJS_Electrical_Data.csv", (
            "Model,MCA,MOCP,Compressor RLA each\n50TJS006,20,25,16\n"
        )),
        _write_csv(data_dir / "50TJProductData_Unit_Specs.csv", (
            "model,nominal_capacity_tons,nominal_capacity_kw,base_weight_kg,"
            "evaporator_motor_kw,cooling_min_cfm,rated_power,compressor_models,refrigerant\n"
            "50TJ015,15,52.755,800,5,6000,400-3-50,Scroll,R-410A\n"
        )),
        _write_csv(data_dir / "50TFF_Unit_Specs.csv", (
            "model,nominal_capacity_tons,nominal_capacity_kw,unit_weight_kg,"
            "evaporator_motor_kw,evaporator_fan_nominal_airflow_cfm,rated_voltage,"
            "compressor_type,refrigerant_type\n"
            "50TFF007,7.5,26.3775,350,1.5,3000,400-3-50,Scroll,R-410A\n"
        )),
        _write_csv(data_dir / "50TFF_Electrical_Data.csv", (
            "model,compressor_rla_a,mca_a,mocp_a\n50TFF007,10,20,25\n"
        )),
    }
    return paths


def test_rooftop_definition_tracks_three_workbooks_and_csv_fallbacks(tmp_path):
    fallback_paths = _csv_fallbacks(tmp_path)
    definition = default_catalog_definitions(tmp_path)["rooftop"]

    workbook_sources = [source for source in definition.sources if source.key in {"50tff", "50tj", "50tjs"}]
    csv_sources = [source for source in definition.sources if source.key.startswith("rooftop_csv_")]
    manifest = hash_catalog_sources(definition, root=tmp_path.parent)

    assert len(workbook_sources) == 3
    assert {source.path for source in csv_sources} == fallback_paths
    assert all(not source.required for source in workbook_sources)
    assert all(source.required for source in csv_sources)
    assert manifest.fingerprint is not None
    assert len([source for source in manifest.sources if source.key in {"50tff", "50tj", "50tjs"}]) == 3


def test_loader_reports_csv_files_actually_used_and_keeps_table_behavior(tmp_path):
    fallback_paths = _csv_fallbacks(tmp_path)
    source_files: list[Path] = []

    with sqlite3.connect(":memory:") as connection:
        rows_loaded = build_rooftop_tables(connection, tmp_path, source_files=source_files)
        model_count = connection.execute(
            "SELECT COUNT(*) FROM rooftop_equipment_model"
        ).fetchone()[0]

    assert rows_loaded == 3
    assert model_count == 3
    assert set(source_files) == fallback_paths
    assert {path for _, path, _ in rooftop_source_specs(tmp_path) if path.suffix == ".xlsx"} == {
        tmp_path / "50TFFProductData_reviewed.xlsx",
        tmp_path / "50TJProductData_extracted(1).xlsx",
        tmp_path / "50TJS_Product_Catalog_Complete_Database_corrected(1).xlsx",
    }


def test_rooftop_source_discovery_is_deterministic(tmp_path):
    _csv_fallbacks(tmp_path)
    (tmp_path / "a_50TJS_Models.csv").write_text(
        "Model,Nominal tons\n50TJS002,2\n", encoding="utf-8"
    )

    first = rooftop_source_specs(tmp_path)
    second = rooftop_source_specs(tmp_path)

    assert first == second
    assert next(path for key, path, _ in first if key.startswith("rooftop_csv_") and "Models" in path.name) == (
        tmp_path / "50TJS_Models.csv"
    )
