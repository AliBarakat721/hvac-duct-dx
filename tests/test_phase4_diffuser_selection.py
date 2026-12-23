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

    assert result.status is DiffuserSelectionStatus.NO_CANDIDATE
    assert any("not approved for automatic selection" in reason
               for reason in result.rejection_reasons)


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
                "automatic_selection_approved": True,
                "family_engine_approved": True,
                "nc_basis_verified": True, "throw_basis_verified": True,
            },
            {
                "model_id": "AUR-24", "family": "AUR-supply", "neck_size": "12 in",
                "airflow_cfm": 500, "total_pressure_inwg": 0.12,
                "throw_max_ft": 18, "nc_numeric": 25, "verification_status": "verified",
                "automatic_selection_approved": True,
                "family_engine_approved": True,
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

    assert result.status is DiffuserSelectionStatus.NO_CANDIDATE
    assert any("not approved" in reason for reason in result.rejection_reasons)


@pytest.mark.parametrize("overrides, required, expected", [
    ({"catalog_ak_raw_ft2": 0.13, "calculator_ak_ft2": 1.13}, {}, "AK conflicts"),
    ({"nc_numeric": None}, {"max_nc": 35}, "numeric NC"),
    ({"nc_numeric": 25, "nc_basis_verified": False}, {"max_nc": 35}, "NC basis"),
    ({"throw_max_ft": None}, {"required_throw_ft": 10}, "throw is missing"),
    ({"throw_max_ft": 12, "throw_basis_verified": False},
     {"required_throw_ft": 10}, "throw definition"),
    ({"family": "3SCD", "directional_flow_cfm_each": None}, {}, "directional airflow"),
])
def test_quality_gate_rejects_unresolved_operating_point_data(overrides, required, expected):
    record = {
        "model_id": "X", "family": "supply", "neck_size": "10 in",
        "airflow_cfm": 400, "total_pressure_inwg": 0.1,
        "throw_max_ft": 12, "nc_numeric": 25, "verification_status": "verified",
                "automatic_selection_approved": True,
                "family_engine_approved": True,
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

    assert result.status is DiffuserSelectionStatus.NO_CANDIDATE
    assert any(expected in reason for reason in result.rejection_reasons)

@pytest.mark.parametrize("approval_fields, expected", [
    ({"automatic_selection_approved": False, "family_engine_approved": True},
     "automatic_selection_approved"),
    ({"automatic_selection_approved": True, "family_engine_approved": False},
     "family_engine_approved"),
    ({"automatic_selection_approved": None, "family_engine_approved": True},
     "automatic_selection_approved"),
    ({"automatic_selection_approved": True},
     "family_engine_approved"),
    ({}, "automatic_selection_approved"),
])
def test_automatic_selection_requires_explicit_catalog_and_family_approval(
    approval_fields, expected,
):
    record = {
        "model_id": "APPROVAL-GATE", "family": "supply", "neck_size": "10 in",
        "airflow_cfm": 400, "total_pressure_inwg": 0.1,
        "throw_max_ft": 12, "nc_numeric": 25,
        "verification_status": "verified",
        "nc_basis_verified": True, "throw_basis_verified": True,
    }
    # Approval flags are deliberately absent unless each parameterized case
    # explicitly supplies them; absence must fail closed just like False.
    record.update(approval_fields)
    registry = DiffuserCatalogRegistry((DiffuserCatalog(
        catalog_id="approval", manufacturer="Vendor", version="1", records=(record,),
    ),))
    result = DiffuserSelectionService(registry).select(DiffuserSelectionRequest(
        room_id="G01", equipment_id="AHU-1", room_airflow_cfm=400,
        equipment_airflow_cfm=500, catalog_id="approval",
    ))

    assert result.status is DiffuserSelectionStatus.NO_CANDIDATE
    assert any(expected in reason for reason in result.rejection_reasons)


def test_interpolated_nc_uses_worse_verified_bracket_endpoint_for_limit():
    registry = DiffuserCatalogRegistry((DiffuserCatalog(
        catalog_id="acoustic-bracket", manufacturer="Vendor", version="1",
        records=(
            {"model_id": "X", "family": "supply", "neck_size": "10 in",
             "airflow_cfm": 400, "total_pressure_inwg": 0.10,
             "throw_max_ft": 12, "nc_numeric": 24,
             "verification_status": "verified",
                "automatic_selection_approved": True,
                "family_engine_approved": True, "nc_basis_verified": True},
            {"model_id": "X", "family": "supply", "neck_size": "10 in",
             "airflow_cfm": 500, "total_pressure_inwg": 0.20,
             "throw_max_ft": 20, "nc_numeric": 25,
             "verification_status": "verified",
                "automatic_selection_approved": True,
                "family_engine_approved": True, "nc_basis_verified": True},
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


def test_default_registry_exposes_2026_source_for_review_but_not_selection():
    from diffuser_selection.service import default_diffuser_registry

    registry = default_diffuser_registry()
    catalog = registry.get("al_andalosia_air_outlets_2026")

    assert len(catalog.records) == 630
    assert catalog.enabled is False
    assert catalog.source_file.endswith("operating_points.json")
    assert all(
        point["verification_status"] != "verified"
        for point in catalog.records
    )
    assert all(point["throw_max_ft"] is None for point in catalog.records)
    assert any(point["throw_label"] for point in catalog.records)
    assert any(point["source_pdf_page"] for point in catalog.records)
    assert sum(point["source_data_user_reviewed"] for point in catalog.records) == 540
    assert all(
        not point["source_data_user_reviewed"]
        for point in catalog.records if point["family"] in {"round_ccd_supply"}
    )

    # Explicitly requesting the disabled catalog still cannot bypass its
    # disabled state or the per-point verification gate.
    result = DiffuserSelectionService(registry).select(DiffuserSelectionRequest(
        room_id="G01", equipment_id="AHU-1", room_airflow_cfm=50,
        equipment_airflow_cfm=995,
        catalog_id="al_andalosia_air_outlets_2026",
        family="square_scd1_scd2_supply",
    ))
    assert result.status is DiffuserSelectionStatus.NO_CANDIDATE


def test_2026_catalog_conversion_keeps_nc_and_throw_source_labels_raw():
    from diffuser_selection.service import _al_andalosia_2026_selection_records

    records = _al_andalosia_2026_selection_records()
    assert len(records) == 630
    nc_label = next(point for point in records if point["nc_label"] == "<15")
    assert nc_label["nc_numeric"] is None
    assert nc_label["throw_max_ft"] is None
    assert nc_label["throw_label"]
    assert nc_label["source_pdf"]
    assert nc_label["source_table_id"]
    assert nc_label["source_row_id"]





def test_round_ccd_records_are_linked_to_selection_service_and_blocked():
    from diffuser_selection.service import _al_andalosia_2026_selection_records, default_diffuser_registry
    records = _al_andalosia_2026_selection_records()
    round_points = [p for p in records if p["family"] == "round_ccd_supply"]
    assert len(round_points) == 90
    sample = next(p for p in round_points if p["neck_size"] == "12 in" and p["neck_velocity_fpm"] == 300)
    assert sample["airflow_cfm"] == 225
    assert sample["airflow_basis"] == "printed_per_diffuser_total; neck_velocity_reference=An"
    assert sample["source_pdf_sha256"] == "fba78a08567c50472b0061d389567e2bc50b069d681f46f65663f31bb2e5aaf4"
    assert sample["an_ft2"] == 0.785
    assert sample["ak_ft2"] == 0.38
    assert sample["velocity_pressure_inwg"] == 0.007
    # The source labels 0.026 in.w.g. as total pressure drop. Keep it in
    # the catalog's pressure_loss basis; do not relabel it as total pressure.
    assert sample["pressure_loss_inwg"] == 0.026
    assert sample["total_pressure_inwg"] is None
    assert sample["throw_max_ft"] is None
    assert sample["nc_numeric"] is None
    assert sample["automatic_selection_approved"] is False
    registry = default_diffuser_registry()
    catalog = registry.get("al_andalosia_air_outlets_2026")
    assert len(catalog.records) == 630
    assert catalog.enabled is False
    result = DiffuserSelectionService(registry).select(DiffuserSelectionRequest(
        room_id="G01", equipment_id="AHU-1", room_airflow_cfm=225,
        equipment_airflow_cfm=995, catalog_id="al_andalosia_air_outlets_2026",
        family="round_ccd_supply",
    ))
    assert result.status is DiffuserSelectionStatus.NO_CANDIDATE


@pytest.mark.parametrize("endpoint, approval_fields, expected", [
    ("high", {"automatic_selection_approved": False, "family_engine_approved": True},
     "automatic_selection_approved"),
    ("high", {"automatic_selection_approved": True, "family_engine_approved": False},
     "family_engine_approved"),
    ("high", {"automatic_selection_approved": True},
     "family_engine_approved"),
    ("low", {"automatic_selection_approved": False, "family_engine_approved": True},
     "automatic_selection_approved"),
    ("low", {"automatic_selection_approved": True, "family_engine_approved": False},
     "family_engine_approved"),
])
def test_interpolation_requires_explicit_approval_of_both_curve_endpoints(
    endpoint, approval_fields, expected,
):
    low = {
        "model_id": "BRACKET-APPROVAL", "family": "supply", "neck_size": "10 in",
        "airflow_cfm": 300, "total_pressure_inwg": 0.10,
        "throw_max_ft": 12, "nc_numeric": 24,
        "verification_status": "verified",
        "automatic_selection_approved": True, "family_engine_approved": True,
        "nc_basis_verified": True, "throw_basis_verified": True,
    }
    high = {
        **low, "airflow_cfm": 500, "total_pressure_inwg": 0.20,
        "throw_max_ft": 20, "nc_numeric": 25,
    }
    target = low if endpoint == "low" else high
    # high starts as a copy of low. Remove omitted approval fields so this
    # case tests absence instead of inheriting the lower endpoint's approval.
    for field in ("automatic_selection_approved", "family_engine_approved"):
        if field not in approval_fields:
            target.pop(field, None)
    target.update(approval_fields)
    registry = DiffuserCatalogRegistry((DiffuserCatalog(
        catalog_id="bracket-approval", manufacturer="Vendor", version="1",
        records=(low, high),
    ),))

    result = DiffuserSelectionService(registry).select(DiffuserSelectionRequest(
        room_id="G01", equipment_id="AHU-1", room_airflow_cfm=400,
        equipment_airflow_cfm=500, catalog_id="bracket-approval", family="supply",
    ))

    assert result.status is DiffuserSelectionStatus.NO_CANDIDATE
    assert any(expected in reason for reason in result.rejection_reasons)


def test_operating_curves_do_not_interpolate_across_variants():
    """Different diffuser variants are separate performance curves."""
    registry = DiffuserCatalogRegistry((DiffuserCatalog(
        catalog_id="variant-curves", manufacturer="Vendor", version="1",
        records=(
            {
                "model_id": "SCD-COMMON", "family": "supply",
                "variant": "one_way", "neck_size": "10 in",
                "airflow_cfm": 300, "total_pressure_inwg": 0.10,
                "verification_status": "verified",
                "automatic_selection_approved": True,
                "family_engine_approved": True,
            },
            {
                "model_id": "SCD-COMMON", "family": "supply",
                "variant": "two_way", "neck_size": "10 in",
                "airflow_cfm": 500, "total_pressure_inwg": 0.20,
                "verification_status": "verified",
                "automatic_selection_approved": True,
                "family_engine_approved": True,
            },
        ),
    ),))
    result = DiffuserSelectionService(registry).select(DiffuserSelectionRequest(
        room_id="G01", equipment_id="AHU-1", room_airflow_cfm=400,
        equipment_airflow_cfm=500, catalog_id="variant-curves", family="supply",
    ))

    assert result.status is DiffuserSelectionStatus.NO_CANDIDATE
    assert any("extrapolation is not allowed" in reason
               for reason in result.rejection_reasons)


def test_duplicate_airflow_points_in_one_curve_are_rejected_as_ambiguous():
    point = {
        "model_id": "DUPLICATE-CURVE", "family": "supply",
        "neck_size": "10 in", "airflow_cfm": 400,
        "total_pressure_inwg": 0.10,
        "verification_status": "verified",
        "automatic_selection_approved": True,
        "family_engine_approved": True,
    }
    registry = DiffuserCatalogRegistry((DiffuserCatalog(
        catalog_id="duplicate-points", manufacturer="Vendor", version="1",
        records=(dict(point), dict(point, total_pressure_inwg=0.12)),
    ),))
    result = DiffuserSelectionService(registry).select(DiffuserSelectionRequest(
        room_id="G01", equipment_id="AHU-1", room_airflow_cfm=400,
        equipment_airflow_cfm=500, catalog_id="duplicate-points", family="supply",
    ))

    assert result.status is DiffuserSelectionStatus.NO_CANDIDATE
    assert any("duplicate airflow operating points" in reason
               for reason in result.rejection_reasons)



def test_2026_catalog_selection_requires_live_source_and_independent_family_approval():
    import sqlite3

    from catalog.approval import CatalogApprovalLedger
    from diffuser_selection.service import DiffuserCatalog, DiffuserCatalogRegistry

    connection = sqlite3.connect(":memory:")
    dataset = {"catalog_id": "al_andalosia_air_outlets_2026",
               "operating_points": [{"flow": 400, "pressure": 0.12}]}
    source_bytes = b"exact manufacturer source archive test fixture"
    record = {
        "model_id": "AND-TEST", "family": "square_scd1_scd2_supply",
        "neck_size": "12 x 12", "airflow_cfm": 400,
        "pressure_basis": "total_pressure", "total_pressure_inwg": 0.12,
        "verification_status": "transcribed_pending_review",
        "throw_label": "3-4-8",
        "throw_profile_status": "owner_reviewed",
        "throw_profile_points_ft": {"150.0": 3.0, "100.0": 4.0, "50.0": 8.0},
        "throw_t150_ft": 3.0, "throw_t100_ft": 4.0, "throw_t50_ft": 8.0,
        "throw_direction_factor_ranges": {
            "1-way": {"min": 1.40, "max": 1.50},
            "2-way-opposed": {"min": 1.20, "max": 1.30},
            "2-way-corner": {"min": 1.20, "max": 1.30},
            "3-way": {"min": 1.10, "max": 1.20},
            "4-way": {"min": 1.00, "max": 1.00},
        },
        "automatic_selection_approved": False, "family_engine_approved": False,
        "nc_numeric": None, "throw_max_ft": None,
    }
    registry = DiffuserCatalogRegistry((DiffuserCatalog(
        catalog_id="al_andalosia_air_outlets_2026",
        manufacturer="Al-Andalosia", version="2026-12-21",
        records=(record,), enabled=False, source_revision="rev-A",
        source_bytes=source_bytes, source_dataset=dataset,
    ),))
    service = DiffuserSelectionService(registry, approval_connection=connection)
    request = DiffuserSelectionRequest(
        room_id="ROOM-1", equipment_id="AHU-1", room_airflow_cfm=400,
        equipment_airflow_cfm=800,
        catalog_id="al_andalosia_air_outlets_2026",
        family="square_scd1_scd2_supply",
    )

    blocked = service.select(request)
    assert blocked.status is DiffuserSelectionStatus.NO_CANDIDATE
    assert any("source-bound supplier verification" in reason
               for reason in blocked.rejection_reasons)

    ledger = CatalogApprovalLedger(connection)
    source = {
        "catalog_id": "al_andalosia_air_outlets_2026",
        "source_revision": "rev-A", "source_bytes": source_bytes,
        "dataset": dataset,
    }
    ledger.register_source_revision(**source, actor="catalog-owner")
    assert ledger.is_source_registered(
        catalog_id=source["catalog_id"],
        source_revision=source["source_revision"],
        dataset=source["dataset"],
        source_bytes=None,
        expected_source_sha256=source["source_sha256"],
    )
    assert not ledger.is_source_registered(
        catalog_id=source["catalog_id"],
        source_revision=source["source_revision"],
        dataset=source["dataset"],
        source_bytes=None,
        expected_source_sha256="0" * 64,
    )

    preliminary = service.select(request)
    assert preliminary.status is DiffuserSelectionStatus.SELECTED
    assert preliminary.candidate["verification_status"] == "owner_reviewed"
    assert preliminary.candidate["source_verification_status"] == "transcribed_pending_review"
    assert preliminary.candidate["approval_status"] == "PRELIMINARY"
    assert preliminary.candidate["automatic_selection_approved"] is False
    assert preliminary.candidate["family_engine_approved"] is False
    assert any("preliminary use only" in warning for warning in preliminary.warnings)

    ledger.record_supplier_verification(
        **source, family="square_scd1_scd2_supply",
        supplier_name="Al-Andalosia", supplier_reference="SUP-2026-01",
        supplier_revision="Controlled Rev A", test_basis="Written manufacturer confirmation",
        definitions_confirmed=("Total pressure definition",),
        evidence_refs=("evidence/supplier-confirmation.pdf",),
        actor="supplier-contact",
    )
    ledger.approve_family(
        **source, family="square_scd1_scd2_supply",
        approver="independent-hvac-reviewer",
        rationale="Reviewed exact family data and source definitions.",
        evidence_refs=("evidence/engineering-approval.pdf",),
    )

    selected = service.select(request)
    assert selected.status is DiffuserSelectionStatus.SELECTED
    assert selected.candidate["verification_status"] == "verified"
    assert selected.candidate["automatic_selection_approved"] is True
    assert selected.candidate["family_engine_approved"] is True
    assert selected.candidate["pressure_drop_inwg"] == pytest.approx(0.12)
    assert selected.candidate["pressure_value_basis"] == "total"
    assert selected.candidate["pressure_value_inwg"] == pytest.approx(0.12)
    assert selected.candidate["throw_profile_status"] == "owner_reviewed"
    assert selected.candidate["throw_profile_points_ft"] == {
        "150.0": 3.0, "100.0": 4.0, "50.0": 8.0,
    }
    assert selected.candidate["throw_basis_verified"] is False
    connection.close()


def test_scd12_throw_label_parser_preserves_owner_reviewed_velocity_order():
    from diffuser_selection.service import _parse_owner_reviewed_scd12_throw

    assert _parse_owner_reviewed_scd12_throw("3-4-8") == {
        "150.0": 3.0, "100.0": 4.0, "50.0": 8.0,
    }
    assert _parse_owner_reviewed_scd12_throw("3-4") is None
    assert _parse_owner_reviewed_scd12_throw("0-4-8") is None


def test_scd3_throw_points_preserve_exact_terminal_velocity_units():
    from diffuser_selection.service import _parse_scd3_throw_points

    points = [
        {"terminal_velocity_value": 0.25, "terminal_velocity_unit": "m/s",
         "distance_value": 1.62, "distance_unit": "m"},
        {"terminal_velocity_value": 0.10, "terminal_velocity_unit": "m/s",
         "distance_value": 4.50, "distance_unit": "m"},
    ]
    assert _parse_scd3_throw_points(points) == {"0.25": 1.62, "0.10": 4.5}
    assert _parse_scd3_throw_points([
        {"terminal_velocity_value": 0.25, "terminal_velocity_unit": "m/s",
         "distance_value": 1.62, "distance_unit": "m"},
    ]) is None


def test_diffuser_catalog_rejects_manifest_digest_that_does_not_match_source_bytes():
    with pytest.raises(ValueError, match="does not match the exact source_bytes"):
        DiffuserCatalog(
            catalog_id="al_andalosia_air_outlets_2026",
            manufacturer="Al-Andalosia",
            version="mismatch",
            records=(),
            source_sha256="0" * 64,
            source_bytes=b"actual source archive bytes",
        )

