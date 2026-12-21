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
    assert candidate.source["airflow_esp_inwg"] == 0.0
    assert "airflow data only to 0.00 in.wg" in candidate.to_legacy_row()[15]
    assert "cooling operating point below required ESP" in candidate.to_legacy_row()[15]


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



def test_engine_rejects_airflow_and_cooling_rows_at_different_esp_points():
    connection = sqlite3.connect(":memory:")
    connection.executescript("""
        CREATE TABLE equipment_model (
            id INTEGER, system_model TEXT, nominal_class_kbtu REAL,
            rated_cooling_btuh REAL, max_esp_inwg REAL, power_supply TEXT,
            indoor_model TEXT, outdoor_model TEXT, indoor_dimensions_mm TEXT,
            outdoor_dimensions_mm TEXT, eer_btu_wh REAL
        );
        CREATE TABLE cooling_performance (
            equipment_model_id INTEGER, fan_speed TEXT, indoor_db_c REAL,
            indoor_wb_c REAL, outdoor_db_c REAL, total_capacity_btuh REAL,
            sensible_capacity_btuh REAL, esp_inwg REAL, is_anomaly INTEGER
        );
        CREATE TABLE airflow_point (
            equipment_model_id INTEGER, fan_speed TEXT, esp_inwg REAL,
            airflow_cfm REAL
        );
        CREATE TABLE sound_level (
            equipment_model_id INTEGER, fan_speed TEXT, esp_inwg REAL,
            sound_dba REAL
        );
        CREATE TABLE heating_performance (
            equipment_model_id INTEGER, fan_speed TEXT, outdoor_condition TEXT,
            esp_inwg REAL, total_capacity_btuh REAL
        );
        INSERT INTO equipment_model VALUES (
            1, 'TEST-UNIT', 30, 30000, 0.5, '220-240/1/50',
            'INDOOR-1', 'OUTDOOR-1', NULL, NULL, 3.2
        );
        INSERT INTO cooling_performance VALUES (
            1, 'High', 27, 19, 43, 30000, 22000, 0.30, 0
        );
        INSERT INTO airflow_point VALUES (1, 'High', 0.20, 1000);
        INSERT INTO sound_level VALUES (1, 'High', 0.20, 45);
    """)
    engine = EquipmentSelectionEngine(EquipmentRepository(connection))
    results = engine.select(
        EquipmentSelectionRequest(
            catalog_label="Test",
            catalog_prefix="",
            required_capacity=25000,
            required_sensible_capacity=18000,
            required_airflow=800,
            required_esp=0.10,
            required_esp_source_reference="test schedule / ESP",
            required_esp_source_kind="USER_ENTERED",
            fan_speed="High",
            outdoor_db_c=43,
        )
    )

    candidate = results[0]
    assert candidate.suitable is False
    assert candidate.source["airflow_esp_inwg"] == pytest.approx(0.20)
    assert candidate.source["cooling_esp_inwg"] == pytest.approx(0.30)
    assert candidate.source["operating_point_reconciled"] is False
    assert "do not share the same ESP operating point" in candidate.to_legacy_row()[15]


def test_confirmed_selection_does_not_promote_unapproved_catalog_point_to_verified():
    from equipment_selection.requirements import EquipmentRequirement
    from equipment_selection.service import EquipmentSelectionService

    connection = sqlite3.connect(ROOT / "hvac_equipment.sqlite")
    service = EquipmentSelectionService(connection)
    requirement = EquipmentRequirement(
        room_id="ROOM-TEST",
        room_name="Test Room",
        system_id="SYSTEM-TEST",
        application="duct_split",
        required_total_capacity_btuh=25000,
        required_sensible_capacity_btuh=18000,
        required_heating_capacity_btuh=20000,
        required_airflow_cfm=780,
        required_esp_inwg=0.16,
        design_outdoor_db_c=43,
        provenance={
            "required_esp": {
                "status": "SOURCE_RECORDED",
                "value_inwg": 0.16,
                "source_reference": "test HAP report / SYSTEM-TEST ESP",
                "source_kind": "HAP_IMPORT",
            }
        },
    )
    outcome = service.candidates_for(requirement, fan_speed="High")
    candidate = next(
        item for item in outcome.acceptable if item.model == "53QDMT30-718"
    )
    confirmed = service.confirm(
        requirement, candidate, confirmed_by="operating-point-test"
    )

    assert confirmed.available_esp_provenance["status"] == "UNVERIFIED_CATALOG_POINT"
    assert confirmed.available_esp_provenance["operating_point_reconciled"] is True
    assert confirmed.available_esp_provenance["manufacturer_operating_point_approved"] is False
    assert confirmed.available_esp_provenance["verification_reason"]
