"""Phase 3: confirmed selection persistence, downstream contract, revalidation."""
from __future__ import annotations

import dataclasses
import sqlite3
from pathlib import Path

import pytest

from equipment_selection import (
    EquipmentSelectionService,
    SelectionStaleness,
    requirement_from_room,
    selection_from_dict,
)

ROOT = Path(__file__).resolve().parents[1]


def _service():
    return EquipmentSelectionService(sqlite3.connect(ROOT / "hvac_equipment.sqlite"))


def _requirement(total=24_000, sensible=18_000, cfm=800):
    return requirement_from_room(
        {
            "room_id": "R-1",
            "room_name": "Office",
            "system_id": "SYS-1",
            "total_btu": total,
            "sensible_btu": sensible,
            "cfm": cfm,
        },
        required_esp_inwg=0.15,
        required_esp_source_reference="SYS-1 HAP report ESP table",
        required_esp_source_kind="HAP_IMPORT",
    )


def _confirmed(service=None, requirement=None):
    service = service or _service()
    requirement = requirement or _requirement()
    outcome = service.candidates_for(requirement)
    assert outcome.acceptable
    return service, service.confirm(requirement, outcome.best(), confirmed_by="engineer")


def test_confirmed_selection_round_trips_through_dict():
    _, selection = _confirmed()
    payload = selection.to_dict()
    restored = selection_from_dict(payload)

    assert restored == selection
    assert restored.catalog_id == selection.catalog_id
    assert restored.catalog_version == selection.catalog_version
    assert restored.catalog_sha256 == selection.catalog_sha256
    assert restored.requirement_snapshot == selection.requirement_snapshot
    assert restored.available_esp_provenance == selection.available_esp_provenance
    assert restored.required_esp_provenance == selection.required_esp_provenance


def test_downstream_contract_exposes_rated_airflow_not_room_load():
    _, selection = _confirmed()
    contract = selection.downstream_contract()

    assert contract["selected_equipment_id"] == selection.equipment_id
    assert contract["rated_airflow_cfm"] == selection.catalog_airflow_cfm
    assert contract["rated_airflow_cfm"] != selection.required_airflow_cfm
    assert contract["confirmed"] is True
    assert contract["catalog"]["catalog_id"] == selection.catalog_id
    assert contract["policy_version"] == selection.policy_version
    assert "design_operating_point" in contract
    assert contract["available_esp_inwg"] == selection.available_esp_inwg
    assert contract["available_esp_provenance"]["status"] in {
        "VERIFIED_CATALOG_OPERATING_POINT",
        "INTERPOLATED_CATALOG_OPERATING_POINT",
    }
    from equipment_selection.persistence import available_esp_evidence_is_valid
    assert available_esp_evidence_is_valid(
        contract["available_esp_inwg"],
        contract["available_esp_provenance"],
    )


def test_downstream_contract_never_substitutes_catalog_max_for_operating_point():
    import dataclasses

    _, selection = _confirmed()
    legacy = dataclasses.replace(
        selection,
        available_esp_provenance={},
        available_esp_inwg=None,
    )

    contract = legacy.downstream_contract()

    assert contract["catalog_max_esp_inwg"] == selection.catalog_max_esp_inwg
    assert contract["available_esp_inwg"] is None


def test_downstream_contract_marks_uncatalogued_connections():
    _, selection = _confirmed()
    contract = selection.downstream_contract()
    assert contract["supply_connection"]["catalogued"] in (True, False)
    assert contract["return_connection"]["catalogued"] in (True, False)


def test_missing_optional_numbers_stay_none_on_load():
    payload = {
        "selection_id": "s1",
        "room_id": "R-1",
        "system_id": "SYS-1",
        "model": "M-1",
        "catalog_id": "qdmt",
        "quantity": 1,
        "warnings": [],
    }
    selection = selection_from_dict(payload)
    assert selection.catalog_airflow_cfm is None
    assert selection.catalog_total_capacity_btuh is None
    assert selection.required_sensible_capacity_btuh is None


@pytest.mark.parametrize(
    "payload",
    [
        {"selection_id": "", "room_id": "R", "system_id": "S", "model": "M", "catalog_id": "c"},
        {"selection_id": "s", "room_id": "R", "system_id": "S", "model": "", "catalog_id": "c"},
        {"selection_id": "s", "room_id": "R", "system_id": "S", "model": "M", "catalog_id": "c", "quantity": 0},
        {"selection_id": "s", "room_id": "R", "system_id": "S", "model": "M", "catalog_id": "c", "warnings": [1]},
    ],
)
def test_invalid_selection_payloads_are_rejected(payload):
    with pytest.raises(ValueError):
        selection_from_dict(payload)


def test_freshly_confirmed_selection_revalidates_as_current():
    service, selection = _confirmed()
    result = service.revalidate(selection)
    assert result.status is SelectionStaleness.CURRENT
    assert not result.needs_attention


def test_required_esp_source_change_marks_selection_for_revalidation():
    service, selection = _confirmed()
    changed = requirement_from_room(
        {
            "room_id": "R-1",
            "room_name": "Office",
            "system_id": "SYS-1",
            "total_btu": 24_000,
            "sensible_btu": 18_000,
            "cfm": 800,
        },
        required_esp_inwg=0.15,
        required_esp_source_reference="revised SYS-1 HAP report ESP table",
        required_esp_source_kind="HAP_IMPORT",
    )

    result = service.revalidate(selection, changed)

    assert result.status is SelectionStaleness.REQUIREMENT_CHANGED


def test_missing_catalog_is_detected():
    service, selection = _confirmed()
    broken = dataclasses.replace(selection, catalog_id="does-not-exist")
    result = service.revalidate(broken)
    assert result.status is SelectionStaleness.CATALOG_MISSING


def test_missing_catalog_record_is_detected():
    service, selection = _confirmed()
    broken = dataclasses.replace(selection, model="NOT-A-MODEL", equipment_id="999999")
    result = service.revalidate(broken)
    assert result.status is SelectionStaleness.RECORD_MISSING


def test_changed_requirement_is_detected():
    service, selection = _confirmed()
    result = service.revalidate(selection, _requirement(total=25_000, sensible=18_500, cfm=820))
    assert result.status is SelectionStaleness.REQUIREMENT_CHANGED
    assert result.needs_attention


def test_selection_no_longer_compatible_is_detected_without_replacement():
    service, selection = _confirmed()
    result = service.revalidate(selection, _requirement(total=200_000, sensible=150_000, cfm=8_000))
    assert result.status is SelectionStaleness.NO_LONGER_COMPATIBLE
    assert result.current_status is not None
    # The saved selection object itself is untouched: nothing is silently replaced.
    assert selection.model


def test_confirmed_selection_is_immutable():
    _, selection = _confirmed()
    with pytest.raises(dataclasses.FrozenInstanceError):
        selection.model = "other"  # type: ignore[misc]


def test_confirming_a_rejected_candidate_is_refused():
    service = _service()
    requirement = _requirement()
    outcome = service.candidates_for(requirement)
    assert outcome.rejected
    with pytest.raises(ValueError):
        service.confirm(requirement, outcome.rejected[0])
