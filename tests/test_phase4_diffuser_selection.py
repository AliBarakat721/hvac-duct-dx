import pytest

from diffuser_selection import (
    DiffuserCatalogRegistry,
    DiffuserSelectionRequest,
    DiffuserSelectionService,
    DiffuserSelectionStatus,
)
from diffuser_selection.service import DiffuserCatalog, request_from_equipment


def test_default_catalog_selects_from_allocated_room_airflow():
    result = DiffuserSelectionService().select(DiffuserSelectionRequest(
        room_id="G01", equipment_id="AHU-1", room_airflow_cfm=400,
        equipment_airflow_cfm=995, family="CCD-supply", max_pressure_drop_inwg=0.5,
    ))

    assert result.status is DiffuserSelectionStatus.SELECTED
    assert result.airflow_per_diffuser_cfm == pytest.approx(400)
    assert result.equipment_airflow_cfm == pytest.approx(995)
    assert result.catalog_id == "al_andalosia_diffusers"
    assert result.provenance["printed_page"] == 6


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
            },
            {
                "model_id": "AUR-24", "family": "AUR-supply", "neck_size": "12 in",
                "airflow_cfm": 500, "total_pressure_inwg": 0.12,
                "throw_max_ft": 18, "nc_numeric": 25, "verification_status": "verified",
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
    assert selected.nc_numeric == pytest.approx(24.5)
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
    assert any("NC limit" in reason for reason in result.rejection_reasons)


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
