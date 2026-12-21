"""Phase 3: engineering compatibility evaluation of catalog candidates."""
from __future__ import annotations

from dataclasses import replace

import pytest

from catalog.registry import CatalogEntry
from equipment_selection import (
    CompatibilityStatus,
    EquipmentSelectionResult,
    SelectionPolicy,
    evaluate_candidate,
    requirement_from_room,
)


def _requirement(**overrides):
    esp = overrides.pop("esp", 0.15)
    quantity = overrides.pop("quantity", 1)
    payload = {
        "room_id": "R-1",
        "room_name": "Office",
        "system_id": "SYS-1",
        "total_btu": 24_000,
        "sensible_btu": 18_000,
        "heating_btu": 0,
        "cfm": 800,
    }
    payload.update(overrides)
    return requirement_from_room(
        payload,
        required_esp_inwg=esp,
        required_esp_source_reference="test HAP report / SYSTEM-1",
        required_esp_source_kind="HAP_IMPORT",
        quantity=quantity,
    )


def _result(
    model="M-1",
    *,
    capacity=26_000,
    sensible=19_000,
    airflow=850,
    power="220V/1/50Hz",
    sound=45,
    fan="High",
    heating=0,
    max_esp=0.2,
    catalog_id="qdmt",
    catalog_version="1",
    catalog_name="QDMT",
    manufacturer="Carrier",
    reasons="",
    eer=11.0,
    airflow_provenance="verified",
    airflow_esp=0.15,
    cooling_esp=0.15,
    suitable=True,
    performance_data_status=None,
):
    meta = {
        "airflow_cfm": airflow,
        "airflow_esp_inwg": airflow_esp,
        "cooling_esp_inwg": cooling_esp,
        "airflow_provenance": airflow_provenance,
        "max_esp_inwg": max_esp,
        "catalog_id": catalog_id,
        "catalog_version": catalog_version,
        "catalog_name": catalog_name,
        "catalog_sha256": "a" * 64,
    }
    if performance_data_status is not None:
        meta["performance_data_status"] = performance_data_status
    row = (
        suitable, 0.0, model, 30, capacity, sensible, airflow or 0, power, "indoor",
        "outdoor", "dims", "dims", sound, fan, heating, reasons, catalog_id, eer, meta,
    )
    return EquipmentSelectionResult(
        suitable=suitable,
        score=0.0,
        model_id=1,
        manufacturer=manufacturer,
        model_number=model,
        capacity=capacity,
        airflow=airflow or 0,
        esp=0.1,
        catalog_id=catalog_id,
        source=meta,
        legacy_row=row,
    )


def _entry(category="duct_split", manufacturer="Carrier"):
    return CatalogEntry(
        catalog_id="qdmt",
        manufacturer=manufacturer,
        name="QDMT",
        category=category,
        version="1",
        table_prefix="",
        adapter_id="carrier",
        source_sha256="a" * 64,
        record_count=2,
        import_status="imported",
        validation_status="valid",
    )


def test_compatible_when_capacity_and_airflow_both_meet_requirement():
    evaluation = evaluate_candidate(_requirement(), _result(), catalog_entry=_entry())
    assert evaluation.status is CompatibilityStatus.COMPATIBLE
    assert evaluation.is_acceptable
    assert evaluation.total_capacity_difference_btuh == pytest.approx(2_000)
    assert evaluation.airflow_difference_cfm == pytest.approx(50)


def test_insufficient_capacity_is_rejected():
    evaluation = evaluate_candidate(
        _requirement(), _result(capacity=18_000, sensible=14_000), catalog_entry=_entry()
    )
    assert evaluation.status is CompatibilityStatus.INSUFFICIENT_CAPACITY
    assert not evaluation.is_acceptable
    assert any("short" in reason for reason in evaluation.rejection_reasons)


def test_excessive_capacity_is_reported_not_ranked_first():
    evaluation = evaluate_candidate(
        _requirement(), _result(capacity=60_000, sensible=45_000), catalog_entry=_entry()
    )
    assert evaluation.status is CompatibilityStatus.EXCESSIVE_CAPACITY
    assert not evaluation.is_acceptable
    assert any("review threshold" in reason for reason in evaluation.rejection_reasons)


def test_airflow_mismatch_is_independent_of_capacity_adequacy():
    # Capacity is more than adequate; airflow alone is short. Nominal CFM is not
    # treated as proof of capacity, nor capacity as proof of airflow.
    evaluation = evaluate_candidate(
        _requirement(), _result(capacity=40_000, sensible=30_000, airflow=600), catalog_entry=_entry()
    )
    assert evaluation.status is CompatibilityStatus.AIRFLOW_MISMATCH
    assert not evaluation.is_acceptable
    assert any("airflow short" in reason for reason in evaluation.rejection_reasons)


def test_missing_airflow_data_is_reported_not_assumed():
    evaluation = evaluate_candidate(
        _requirement(), _result(airflow=None), catalog_entry=_entry()
    )
    assert evaluation.status is CompatibilityStatus.MISSING_CATALOG_DATA
    assert "airflow_cfm" in evaluation.missing_fields


def test_missing_total_capacity_is_reported_not_assumed():
    evaluation = evaluate_candidate(
        _requirement(), _result(capacity=None), catalog_entry=_entry()
    )
    assert evaluation.status is CompatibilityStatus.MISSING_CATALOG_DATA
    assert "total_capacity_btuh" in evaluation.missing_fields


def test_unsupported_application_is_rejected():
    evaluation = evaluate_candidate(
        _requirement(), _result(), catalog_entry=_entry(category="rooftop")
    )
    assert evaluation.status is CompatibilityStatus.UNSUPPORTED_APPLICATION


def test_invalid_requirement_is_rejected():
    requirement = _requirement(total_btu=0)
    evaluation = evaluate_candidate(requirement, _result(), catalog_entry=_entry())
    assert evaluation.status is CompatibilityStatus.INVALID_REQUIREMENT


def test_mixed_units_are_compared_on_one_basis():
    requirement = requirement_from_room(
        {
            "room_id": "R-1",
            "room_name": "Office",
            "system_id": "SYS-1",
            "total_btu": 7.0,
            "sensible_btu": 5.0,
            "cfm": 1_400,
            "units": {"thermal_load": "kW", "airflow": "m3/h"},
        },
        required_esp_inwg=0.15,
        required_esp_source_reference="SYS-1 HAP report ESP table",
        required_esp_source_kind="HAP_IMPORT",
    )
    evaluation = evaluate_candidate(requirement, _result(capacity=26_000, sensible=19_000, airflow=850), catalog_entry=_entry())
    # 7 kW = 23,885 Btu/h and 1,400 m3/h = 824 CFM, both within the catalog unit.
    assert evaluation.status is CompatibilityStatus.COMPATIBLE
    assert evaluation.required_total_capacity_btuh == pytest.approx(23_885, abs=2)
    assert evaluation.required_airflow_cfm == pytest.approx(824, abs=2)


def test_static_pressure_shortfall_is_rejected():
    requirement = requirement_from_room(
        {
            "room_id": "R-1",
            "room_name": "Office",
            "system_id": "SYS-1",
            "total_btu": 24_000,
            "sensible_btu": 18_000,
            "cfm": 800,
        },
        required_esp_inwg=0.5,
        required_esp_source_reference="SYS-1 HAP report ESP table",
        required_esp_source_kind="HAP_IMPORT",
    )
    evaluation = evaluate_candidate(requirement, _result(max_esp=0.2), catalog_entry=_entry())
    assert evaluation.status is CompatibilityStatus.STATIC_PRESSURE_MISMATCH


def test_selected_airflow_point_below_required_esp_is_rejected_even_if_max_is_higher():
    evaluation = evaluate_candidate(
        _requirement(esp=0.15),
        _result(max_esp=1.0, airflow_esp=0.1),
        catalog_entry=_entry(),
    )
    assert evaluation.status is CompatibilityStatus.STATIC_PRESSURE_MISMATCH
    assert evaluation.available_esp_inwg == pytest.approx(0.1)
    assert any("selected airflow point" in reason for reason in evaluation.rejection_reasons)


def test_missing_selected_airflow_point_is_not_treated_as_pressure_evidence():
    evaluation = evaluate_candidate(
        _requirement(esp=0.15),
        _result(max_esp=1.0, airflow_esp=None),
        catalog_entry=_entry(),
    )
    assert evaluation.status is CompatibilityStatus.MISSING_CATALOG_DATA
    assert "airflow_esp_inwg" in evaluation.missing_fields


def test_selected_cooling_point_below_required_esp_is_rejected():
    evaluation = evaluate_candidate(
        _requirement(esp=0.15),
        _result(airflow_esp=0.15, cooling_esp=0.10),
        catalog_entry=_entry(),
    )

    assert evaluation.status is CompatibilityStatus.STATIC_PRESSURE_MISMATCH
    assert any("selected cooling point" in reason for reason in evaluation.rejection_reasons)


def test_generated_or_engine_rejected_results_cannot_be_acceptable():
    evaluation = evaluate_candidate(
        _requirement(esp=0.15),
        _result(
            performance_data_status="generated_unverified",
            suitable=False,
            reasons="generated estimate",
        ),
        catalog_entry=_entry(),
    )

    assert evaluation.status is CompatibilityStatus.UNVERIFIED_CATALOG_DATA
    assert not evaluation.is_acceptable
    assert any("generated_unverified" in reason for reason in evaluation.rejection_reasons)


def test_candidate_api_rejects_missing_or_unsourced_required_esp():
    missing_esp = requirement_from_room(
        {
            "room_id": "R-1",
            "room_name": "Office",
            "system_id": "SYS-1",
            "total_btu": 24_000,
            "sensible_btu": 18_000,
            "cfm": 800,
        }
    )
    unsourced_esp = requirement_from_room(
        {
            "room_id": "R-1",
            "room_name": "Office",
            "system_id": "SYS-1",
            "total_btu": 24_000,
            "sensible_btu": 18_000,
            "cfm": 800,
        },
        required_esp_inwg=0.15,
    )

    for requirement in (missing_esp, unsourced_esp):
        evaluation = evaluate_candidate(requirement, _result())
        assert evaluation.status is CompatibilityStatus.INVALID_REQUIREMENT
        assert not evaluation.is_acceptable


def test_phase_mismatch_is_rejected():
    requirement = requirement_from_room(
        {
            "room_id": "R-1",
            "room_name": "Office",
            "system_id": "SYS-1",
            "total_btu": 24_000,
            "sensible_btu": 18_000,
            "cfm": 800,
        },
        phase="3-Phase",
        required_esp_inwg=0.15,
        required_esp_source_reference="SYS-1 HAP report ESP table",
        required_esp_source_kind="HAP_IMPORT",
    )
    evaluation = evaluate_candidate(requirement, _result(power="220V/1/50Hz"), catalog_entry=_entry())
    assert evaluation.status is CompatibilityStatus.ELECTRICAL_MISMATCH


def test_acoustic_limit_is_rejected():
    requirement = requirement_from_room(
        {
            "room_id": "R-1",
            "room_name": "Office",
            "system_id": "SYS-1",
            "total_btu": 24_000,
            "sensible_btu": 18_000,
            "cfm": 800,
        },
        max_sound_dba=38,
        required_esp_inwg=0.15,
        required_esp_source_reference="SYS-1 HAP report ESP table",
        required_esp_source_kind="HAP_IMPORT",
    )
    evaluation = evaluate_candidate(requirement, _result(sound=48), catalog_entry=_entry())
    assert evaluation.status is CompatibilityStatus.ACOUSTIC_LIMIT_EXCEEDED


def test_warning_does_not_reject_but_is_recorded():
    evaluation = evaluate_candidate(
        _requirement(),
        _result(reasons="fan fallback Any \u2192 High (requested speed not published)"),
        catalog_entry=_entry(),
    )
    assert evaluation.status is CompatibilityStatus.COMPATIBLE_WITH_WARNINGS
    assert evaluation.is_acceptable
    assert any("fan fallback" in warning for warning in evaluation.warnings)


def test_margins_are_applied_once_per_unit():
    policy = SelectionPolicy(capacity_margin_percent=10.0)
    requirement = _requirement(quantity=2, total_btu=20_000, sensible_btu=16_000, cfm=700)
    evaluation = evaluate_candidate(requirement, _result(capacity=12_000, sensible=9_000, airflow=400), policy=policy, catalog_entry=_entry())
    # 20,000 * 1.10 / 2 = 11,000 per unit; 12,000 covers it.
    assert evaluation.required_total_capacity_btuh == pytest.approx(11_000)
    assert evaluation.status is CompatibilityStatus.COMPATIBLE


def test_missing_catalog_sensible_capacity_is_rejected_when_required():
    evaluation = evaluate_candidate(
        _requirement(), _result(sensible=None), catalog_entry=_entry()
    )
    assert evaluation.status is CompatibilityStatus.MISSING_CATALOG_DATA
    assert "sensible_capacity_btuh" in evaluation.missing_fields
    assert not evaluation.is_acceptable


def test_missing_required_sensible_input_blocks_candidate_acceptance():
    requirement = _requirement(sensible_btu=None)
    evaluation = evaluate_candidate(requirement, _result(), catalog_entry=_entry())
    assert evaluation.status is CompatibilityStatus.INVALID_REQUIREMENT
    assert not evaluation.is_acceptable
    assert requirement.provenance["input_states"]["sensible"] == "missing"


def test_compatibility_rejects_manually_constructed_requirement_missing_mandatory_sensible():
    requirement = replace(_requirement(), required_sensible_capacity_btuh=None)
    # Simulate a stale/deserialized object whose status was not recomputed.
    evaluation = evaluate_candidate(requirement, _result(), catalog_entry=_entry())
    assert evaluation.status is CompatibilityStatus.INVALID_REQUIREMENT
    assert not evaluation.is_acceptable
    assert any("sensible cooling capacity" in reason for reason in evaluation.rejection_reasons)


@pytest.mark.parametrize("quantity", [True, 1.5, "2", 0, -1])
def test_compatibility_rejects_manually_constructed_invalid_quantity(quantity):
    requirement = replace(_requirement(), quantity=quantity)
    evaluation = evaluate_candidate(requirement, _result(), catalog_entry=_entry())
    assert evaluation.status is CompatibilityStatus.INVALID_REQUIREMENT
    assert not evaluation.is_acceptable
    assert any("quantity must be a positive integer" in reason
               for reason in evaluation.rejection_reasons)
