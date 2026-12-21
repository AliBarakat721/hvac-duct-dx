import pytest

from diffuser_selection import (
    DiffuserCatalogRegistry,
    DiffuserSelectionRequest,
    DiffuserSelectionService,
    DiffuserSelectionStatus,
)
from diffuser_selection.service import DiffuserCatalog, request_from_equipment


def test_default_catalog_is_not_eligible_without_verified_operating_points():
    result = DiffuserSelectionService().select(DiffuserSelectionRequest(
        room_id="G01", equipment_id="AHU-1", room_airflow_cfm=400,
        equipment_airflow_cfm=995, family="CCD-supply", max_pressure_drop_inwg=0.5,
    ))

    assert result.status is DiffuserSelectionStatus.PRELIMINARY
    assert result.selected is False
    assert result.candidate["engineering_approval"] == "NOT_APPROVED"
    assert any("not approved for automatic selection" in warning
               for warning in result.warnings)


def test_room_allocation_cannot_exceed_selected_equipment_airflow():
    result = DiffuserSelectionService().select(DiffuserSelectionRequest(
        room_id="G01", equipment_id="AHU-1", room_airflow_cfm=1001,
        equipment_airflow_cfm=995,
    ))

    assert result.status is DiffuserSelectionStatus.AIRFLOW_MISMATCH
    assert "exceeds equipment airflow" in result.rejection_reasons[0]


def test_dynamic_catalog_can_be_added_and_disabled_without_engine_change():
    registry = DiffuserCatalogRegistry()
    registry.register(DiffuserCatalog(
        catalog_id="aurora_diffusers", manufacturer="Aurora", version="2026",
        records=(
            {
                "model_id": "AUR-24", "family": "AUR-supply", "neck_size": "12 in",
                "airflow_cfm": 400, "total_pressure_inwg": 0.10,
                "throw_max_ft": 16, "nc_numeric": 24, "verification_status": "verified",
                "nc_basis_verified": True, "throw_basis_verified": True,
            },
            {
                "model_id": "AUR-24", "family": "AUR-supply", "neck_size": "12 in",
                "airflow_cfm": 500, "total_pressure_inwg": 0.12,
                "throw_max_ft": 18, "nc_numeric": 25, "verification_status": "verified",
                "nc_basis_verified": True, "throw_basis_verified": True,
            },
        ),
    ))
    service = DiffuserSelectionService(registry)
    request = DiffuserSelectionRequest(
        room_id="G01", equipment_id="AHU-1", room_airflow_cfm=450,
        equipment_airflow_cfm=995, catalog_id="aurora_diffusers", family="AUR-supply",
        max_nc=30, required_throw_ft=15,
    )

    selected = service.select(request)
    assert selected.status is DiffuserSelectionStatus.SELECTED
    assert selected.model_id == "AUR-24"
    assert selected.airflow_per_diffuser_cfm == pytest.approx(450)
    assert selected.catalog_airflow_cfm == pytest.approx(500)
    assert selected.pressure_drop_inwg == pytest.approx(0.11)
    assert selected.throw_max_ft == pytest.approx(17)
    assert selected.nc_numeric == pytest.approx(25.0)
    assert selected.candidate["nc_interpolation_policy"] == "maximum_verified_bracket_endpoint"
    assert selected.candidate["nc_bracket_values"] == [24.0, 25.0]
    assert any("worse verified endpoint" in warning for warning in selected.warnings)
    assert selected.candidate["curve_bracket_cfm"] == [400.0, 500.0]
    assert any("interpolated" in warning for warning in selected.warnings)
    registry.set_enabled("aurora_diffusers", False)
    disabled = service.select(request)
    assert disabled.status is DiffuserSelectionStatus.NO_CANDIDATE


def test_missing_catalog_nc_does_not_pass_an_explicit_nc_limit():
    registry = DiffuserCatalogRegistry((DiffuserCatalog(
        catalog_id="incomplete", manufacturer="Vendor", version="1",
        records=({"model_id": "X", "family": "supply", "airflow_cfm": 500,
                  "total_pressure_inwg": 0.1, "throw_max_ft": 20},),
    ),))
    result = DiffuserSelectionService(registry).select(DiffuserSelectionRequest(
        room_id="G01", equipment_id="AHU-1", room_airflow_cfm=500,
        equipment_airflow_cfm=500, catalog_id="incomplete", max_nc=35,
    ))

    assert result.status is DiffuserSelectionStatus.NO_CANDIDATE
    assert any("NC" in reason for reason in result.rejection_reasons)


def test_requested_airflow_outside_catalog_curve_is_rejected_without_extrapolation():
    registry = DiffuserCatalogRegistry((DiffuserCatalog(
        catalog_id="bounded", manufacturer="Vendor", version="1",
        records=(
            {"model_id": "X", "family": "supply", "neck_size": "10 in",
             "airflow_cfm": 300, "total_pressure_inwg": 0.10,
             "throw_max_ft": 12, "nc_numeric": 25},
            {"model_id": "X", "family": "supply", "neck_size": "10 in",
             "airflow_cfm": 500, "total_pressure_inwg": 0.20,
             "throw_max_ft": 20, "nc_numeric": 30},
        ),
    ),))
    result = DiffuserSelectionService(registry).select(DiffuserSelectionRequest(
        room_id="G01", equipment_id="AHU-1", room_airflow_cfm=250,
        equipment_airflow_cfm=500, catalog_id="bounded", family="supply",
    ))

    assert result.status is DiffuserSelectionStatus.NO_CANDIDATE
    assert any("extrapolation is not allowed" in reason
               for reason in result.rejection_reasons)


def test_confirmed_equipment_contract_is_the_source_of_equipment_airflow():
    request = request_from_equipment(
        room_id="G02",
        equipment={"selected_equipment_id": "EQ-2", "rated_airflow_cfm": 995},
        room_airflow_cfm=396,
    )

    assert request.equipment_id == "EQ-2"
    assert request.room_airflow_cfm == pytest.approx(396)
    assert request.equipment_airflow_cfm == pytest.approx(995)


def test_interpolation_requires_both_endpoint_points_to_be_verified():
    registry = DiffuserCatalogRegistry((DiffuserCatalog(
        catalog_id="mixed_quality", manufacturer="Vendor", version="1",
        records=(
            {"model_id": "X", "family": "supply", "neck_size": "10 in",
             "airflow_cfm": 300, "total_pressure_inwg": 0.1,
             "verification_status": "verified"},
            {"model_id": "X", "family": "supply", "neck_size": "10 in",
             "airflow_cfm": 500, "total_pressure_inwg": 0.2,
             "verification_status": "transcribed_needs_vendor_confirmation"},
        ),
    ),))
    result = DiffuserSelectionService(registry).select(DiffuserSelectionRequest(
        room_id="G01", equipment_id="AHU-1", room_airflow_cfm=400,
        equipment_airflow_cfm=500, catalog_id="mixed_quality", family="supply",
    ))

    assert result.status is DiffuserSelectionStatus.PRELIMINARY
    assert result.selected is False
    assert any("not approved" in warning for warning in result.warnings)


@pytest.mark.parametrize("overrides, required, expected, expected_status", [
    ({"catalog_ak_raw_ft2": 0.13, "calculator_ak_ft2": 1.13}, {}, "AK conflicts",
     DiffuserSelectionStatus.NO_CANDIDATE),
    ({"nc_numeric": None}, {"max_nc": 35}, "numeric NC",
     DiffuserSelectionStatus.NO_CANDIDATE),
    ({"nc_numeric": 25, "nc_basis_verified": False}, {"max_nc": 35}, "NC basis",
     DiffuserSelectionStatus.PRELIMINARY),
    ({"throw_max_ft": None}, {"required_throw_ft": 10}, "throw is missing",
     DiffuserSelectionStatus.NO_CANDIDATE),
    ({"throw_max_ft": 12, "throw_basis_verified": False},
     {"required_throw_ft": 10}, "throw definition",
     DiffuserSelectionStatus.PRELIMINARY),
    ({"family": "3SCD", "directional_flow_cfm_each": None}, {}, "directional airflow",
     DiffuserSelectionStatus.NO_CANDIDATE),
])
def test_quality_gate_separates_preliminary_evidence_gaps_from_hard_data_conflicts(
    overrides, required, expected, expected_status
):
    record = {
        "model_id": "X", "family": "supply", "neck_size": "10 in",
        "airflow_cfm": 400, "total_pressure_inwg": 0.1,
        "throw_max_ft": 12, "nc_numeric": 25, "verification_status": "verified",
        "nc_basis_verified": True, "throw_basis_verified": True,
    }
    record.update(overrides)
    registry = DiffuserCatalogRegistry((DiffuserCatalog(
        catalog_id="quality", manufacturer="Vendor", version="1", records=(record,),
    ),))
    result = DiffuserSelectionService(registry).select(DiffuserSelectionRequest(
        room_id="G01", equipment_id="AHU-1", room_airflow_cfm=400,
        equipment_airflow_cfm=500, catalog_id="quality", **required,
    ))

    assert result.status is expected_status
    if expected_status is DiffuserSelectionStatus.PRELIMINARY:
        assert result.selected is False
        assert any(expected in warning for warning in result.warnings)
        assert result.candidate["engineering_approval"] == "NOT_APPROVED"
    else:
        assert any(expected in reason for reason in result.rejection_reasons)


def test_nc_less_than_20_upper_bound_is_preliminary_not_exact_limit_failure():
    registry = DiffuserCatalogRegistry((DiffuserCatalog(
        catalog_id="nc-upper-bound", manufacturer="Al-Andalosia", version="catalog",
        records=({
            "model_id": "4SCD-12", "family": "4SCD", "neck_size": "12 in",
            "airflow_cfm": 400, "total_pressure_inwg": 0.10,
            "throw_max_ft": 18, "nc_numeric": 20,
            "nc_numeric_is_upper_bound": True,
            "nc_basis_verified": False,
            "throw_basis_verified": False,
            "verification_status": "transcribed_needs_vendor_confirmation",
            "directional_flow_cfm_each": 100,
            "directional_flow_balance_ok": True,
        },),
    ),))
    result = DiffuserSelectionService(registry).select(DiffuserSelectionRequest(
        room_id="G01", equipment_id="AHU-1", room_airflow_cfm=400,
        equipment_airflow_cfm=500, catalog_id="nc-upper-bound",
        family="4SCD", max_nc=18,
    ))

    assert result.status is DiffuserSelectionStatus.PRELIMINARY
    assert result.selected is False
    assert result.nc_numeric == pytest.approx(20)
    assert any("upper bound" in warning for warning in result.warnings)
    assert result.candidate["engineering_approval"] == "NOT_APPROVED"


def test_interpolated_nc_uses_worse_verified_bracket_endpoint_for_limit():
    registry = DiffuserCatalogRegistry((DiffuserCatalog(
        catalog_id="acoustic-bracket", manufacturer="Vendor", version="1",
        records=(
            {"model_id": "X", "family": "supply", "neck_size": "10 in",
             "airflow_cfm": 400, "total_pressure_inwg": 0.10,
             "throw_max_ft": 12, "nc_numeric": 24,
             "verification_status": "verified", "nc_basis_verified": True},
            {"model_id": "X", "family": "supply", "neck_size": "10 in",
             "airflow_cfm": 500, "total_pressure_inwg": 0.20,
             "throw_max_ft": 20, "nc_numeric": 25,
             "verification_status": "verified", "nc_basis_verified": True},
        ),
    ),))
    service = DiffuserSelectionService(registry)
    request = DiffuserSelectionRequest(
        room_id="ROOM-1", equipment_id="AHU-1", room_airflow_cfm=450,
        equipment_airflow_cfm=600, catalog_id="acoustic-bracket",
        family="supply", max_nc=24.9,
    )

    rejected = service.select(request)
    assert rejected.status is DiffuserSelectionStatus.NO_CANDIDATE
    assert any("NC limit" in reason for reason in rejected.rejection_reasons)

    accepted = service.select(DiffuserSelectionRequest(
        **{**request.__dict__, "max_nc": 25.0},
    ))
    assert accepted.status is DiffuserSelectionStatus.SELECTED
    assert accepted.nc_numeric == pytest.approx(25.0)


def test_explicit_empty_project_room_registry_fails_closed():
    from integration.project_room_service import ProjectRoomService

    registry = ProjectRoomService()
    request = DiffuserSelectionRequest(
        room_id="UNREGISTERED",
        equipment_id="AHU-1",
        room_airflow_cfm=400.0,
        equipment_airflow_cfm=995.0,
        family="CCD-supply",
    )

    with pytest.raises(KeyError, match="Unknown canonical room ID"):
        DiffuserSelectionService().select(request, room_registry=registry)


@pytest.mark.parametrize("overrides, expected", [
    ({"tolerance_cfm": float("nan")}, "airflow tolerance"),
    ({"max_nc": float("inf")}, "maximum NC"),
    ({"max_pressure_drop_inwg": -0.1}, "maximum pressure drop"),
    ({"required_throw_ft": float("nan")}, "required throw"),
    ({"quantity": True}, "quantity bounds"),
    ({"quantity": 1.5}, "quantity bounds"),
    ({"max_quantity": 0}, "quantity bounds"),
    ({"diffuser_type": "supply/return"}, "diffuser_type"),
    ({"metadata": None}, "metadata"),
])
def test_invalid_request_fields_are_rejected_without_raising(overrides, expected):
    request = DiffuserSelectionRequest(
        room_id="G01", equipment_id="AHU-1", room_airflow_cfm=400,
        equipment_airflow_cfm=995, **overrides,
    )
    result = DiffuserSelectionService().select(request)

    assert result.status is DiffuserSelectionStatus.INVALID_REQUEST
    assert any(expected in reason for reason in result.rejection_reasons)
