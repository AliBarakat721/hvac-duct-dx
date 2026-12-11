"""Phase 3: multi-room and shared-system selection through the real service."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from diffuser_selection import DiffuserSelectionRequest, DiffuserSelectionService
from equipment_selection import (
    APPLICATION_ROOFTOP,
    EquipmentSelectionService,
    RequirementStatus,
    aggregate_system_requirement,
    requirement_from_room,
)

ROOT = Path(__file__).resolve().parents[1]


def _service():
    return EquipmentSelectionService(sqlite3.connect(ROOT / "hvac_equipment.sqlite"))


def _room(room_id, total, sensible, cfm, **overrides):
    payload = {
        "room_id": room_id,
        "room_name": f"Room {room_id}",
        "system_id": "SYS-A",
        "total_btu": total,
        "sensible_btu": sensible,
        "cfm": cfm,
        "design_indoor_db_c": 27.0,
        "design_indoor_wb_c": 19.0,
        "design_outdoor_db_c": 43.0,
    }
    payload.update(overrides)
    return payload


def test_single_room_selection_uses_only_eligible_catalogs():
    service = _service()
    requirement = requirement_from_room(
        _room("R-1", 24_000, 18_000, 800),
        required_esp_inwg=0.15,
        required_esp_source_reference="SYS-A system schedule",
        required_esp_source_kind="USER_ENTERED",
    )
    outcome = service.candidates_for(requirement)

    assert set(outcome.catalogs_considered) == {"qdmt", "miraco"}
    assert "rooftop" not in outcome.catalogs_considered
    assert outcome.acceptable
    for candidate in outcome.acceptable:
        assert candidate.catalog_id in {"qdmt", "miraco"}


def test_rooftop_application_considers_only_rooftop_catalog():
    service = _service()
    requirement = requirement_from_room(
        _room("R-1", 60_000, 42_000, 1_800),
        application=APPLICATION_ROOFTOP,
        required_esp_inwg=0.15,
        required_esp_source_reference="SYS-A system schedule",
        required_esp_source_kind="USER_ENTERED",
    )
    outcome = service.candidates_for(requirement)
    assert outcome.catalogs_considered == ("rooftop",)


def test_shared_system_aggregation_selects_one_larger_unit():
    service = _service()
    first = requirement_from_room(
        _room("R-1", 12_000, 9_000, 400),
        required_esp_inwg=0.12,
        required_esp_source_reference="SYS-A system schedule",
        required_esp_source_kind="USER_ENTERED",
    )
    second = requirement_from_room(
        _room("R-2", 12_000, 9_000, 400),
        required_esp_inwg=0.12,
        required_esp_source_reference="SYS-A system schedule",
        required_esp_source_kind="USER_ENTERED",
    )
    combined = aggregate_system_requirement([first, second], system_id="SYS-A")

    outcome = service.candidates_for(combined)
    assert outcome.acceptable
    best = outcome.best()
    # The combined 24,000 Btu/h load must be met by one unit, not two 12k units.
    assert best.catalog_total_capacity_btuh >= 24_000
    assert combined.units["served_rooms"] == ["R-1", "R-2"]


def test_individual_room_requirements_are_preserved_in_the_system_requirement():
    first = requirement_from_room(_room("R-1", 12_000, 9_000, 400))
    second = requirement_from_room(_room("R-2", 15_000, 11_000, 500))
    combined = aggregate_system_requirement([first, second], system_id="SYS-A")
    assert combined.room_id == "system:SYS-A"
    assert combined.required_total_capacity_btuh == 27_000
    assert combined.units["served_rooms"] == ["R-1", "R-2"]
    assert "Room R-1" in combined.room_name and "Room R-2" in combined.room_name


def test_invalid_requirement_does_not_run_a_catalog_search():
    service = _service()
    requirement = requirement_from_room(_room("R-1", 0, 0, 0))
    assert requirement.status is RequirementStatus.INCOMPLETE
    outcome = service.candidates_for(requirement)
    assert outcome.catalogs_considered == ()
    assert outcome.evaluated_count == 0
    assert outcome.notes


def test_equipment_service_rejects_requirement_for_wrong_expected_system():
    service = _service()
    requirement = requirement_from_room(_room("R-1", 24_000, 18_000, 800))
    with pytest.raises(ValueError, match="does not match expected_system_id"):
        service.candidates_for(requirement, expected_system_id="SYS-B")


def test_diffuser_service_rejects_request_for_wrong_expected_system():
    request = DiffuserSelectionRequest(
        room_id="R-1", equipment_id="AHU-1", room_airflow_cfm=400,
        equipment_airflow_cfm=995, metadata={"system_id": "SYS-A"},
    )
    with pytest.raises(ValueError, match="does not match expected_system_id"):
        DiffuserSelectionService().select(request, expected_system_id="SYS-B")


def test_every_candidate_carries_catalog_identity_and_provenance():
    service = _service()
    requirement = requirement_from_room(_room("R-1", 24_000, 18_000, 800), required_esp_inwg=0.15)
    outcome = service.candidates_for(requirement)
    for candidate in outcome.acceptable:
        assert candidate.catalog_id
        assert candidate.catalog_version
        assert candidate.catalog_name
        assert candidate.equipment_id
        assert candidate.provenance.get("catalog_id")



def test_system_aggregation_rejects_mixed_design_conditions():
    first = requirement_from_room(
        _room("R-1", 12_000, 9_000, 400),
        required_esp_inwg=0.12,
    )
    second = requirement_from_room(
        _room("R-2", 12_000, 9_000, 400, design_outdoor_db_c=40.0),
        required_esp_inwg=0.12,
    )

    with pytest.raises(ValueError, match="design_outdoor_db_c"):
        aggregate_system_requirement([first, second], system_id="SYS-A")


def test_equipment_service_blocks_catalog_search_without_design_conditions():
    service = _service()
    requirement = requirement_from_room(
        {
            "room_id": "R-1",
            "room_name": "Room R-1",
            "system_id": "SYS-A",
            "total_btu": 24_000,
            "sensible_btu": 18_000,
            "cfm": 800,
        },
        required_esp_inwg=0.15,
        required_esp_source_reference="SYS-A system schedule",
        required_esp_source_kind="USER_ENTERED",
    )

    outcome = service.candidates_for(requirement)

    assert outcome.catalogs_considered == ()
    assert outcome.evaluated_count == 0
    assert "design conditions required" in outcome.notes[0]


def test_equipment_service_requires_heating_outdoor_condition_for_heating_load():
    service = _service()
    requirement = requirement_from_room(
        _room("R-1", 24_000, 18_000, 800, heating_btu=6_000),
        required_esp_inwg=0.15,
        required_esp_source_reference="SYS-A system schedule",
        required_esp_source_kind="USER_ENTERED",
    )

    outcome = service.candidates_for(requirement)

    assert outcome.catalogs_considered == ()
    assert "heating outdoor design condition is required" in outcome.notes[0]