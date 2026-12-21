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
            fan_speed="High",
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
        )
    )

    candidate = next(result for result in results if result.model_number == "38BB-55-E")
    assert not candidate.suitable
    assert candidate.source["airflow_esp_inwg"] is None
    assert candidate.source["cooling_esp_inwg"] is None
    assert candidate.airflow == 0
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


def test_airflow_and_cooling_are_resolved_from_the_same_esp_operating_point():
    connection = sqlite3.connect(":memory:")
    connection.executescript("""
        CREATE TABLE equipment_model (
            id INTEGER, system_model TEXT, nominal_class_kbtu REAL,
            rated_cooling_btuh REAL, max_esp_inwg REAL, power_supply TEXT,
            indoor_model TEXT, outdoor_model TEXT, indoor_dimensions_mm TEXT,
            outdoor_dimensions_mm TEXT, eer_btu_wh REAL
        );
        CREATE TABLE airflow_point (
            equipment_model_id INTEGER, fan_speed TEXT,
            esp_inwg REAL, airflow_cfm REAL
        );
        CREATE TABLE cooling_performance (
            equipment_model_id INTEGER, fan_speed TEXT,
            total_capacity_btuh REAL, sensible_capacity_btuh REAL,
            esp_inwg REAL, indoor_db_c REAL, indoor_wb_c REAL,
            outdoor_db_c REAL, is_anomaly INTEGER
        );
        CREATE TABLE sound_level (
            equipment_model_id INTEGER, fan_speed TEXT,
            esp_inwg REAL, sound_dba REAL
        );
        CREATE TABLE heating_performance (
            equipment_model_id INTEGER, fan_speed TEXT,
            outdoor_condition TEXT, esp_inwg REAL, total_capacity_btuh REAL
        );
        INSERT INTO equipment_model VALUES (
            1, 'TEST-MODEL', 4, 40000, 1.0, '220V',
            'INDOOR-1', 'OUTDOOR-1', '', '', 3.0
        );
        INSERT INTO equipment_model VALUES (
            2, 'NO-COMMON-MODEL', 4, 40000, 1.0, '220V',
            'INDOOR-2', 'OUTDOOR-2', '', '', 3.0
        );
        INSERT INTO equipment_model VALUES (
            3, 'INTERPOLATED-MODEL', 4, 40000, 1.0, '220V',
            'INDOOR-3', 'OUTDOOR-3', '', '', 3.0
        );
        INSERT INTO equipment_model VALUES (
            4, 'NO-FAN-SPEED-MODEL', 4, 40000, 1.0, '220V',
            'INDOOR-4', 'OUTDOOR-4', '', '', 3.0
        );
        INSERT INTO airflow_point VALUES
            (1, 'High', 0.30, 1000),
            (1, 'High', 0.50, 900),
            (2, 'High', 0.30, 1000),
            (3, 'High', 0.30, 900),
            (3, 'High', 0.50, 800);
        INSERT INTO cooling_performance VALUES
            (1, 'High', 41000, 31000, 0.40, 27, 19, 43, 0),
            (1, 'High', 39000, 30000, 0.50, 27, 19, 43, 0),
            (2, 'High', 41000, 31000, 0.40, 27, 19, 43, 0),
            (3, 'High', 42000, 32000, 0.30, 27, 19, 43, 0),
            (3, 'High', 38000, 28000, 0.50, 27, 19, 43, 0);
        INSERT INTO sound_level VALUES (1, 'High', 0.50, 55);
        INSERT INTO heating_performance VALUES (1, 'High', '2/1°C', 0.50, 30000);
    """)
    engine = EquipmentSelectionEngine(EquipmentRepository(connection))

    results = engine.select(EquipmentSelectionRequest(
        catalog_label="Test",
        catalog_prefix="",
        required_capacity=35000,
        required_sensible_capacity=25000,
        required_airflow=800,
        required_esp=0.40,
        required_esp_source_reference="synthetic aligned-point regression fixture",
        required_esp_source_kind="USER_ENTERED",
        fan_speed="High",
        outdoor_db_c=43,
    ))

    candidate = next(result for result in results if result.model_number == "TEST-MODEL")
    assert candidate.source["airflow_esp_inwg"] == pytest.approx(0.40)
    assert candidate.source["cooling_esp_inwg"] == pytest.approx(0.40)
    assert candidate.airflow == pytest.approx(950)
    assert candidate.capacity == pytest.approx(41000)
    evidence = candidate.source["operating_point_evidence"]
    assert evidence["target_esp_inwg"] == pytest.approx(0.40)
    assert evidence["airflow"]["method"] == "linear_bracketed"
    assert evidence["airflow"]["lower_esp_inwg"] == pytest.approx(0.30)
    assert evidence["airflow"]["upper_esp_inwg"] == pytest.approx(0.50)
    assert evidence["cooling"]["method"] == "catalog_exact"

    interpolated = next(
        result for result in results if result.model_number == "INTERPOLATED-MODEL"
    )
    interpolated_evidence = interpolated.source["operating_point_evidence"]
    assert interpolated.airflow == pytest.approx(850.0)
    assert interpolated.capacity == pytest.approx(40000.0)
    assert interpolated.legacy_row[5] == pytest.approx(30000.0)
    assert interpolated_evidence["airflow"]["method"] == "linear_bracketed"
    assert interpolated_evidence["cooling"]["method"] == "linear_bracketed"
    assert interpolated_evidence["cooling"]["lower_esp_inwg"] == pytest.approx(0.30)
    assert interpolated_evidence["cooling"]["upper_esp_inwg"] == pytest.approx(0.50)

    rejected = next(result for result in results if result.model_number == "NO-COMMON-MODEL")
    assert "operating_point_evidence" not in rejected.source
    assert rejected.source["airflow_esp_inwg"] is None
    assert rejected.source["cooling_esp_inwg"] is None
    assert rejected.airflow == 0
    assert not rejected.suitable
    assert "no common ESP operating point" in rejected.to_legacy_row()[15]

    no_fan_speed = next(
        result for result in results if result.model_number == "NO-FAN-SPEED-MODEL"
    )
    assert not no_fan_speed.suitable
    assert no_fan_speed.source["fan_speed_resolved"] is None
    assert "fan speed High unavailable" in no_fan_speed.to_legacy_row()[15]

    sound_limited = engine.select(EquipmentSelectionRequest(
        catalog_label="Test",
        catalog_prefix="",
        required_capacity=35000,
        required_sensible_capacity=25000,
        required_airflow=800,
        required_esp=0.40,
        required_esp_source_reference="synthetic sound regression fixture",
        required_esp_source_kind="USER_ENTERED",
        fan_speed="High",
        outdoor_db_c=43,
        max_sound_dba=50,
    ))
    missing_sound = next(
        result for result in sound_limited if result.model_number == "NO-COMMON-MODEL"
    )
    assert not missing_sound.suitable
    assert "sound level is required but missing" in missing_sound.to_legacy_row()[15]
    connection.close()
