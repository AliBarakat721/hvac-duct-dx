"""Phase 3 x Phase 2 integration: the official room contract drives selection.

These tests use real ``room_engineering.RoomEngineering`` instances (not mocks
and not the legacy fallback dictionaries) so the adapter, unit conversion,
provenance, missing-value handling, multi-room aggregation and the full
selection/persistence chain are exercised against the integrated Phase 2 API.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from room_engineering import (
    EngineeringValue,
    RoomAirflow,
    RoomEngineering,
    RoomEngineeringResult,
    RoomLoads,
)

from equipment_selection import (
    BTUH_PER_W,
    CFM_PER_M3_S,
    PHASE2_CONTRACT,
    EquipmentSelectionService,
    RequirementStatus,
    aggregate_system_requirement,
    load_room_engineering_result,
    provenance_for_room,
    requirement_from_room,
    requirement_from_room_engineering,
    requirements_from_room_engineering_result,
    room_engineering_to_input,
    rooms_grouped_by_system,
)

ROOT = Path(__file__).resolve().parents[1]


def _ev(value, unit, *, raw=None, raw_unit=None, section="Cooling", line=10):
    return EngineeringValue(
        value=value,
        unit=unit,
        source="hap_report",
        source_section=section,
        source_line=line,
        source_report="G01.RTF#fixture",
        state="extracted",
        raw_value=raw if raw is not None else value,
        raw_unit=raw_unit or unit,
    )


def _room(
    room_id="G01:zone-1:space-g01",
    *,
    total_w=5000.0,
    sensible_w=4000.0,
    heating_w=None,
    airflow_m3_s=0.5,
    system_id="G01",
    name="Office",
):
    return RoomEngineering(
        room_id=room_id,
        room_name=name,
        system_id=system_id,
        zone_id="zone-1",
        loads=RoomLoads(
            total_cooling_w=_ev(total_w, "W", raw=17061.0, raw_unit="Btu/hr")
            if total_w is not None else None,
            sensible_cooling_w=_ev(sensible_w, "W") if sensible_w is not None else None,
            heating_w=_ev(heating_w, "W") if heating_w is not None else None,
        ),
        airflow=RoomAirflow(
            supply_m3_s=_ev(airflow_m3_s, "m³/s", raw=1060.0, raw_unit="CFM")
            if airflow_m3_s is not None else None,
        ),
        source_report="G01.RTF#fixture",
        source_sections=("Cooling",),
        extraction_metadata={"hap_space_id": room_id, "hap_zone_id": "zone-1"},
        validation_status="passed",
    )


def _service():
    return EquipmentSelectionService(sqlite3.connect(ROOT / "hvac_equipment.sqlite"))


# ---------------------------------------------------------------- conversions


def test_adapter_converts_si_room_to_catalog_units():
    source = room_engineering_to_input(_room())
    assert source.room_id == "G01:zone-1:space-g01"
    assert source.system_id == "G01"
    assert source.total_btuh == pytest.approx(5000.0 * BTUH_PER_W)
    assert source.sensible_btuh == pytest.approx(4000.0 * BTUH_PER_W)
    assert source.airflow_cfm == pytest.approx(0.5 * CFM_PER_M3_S)
    # Explicit, documented factors only.
    assert source.total_btuh == pytest.approx(17060.708165)
    assert source.airflow_cfm == pytest.approx(1059.4400016, rel=1e-6)


def test_requirement_records_conversion_and_raw_provenance():
    requirement = requirement_from_room_engineering(_room(), required_esp_inwg=0.15)
    provenance = requirement.provenance
    assert provenance["contract"] == PHASE2_CONTRACT
    assert provenance["source_report"] == "G01.RTF#fixture"
    assert provenance["room_id"] == "G01:zone-1:space-g01"
    assert provenance["validation_status"] == "passed"

    total = provenance["values"]["total_cooling"]
    assert total["si_value"] == 5000.0
    assert total["si_unit"] == "W"
    assert total["raw_value"] == 17061.0
    assert total["raw_unit"] == "Btu/hr"
    assert total["conversion_factor"] == BTUH_PER_W
    assert total["catalog_unit"] == "Btu/hr"

    airflow = provenance["values"]["supply_airflow"]
    assert airflow["raw_unit"] == "CFM"
    assert airflow["si_unit"] == "m³/s"


def test_missing_values_stay_missing_and_never_become_zero_capacity():
    room = _room(total_w=None, sensible_w=None, airflow_m3_s=None)
    requirement = requirement_from_room_engineering(room)

    assert requirement.status is RequirementStatus.INCOMPLETE
    assert requirement.required_total_capacity_btuh == 0.0
    assert requirement.required_sensible_capacity_btuh is None
    assert requirement.required_airflow_cfm is None
    # Absence is explicit in provenance, not silently zero.
    assert requirement.provenance["values"]["total_cooling"] == {"present": False}
    assert requirement.provenance["values"]["supply_airflow"] == {"present": False}


def test_adapter_blocks_room_with_invalid_source_unit_state():
    room = _room()
    room.validation_status = "error"
    room.validation_messages = ["Unsupported HAP unit 'BTU/min'."]
    with pytest.raises(ValueError, match="INVALID_ROOM_ENGINEERING"):
        room_engineering_to_input(room)


def test_adapter_rejects_a_legacy_mapping_instead_of_guessing():
    with pytest.raises(TypeError):
        room_engineering_to_input({"room_id": "R1", "total_btu": 18000})


# ------------------------------------------------------------- identity rules


def test_requirements_keep_each_room_identity_without_positional_matching():
    result = RoomEngineeringResult(
        rooms=(
            _room("G01:zone-1:space-a", name="Office"),
            _room("G01:zone-1:space-b", name="Office", total_w=3000.0, airflow_m3_s=0.3),
        ),
        source_report="G01.RTF#fixture",
        validation_status="passed",
    )
    requirements = requirements_from_room_engineering_result(result)
    assert [item.room_id for item in requirements] == [
        "G01:zone-1:space-a", "G01:zone-1:space-b"]
    # Same display name, distinct stable ids: no name-based collapsing.
    assert len({item.room_id for item in requirements}) == 2


def test_grouping_uses_explicit_system_ids_only():
    result = RoomEngineeringResult(
        rooms=(
            _room("A-1", system_id="SYS-A"),
            _room("A-2", system_id="SYS-A"),
            _room("B-1", system_id="SYS-B"),
        ),
        source_report="report",
        validation_status="passed",
    )
    grouped = rooms_grouped_by_system(result)
    assert set(grouped) == {"SYS-A", "SYS-B"}
    assert [room.room_id for room in grouped["SYS-A"]] == ["A-1", "A-2"]


def test_shared_system_aggregation_sums_real_phase2_rooms():
    result = RoomEngineeringResult(
        rooms=(_room("A-1", total_w=5000.0, sensible_w=4000.0, airflow_m3_s=0.5),
               _room("A-2", total_w=3000.0, sensible_w=2400.0, airflow_m3_s=0.3)),
        source_report="report",
        validation_status="passed",
    )
    requirements = requirements_from_room_engineering_result(result)
    aggregated = aggregate_system_requirement(requirements, system_id="G01")

    assert aggregated.room_id == "system:G01"
    assert aggregated.required_total_capacity_btuh == pytest.approx(8000.0 * BTUH_PER_W)
    assert aggregated.required_airflow_cfm == pytest.approx(0.8 * CFM_PER_M3_S)
    assert aggregated.units["served_rooms"] == ["A-1", "A-2"]


def test_duplicate_room_ids_are_rejected_by_aggregation():
    result = RoomEngineeringResult(
        rooms=(_room("A-1"), _room("A-1")),
        source_report="report",
        validation_status="error",
    )
    requirements = requirements_from_room_engineering_result(result)
    with pytest.raises(ValueError):
        aggregate_system_requirement(requirements, system_id="G01")


# -------------------------------------------------------------- persistence


def test_persisted_phase2_payload_rebuilds_official_model():
    result = RoomEngineeringResult(
        rooms=(_room(),), source_report="G01.RTF#fixture", validation_status="passed")
    payload = result.to_dict()
    rebuilt = load_room_engineering_result(payload)
    assert isinstance(rebuilt, RoomEngineeringResult)
    assert rebuilt.rooms[0].room_id == "G01:zone-1:space-g01"
    assert rebuilt.rooms[0].loads.total_cooling_w.value == 5000.0


def test_unsupported_contract_version_is_reported_not_ignored():
    with pytest.raises(ValueError):
        load_room_engineering_result({"contract": "room-engineering/v99", "rooms": []})


# ------------------------------------------------------------ legacy support


def test_legacy_mapping_path_still_produces_a_valid_requirement():
    legacy = {
        "room_id": "R-1", "room_name": "Room 1", "system_id": "SYS-A",
        "total_btu": 24_000, "sensible_btu": 18_000, "cfm": 800,
    }
    requirement = requirement_from_room(legacy, required_esp_inwg=0.15)
    assert requirement.status is RequirementStatus.VALID
    assert requirement.required_total_capacity_btuh == 24_000
    assert requirement.provenance["input_states"]["total"] == "extracted"
    assert requirement.provenance["input_states"]["heating"] == "missing"


# --------------------------------------------------------------- full chain


def test_real_phase2_room_selects_and_confirms_equipment():
    room = _room(total_w=5275.0, sensible_w=3810.0, airflow_m3_s=0.354)
    requirement = requirement_from_room_engineering(
        room,
        required_esp_inwg=0.15,
        required_esp_source_reference=room.source_report,
        required_esp_source_kind="HAP_IMPORT",
    )
    assert requirement.status is RequirementStatus.VALID

    service = _service()
    outcome = service.candidates_for(requirement)
    assert outcome.has_candidates, outcome.notes
    best = outcome.best()
    assert best.is_acceptable

    selection = service.confirm(requirement, best, confirmed_by="test")
    contract = selection.downstream_contract()

    # The catalog-rated airflow is a distinct downstream input, never replaced
    # by the room's design airflow.
    assert contract["rated_airflow_cfm"] == best.catalog_airflow_cfm
    assert contract["rated_airflow_cfm"] != pytest.approx(requirement.required_airflow_cfm)
    assert contract["room_id"] == "G01:zone-1:space-g01"
    assert contract["system_id"] == "G01"
    assert contract["catalog"]["catalog_id"] == best.catalog_id

    revalidation = service.revalidate(selection, requirement)
    assert revalidation.status.value == "current"


def test_requirement_provenance_survives_confirmation():
    room = _room(total_w=5275.0, sensible_w=3810.0, airflow_m3_s=0.354)
    requirement = requirement_from_room_engineering(
        room,
        required_esp_inwg=0.15,
        required_esp_source_reference=room.source_report,
        required_esp_source_kind="HAP_IMPORT",
    )
    service = _service()
    outcome = service.candidates_for(requirement)
    best = outcome.best()
    selection = service.confirm(requirement, best, confirmed_by="test")

    snapshot = selection.requirement_snapshot
    assert snapshot["provenance"]["contract"] == PHASE2_CONTRACT
    assert snapshot["provenance"]["source_report"] == "G01.RTF#fixture"
    assert snapshot["provenance"]["values"]["total_cooling"]["si_unit"] == "W"


def test_provenance_helper_is_pure_and_complete():
    record = provenance_for_room(_room())
    assert record["contract"] == PHASE2_CONTRACT
    assert record["zone_id"] == "zone-1"
    assert record["extraction_metadata"]["hap_space_id"] == "G01:zone-1:space-g01"
    assert set(record["values"]) >= {
        "total_cooling", "sensible_cooling", "heating", "supply_airflow", "area"}
