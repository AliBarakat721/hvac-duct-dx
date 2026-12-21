"""Regression tests for library-level canonical-room calculation gates."""

import pytest

from calculation_context import CalculationContext
from diffuser_selection import DiffuserSelectionRequest, DiffuserSelectionService
from equipment_selection import requirement_from_room
from integration import ProjectRoomService, RoomCandidate
from room_engineering import RoomEngineering
from tests.diffuser_test_support import approved_test_diffuser_service


SQUARE = ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0))


def _registry():
    service = ProjectRoomService()
    room = service.accept(
        "SYS-1",
        [RoomCandidate(candidate_id="CAD-1", name="Main Office", exterior_polygon_m=SQUARE)],
    ).accepted[0]
    return service, room


def _payload(room_id, system_id="SYS-1"):
    return {
        "room_id": room_id,
        "room_name": "Main Office",
        "system_id": system_id,
        "total_btu": 24_000,
        "sensible_btu": 18_000,
        "cfm": 800,
    }


def _approve(service, room):
    hap = RoomEngineering(
        room_id="HAP-1", room_name="Main Office", system_id=room.system_id,
        validation_status="passed",
    )
    service.confirm_source_mapping(
        room.room_id, "hap", hap.room_id, source_name=hap.room_name,
        source_system_id=hap.system_id, actor="Reviewer", reason="Confirmed mapping",
        engineering=hap.to_dict(),
    )
    service.approve(room.room_id, actor="Reviewer", reason="Approved calculation inputs")


def test_approved_canonical_room_succeeds_and_legacy_project_still_works():
    service, room = _registry()
    _approve(service, room)
    result = requirement_from_room(
        _payload(room.room_id), room_registry=service, project_key=None)
    assert result.room_id == room.room_id

    legacy = requirement_from_room(_payload("LEGACY-1"))
    assert legacy.is_valid


def test_unapproved_room_is_rejected_by_direct_library_api():
    service, room = _registry()
    with pytest.raises(ValueError, match="not approved"):
        requirement_from_room(_payload(room.room_id), room_registry=service)


def test_stale_room_is_rejected():
    service, room = _registry()
    _approve(service, room)
    service.update_geometry("SYS-1", room.room_id, ((0, 0), (5, 0), (5, 4), (0, 4)))
    with pytest.raises(ValueError, match="not approved and current"):
        requirement_from_room(_payload(room.room_id), room_registry=service)


def test_wrong_system_room_is_rejected():
    service, room = _registry()
    _approve(service, room)
    with pytest.raises(ValueError, match="belongs to system"):
        requirement_from_room(
            _payload(room.room_id, system_id="SYS-2"), room_registry=service)


def test_missing_hap_mapping_is_rejected():
    service, room = _registry()
    with pytest.raises(ValueError, match="not approved"):
        requirement_from_room(_payload(room.room_id), room_registry=service)


def test_rejected_room_is_rejected_even_with_a_prior_mapping():
    service, room = _registry()
    _approve(service, room)
    service.reject_approval(room.room_id, actor="Reviewer", reason="Inputs rejected")
    with pytest.raises(ValueError, match="not approved"):
        requirement_from_room(_payload(room.room_id), room_registry=service)


def test_diffuser_library_api_cannot_bypass_registry_gate():
    service, room = _registry()
    request = DiffuserSelectionRequest(
        room_id=room.room_id, equipment_id="AHU-1", room_airflow_cfm=400,
        equipment_airflow_cfm=995, metadata={"system_id": room.system_id},
    )
    with pytest.raises(ValueError, match="not approved"):
        DiffuserSelectionService().select(request, room_registry=service)

    _approve(service, room)
    result = approved_test_diffuser_service().select(request, room_registry=service)
    assert result.selected


def test_explicit_context_is_shared_by_equipment_and_diffuser_apis():
    service, room = _registry()
    context = CalculationContext.canonical(service)
    with pytest.raises(ValueError, match="not approved"):
        requirement_from_room(_payload(room.room_id), calculation_context=context)
    request = DiffuserSelectionRequest(
        room_id=room.room_id, equipment_id="AHU-1", room_airflow_cfm=400,
        equipment_airflow_cfm=995, metadata={"system_id": room.system_id},
    )
    with pytest.raises(ValueError, match="not approved"):
        DiffuserSelectionService().select(request, calculation_context=context)


def test_explicit_legacy_context_preserves_standalone_compatibility():
    context = CalculationContext.legacy()
    result = requirement_from_room(_payload("LEGACY-2"), calculation_context=context)
    assert result.is_valid
    request = DiffuserSelectionRequest(
        room_id="LEGACY-2", equipment_id="AHU-1", room_airflow_cfm=400,
        equipment_airflow_cfm=995,
    )
    assert approved_test_diffuser_service().select(
        request, calculation_context=context).selected


def test_context_cannot_be_mixed_with_registry_arguments():
    service, room = _registry()
    with pytest.raises(ValueError, match="instead of separate"):
        requirement_from_room(
            _payload(room.room_id), room_registry=service,
            calculation_context=CalculationContext.legacy(),
        )


def test_explicit_empty_registry_fails_closed_for_equipment_requirement():
    empty_registry = ProjectRoomService()
    with pytest.raises(KeyError, match="Unknown canonical room ID"):
        requirement_from_room(
            _payload("UNREGISTERED"), room_registry=empty_registry)


def test_explicit_empty_registry_fails_closed_for_multi_room_aggregation():
    from equipment_selection.requirements import aggregate_system_requirement

    empty_registry = ProjectRoomService()
    legacy_requirement = requirement_from_room(_payload("UNREGISTERED"))
    with pytest.raises(KeyError, match="Unknown canonical room ID"):
        aggregate_system_requirement(
            [legacy_requirement],
            system_id="SYS-1",
            room_registry=empty_registry,
        )
