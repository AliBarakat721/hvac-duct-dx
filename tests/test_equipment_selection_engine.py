"""Tests for the selection engine without importing the Qt application."""
import sqlite3
from pathlib import Path

import pytest

from equipment_selection import (
    EquipmentRepository,
    EquipmentSelectionEngine,
    EquipmentSelectionRequest,
)


ROOT = Path(__file__).resolve().parents[1]


def _engine():
    return EquipmentSelectionEngine(
        EquipmentRepository(sqlite3.connect(ROOT / "hvac_equipment.sqlite"))
    )


def test_engine_is_importable_without_qt_and_returns_named_results():
    results = _engine().select(
        EquipmentSelectionRequest(
            catalog_label="QDMT",
            catalog_prefix="",
            required_capacity=25_000,
            required_sensible_capacity=18_000,
            required_airflow=800,
            required_esp=0.16,
            required_esp_source_reference="test HAP report: SYSTEM-1",
            required_esp_source_kind="HAP_IMPORT",
            heating_load=20_000,
            heating_outdoor_condition="2/1°C",
            fan_speed="High",
            indoor_db_c=27,
            indoor_wb_c=19,
            outdoor_db_c=43,
        )
    )

    assert results
    best = next(result for result in results if result.model_number == "53QDMT30-718")
    assert best.model_id == 4
    assert best.catalog_id == "QDMT"
    assert best.capacity == 26_540
    assert best.airflow == 790
    assert best.to_legacy_row()[2] == best.model_number


def test_engine_supports_miraco_and_rooftop_table_families():
    engine = _engine()
    for label, prefix, expected in (
        ("Miraco", "miraco_", "38BB-90-E"),
        ("Rooftop", "rooftop_", "50LJS007"),
    ):
        results = engine.select(
            EquipmentSelectionRequest(
                catalog_label=label,
                catalog_prefix=prefix,
                required_capacity=50_000,
                required_sensible_capacity=30_000,
                required_airflow=1_800,
                required_esp=0.3,
                required_esp_source_reference="test equipment schedule, page 2",
                required_esp_source_kind="USER_ENTERED",
                fan_speed="Any",
                indoor_db_c=27,
                indoor_wb_c=19,
                outdoor_db_c=43,
            )
        )
        assert any(result.model_number == expected for result in results)


def test_required_esp_needs_airflow_and_cooling_points_at_that_pressure():
    results = _engine().select(
        EquipmentSelectionRequest(
            catalog_label="Miraco",
            catalog_prefix="miraco_",
            required_capacity=40_000,
            required_sensible_capacity=30_000,
            required_airflow=1_800,
            required_esp=0.4,
            required_esp_source_reference="test equipment schedule, page 2",
            required_esp_source_kind="USER_ENTERED",
            fan_speed="High",
            indoor_db_c=27,
            indoor_wb_c=19,
            outdoor_db_c=43,
        )
    )

    candidate = next(result for result in results if result.model_number == "38BB-55-E")
    assert not candidate.suitable
    assert candidate.source["airflow_esp_inwg"] is None
    assert "airflow operating point unavailable at required ESP" in candidate.to_legacy_row()[15]
    assert "cooling operating point unavailable at required ESP" in candidate.to_legacy_row()[15]


def test_generated_rooftop_performance_is_not_selectable():
    results = _engine().select(
        EquipmentSelectionRequest(
            catalog_label="Rooftop",
            catalog_prefix="rooftop_",
            required_capacity=60_000,
            required_sensible_capacity=40_000,
            required_airflow=2_000,
            required_esp=1.0,
            required_esp_source_reference="test HAP report: SYSTEM-1",
            required_esp_source_kind="HAP_IMPORT",
            fan_speed="Any",
            indoor_db_c=27,
            indoor_wb_c=19,
            outdoor_db_c=43,
        )
    )

    candidate = next(result for result in results if result.model_number == "50LJS007")
    assert not candidate.suitable
    assert candidate.source["performance_data_status"] == "generated_unverified"
    assert "generated estimates" in candidate.to_legacy_row()[15]


def test_direct_selection_api_requires_positive_esp_and_traceable_source():
    with pytest.raises(ValueError, match="traceable"):
        _engine().select(
            EquipmentSelectionRequest(
                catalog_label="QDMT",
                catalog_prefix="",
                required_capacity=25_000,
                required_airflow=800,
                required_esp=0.16,
            )
        )



def test_engine_does_not_substitute_an_unpublished_fan_speed():
    results = _engine().select(
        EquipmentSelectionRequest(
            catalog_label="Miraco",
            catalog_prefix="miraco_",
            required_capacity=40_000,
            required_airflow=1_800,
            required_esp=0.3,
            required_esp_source_reference="test equipment schedule, page 2",
            required_esp_source_kind="USER_ENTERED",
            fan_speed="Medium",
            indoor_db_c=27,
            indoor_wb_c=19,
            outdoor_db_c=43,
        )
    )

    candidate = next(result for result in results if result.model_number == "38BB-55-E")
    assert not candidate.suitable
    assert candidate.source["fan_speed_resolved"] is None
    assert "no substitution made" in candidate.to_legacy_row()[15]


@pytest.mark.parametrize("field", ["indoor_db_c", "indoor_wb_c", "outdoor_db_c"])
def test_engine_requires_explicit_design_conditions(field):
    values = {
        "indoor_db_c": 27,
        "indoor_wb_c": 19,
        "outdoor_db_c": 43,
    }
    values[field] = None
    with pytest.raises(ValueError, match="design"):
        _engine().select(
            EquipmentSelectionRequest(
                catalog_label="QDMT",
                catalog_prefix="",
                required_capacity=25_000,
                required_esp=0.16,
                required_esp_source_reference="test HAP report: SYSTEM-1",
                required_esp_source_kind="HAP_IMPORT",
                **values,
            )
        )


def test_engine_rejects_heating_load_without_explicit_outdoor_condition():
    with pytest.raises(ValueError, match="heating outdoor design condition"):
        _engine().select(
            EquipmentSelectionRequest(
                catalog_label="QDMT",
                catalog_prefix="",
                required_capacity=25_000,
                required_esp=0.16,
                required_esp_source_reference="test HAP report: SYSTEM-1",
                required_esp_source_kind="HAP_IMPORT",
                heating_load=10_000,
                indoor_db_c=27,
                indoor_wb_c=19,
                outdoor_db_c=43,
            )
        )