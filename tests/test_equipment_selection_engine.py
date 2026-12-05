"""Tests for the selection engine without importing the Qt application."""
import sqlite3
from pathlib import Path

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
                fan_speed="Any",
                outdoor_db_c=43,
            )
        )
        assert any(result.model_number == expected for result in results)
