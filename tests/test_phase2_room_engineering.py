from pathlib import Path

import pytest

from extractors import RTFNativeText
from hap.models import SourceValue
from hap.normalization import convert, parse_number
from room_engineering.integration import _value
from room_engineering.calculations import CalculationError, aggregate_loads
from project_persistence import create_project_document, load_project, restore_engineering_data, save_project
from room_engineering import (
    MatchStatus,
    RoomEngineering,
    RoomEngineeringResult,
    air_changes_per_hour,
    area_from_dimensions,
    import_hap_text,
    match_rooms,
    volume_from_area_height,
)

ROOT = Path(__file__).parents[1]


def _settings():
    return {
        "diffuser_application": "office_priv", "diffuser_type": "Circular (CCD)",
        "diffuser_max_nc": 35.0, "diffuser_max_dp_inwg": 0.20,
        "energy_hours_per_year": 2000, "energy_tariff": "0.20", "energy_currency": "USD",
        "diffuser_room_width_ft": 20.0, "diffuser_room_length_ft": 20.0,
        "diffuser_ceiling_height_ft": 10.0,
    }


def test_numeric_and_unit_normalization_distinguishes_missing_and_invalid():
    assert parse_number(None).state == "missing"
    assert parse_number("1,234.5").value == pytest.approx(1234.5)
    assert parse_number("1.234,5").value == pytest.approx(1234.5)
    assert parse_number("1,234,567").value == pytest.approx(1234567)
    assert parse_number(".5").value == pytest.approx(0.5)
    assert parse_number("not-a-number").state == "invalid"
    assert convert(100, "ft²", "area") == pytest.approx(9.290304)
    assert convert(1000, "CFM", "airflow") == pytest.approx(0.47194745)
    assert convert(10, "MBH", "load") == pytest.approx(2930.7107)



def test_unsupported_hap_unit_is_not_relabelled_as_canonical_si():
    source = SourceValue(
        value="12000", unit="BTU/hr", normalized_value=12000.0,
        normalized_unit="unsupported-load-unit", source_section="Cooling",
        source_line=42,
    )
    normalized = _value(source, "load", "W", "report#sha256")
    assert normalized is not None
    assert normalized.value is None
    assert normalized.unit == "W"
    assert normalized.state == "invalid_unit"
    assert normalized.raw_value == "12000"
    assert normalized.raw_unit == "BTU/hr"
    with pytest.raises(CalculationError, match="valid, normalized"):
        aggregate_loads(normalized)


def test_room_calculations_have_explicit_units_and_validate_inputs():
    assert area_from_dimensions(5, 4).value == 20
    assert volume_from_area_height(20, 3).value == 60
    assert air_changes_per_hour(0.5, 60).value == pytest.approx(30)
    with pytest.raises(ValueError):
        area_from_dimensions(0, 4)


def test_g01_rtf_becomes_canonical_room_data_with_provenance():
    text = RTFNativeText().extract(ROOT / "tests/hap/fixtures/G01.RTF")
    _parsed, result = import_hap_text(text, report_id="G01.RTF#fixture")
    assert result.validation_status == "warning"
    assert len(result.rooms) == 1
    room = result.rooms[0]
    assert room.room_id == "G01:zone-1:space-g01"
    assert room.area_m2.value == pytest.approx(693.1 * 0.09290304)
    assert room.loads.total_cooling_w is None
    assert room.loads.sensible_cooling_w.value == pytest.approx(21300 * 0.29307107)
    assert room.airflow.supply_m3_s.value == pytest.approx(995 * 0.00047194745)
    assert room.area_m2.source_report == "G01.RTF#fixture"
    assert room.area_m2.source_line is not None
    assert room.volume_m3 is None


def test_multi_system_text_import_aggregates_each_air_system_section():
    text = RTFNativeText().extract(ROOT / "tests/hap/fixtures/G01.RTF")
    _parsed, result = import_hap_text(text + "\n" + text.replace("G01", "G02"), report_id="combined#fixture")
    assert len(result.rooms) == 2
    assert [room.source_report for room in result.rooms] == ["combined#fixture", "combined#fixture"]


def test_matching_is_deterministic_and_never_positional():
    imported = [RoomEngineering("hap-1", "Office"), RoomEngineering("hap-2", "Missing")]
    app = [RoomEngineering("app-2", "Office"), RoomEngineering("app-1", "Office")]
    matches = match_rooms(imported, app)
    assert matches[0].status is MatchStatus.AMBIGUOUS
    assert matches[1].status is MatchStatus.UNMATCHED
    confirmed = match_rooms(imported[:1], app, {"hap-1": "app-2"})
    assert confirmed[0].status is MatchStatus.CONFIRMED
    assert confirmed[0].application_room_id == "app-2"


def test_room_engineering_persistence_round_trip_preserves_missing_values(tmp_path):
    result = RoomEngineeringResult((RoomEngineering("R1", "Office"),), "report#hash", "warning")
    document = create_project_document({}, _settings(), engineering_data={"room_engineering": result.to_dict()})
    path = tmp_path / "phase2.ductdx"
    save_project(path, document)
    loaded = load_project(path)
    restored = restore_engineering_data(loaded)["room_engineering"]
    round_trip = RoomEngineeringResult.from_dict(restored)
    assert round_trip.rooms[0].volume_m3 is None
    assert round_trip.rooms[0].room_id == "R1"
    assert round_trip.source_report == "report#hash"
