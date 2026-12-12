import pytest

from diffuser_selection.pressure_policy import (
    PressureBasis,
    PressureLimitMode,
    assess_pressure,
)
from diffuser_selection import (
    DiffuserCatalogRegistry,
    DiffuserSelectionRequest,
    DiffuserSelectionService,
    DiffuserSelectionStatus,
)
from diffuser_selection.service import DiffuserCatalog


def _service(record):
    return DiffuserSelectionService(DiffuserCatalogRegistry((DiffuserCatalog(
        catalog_id="test", manufacturer="Test Vendor", version="1",
        records=({
            "model_id": "T-1", "family": "test-supply", "neck_size": "10 in",
            "airflow_cfm": 400, "total_pressure_inwg": 0.30,
            "throw_max_ft": 20, "nc_numeric": 25,
            "verification_status": "verified",
            **record,
        },),
    ),)))


def _request(**kwargs):
    values = {
        "room_id": "R-1", "equipment_id": "AHU-1",
        "room_airflow_cfm": 400, "equipment_airflow_cfm": 500,
        "catalog_id": "test", "family": "test-supply",
    }
    values.update(kwargs)
    return DiffuserSelectionRequest(**values)


def test_unspecified_pressure_does_not_invent_a_limit():
    result = _service({}).select(_request())
    assert result.status is DiffuserSelectionStatus.SELECTED
    assert result.pressure_drop_inwg == pytest.approx(0.30)
    assert result.provenance["pressure_value_basis"] == "total"
    assert result.provenance["pressure_source_field"] == "total_pressure_inwg"
    assert result.provenance["pressure_limit_mode"] == "unspecified"


def test_legacy_pressure_limit_argument_remains_a_hard_total_pressure_limit():
    result = _service({}).select(_request(max_pressure_drop_inwg=0.20))
    assert result.status is DiffuserSelectionStatus.NO_CANDIDATE
    assert any("exceeds hard limit" in reason for reason in result.rejection_reasons)


def test_hard_pressure_limit_accepts_value_equal_to_limit():
    result = _service({}).select(_request(max_pressure_drop_inwg=0.30))
    assert result.status is DiffuserSelectionStatus.SELECTED


def test_pressure_preference_warns_but_does_not_reject():
    result = _service({}).select(_request(
        max_pressure_drop_inwg=0.20,
        pressure_limit_mode=PressureLimitMode.PREFERENCE.value,
    ))
    assert result.status is DiffuserSelectionStatus.SELECTED
    assert any("candidate retained as a preference trade-off" in warning
               for warning in result.warnings)
    assert result.candidate["pressure_assessment"]["mode"] == "preference"


def test_static_pressure_limit_does_not_relabel_total_pressure():
    result = _service({}).select(_request(
        max_pressure_drop_inwg=0.20,
        pressure_basis=PressureBasis.STATIC.value,
    ))
    assert result.status is DiffuserSelectionStatus.NO_CANDIDATE
    assert any("static pressure is missing" in reason
               for reason in result.rejection_reasons)


def test_static_pressure_requires_an_explicit_verified_basis():
    record = {"static_pressure_inwg": 0.12}
    unverified = assess_pressure(
        record, basis="static", mode="hard_limit", limit_inwg=0.20,
    )
    assert unverified.compliant is False
    assert "not verified" in unverified.rejection_reason

    verified = assess_pressure(
        {**record, "static_pressure_basis_verified": True},
        basis="static", mode="hard_limit", limit_inwg=0.20,
    )
    assert verified.compliant is True
    assert verified.value_inwg == pytest.approx(0.12)


def test_static_pressure_limit_can_use_only_explicit_verified_static_data():
    result = _service({
        "static_pressure_inwg": 0.12,
        "static_pressure_basis_verified": True,
    }).select(_request(
        max_pressure_drop_inwg=0.20,
        pressure_basis="static",
    ))
    assert result.status is DiffuserSelectionStatus.SELECTED
    assert result.candidate["pressure_assessment"]["basis"] == "static"
    assert result.candidate["pressure_assessment"]["value_inwg"] == pytest.approx(0.12)


def test_preference_without_comparable_static_pressure_keeps_candidate_with_warning():
    result = _service({}).select(_request(
        max_pressure_drop_inwg=0.20,
        pressure_basis="static",
        pressure_limit_mode="preference",
    ))
    assert result.status is DiffuserSelectionStatus.SELECTED
    assert any("static pressure is missing" in warning for warning in result.warnings)


@pytest.mark.parametrize("mode", ["hard_limit", "preference"])
def test_pressure_mode_requires_an_explicit_limit(mode):
    result = _service({}).select(_request(pressure_limit_mode=mode))
    assert result.status is DiffuserSelectionStatus.INVALID_REQUEST
    assert any("pressure limit is required" in reason
               for reason in result.rejection_reasons)


def test_invalid_pressure_basis_is_rejected():
    result = _service({}).select(_request(pressure_basis="mixed"))
    assert result.status is DiffuserSelectionStatus.INVALID_REQUEST


def test_pressure_assessment_requires_limit_for_enforced_modes():
    with pytest.raises(ValueError, match="pressure limit is required"):
        assess_pressure(
            {"total_pressure_inwg": 0.1},
            basis="total",
            mode="hard_limit",
        )


@pytest.mark.parametrize(
    ("mode", "basis", "limit", "expected"),
    [
        ("unspecified", "total", None, True),
        ("hard_limit", "total", 0.10, True),
        ("hard_limit", "total", 0.09, False),
        ("preference", "total", 0.09, True),
        ("hard_limit", "static", 0.10, False),
        ("preference", "static", 0.10, True),
    ],
)
def test_legacy_and_phase4_share_pressure_compliance_decisions(
        mode, basis, limit, expected):
    from diffuser_calculator import DiffuserModel, rank_options

    model = DiffuserModel(
        model="TEST-CCD", kind="round", size_label='6"',
        neck_dia_inch=6, neck_area_ft2=0.20,
        v=(200.0, 300.0), cfm=(100.0, 150.0),
        pt=(0.10, 0.15), t100=(5.0, 7.0),
        t50=(10.0, 14.0), t50_back=(10.0, 14.0),
        nc=(20.0, 25.0),
    )
    legacy_options = rank_options(
        100.0, catalog=[model], max_dp_inwg=limit,
        pressure_basis=basis, pressure_limit_mode=mode, top=1,
    )
    assert legacy_options
    legacy = legacy_options[0]

    phase4_record = {
        "model_id": "TEST-CCD", "family": "test-supply",
        "neck_size": '6"', "airflow_cfm": 100.0,
        "total_pressure_inwg": 0.10, "nc_numeric": 20.0,
        "throw_max_ft": 10.0, "verification_status": "verified",
    }
    phase4 = _service(phase4_record).select(_request(
        room_airflow_cfm=100.0,
        equipment_airflow_cfm=100.0,
        max_pressure_drop_inwg=limit,
        pressure_basis=basis,
        pressure_limit_mode=mode,
    ))
    # The same pressure policy is used in both engines. Legacy may retain a
    # non-compliant candidate for diagnosis, but its approval flag must match
    # Phase 4's automatic-selection eligibility.
    assert legacy.pressure_ok is expected
    assert (phase4.status is DiffuserSelectionStatus.SELECTED) is expected
    if expected:
        assert legacy.pressure_assessment.compliant is (
            phase4.candidate["pressure_assessment"]["compliant"]
        )



def test_legacy_return_selection_uses_same_unspecified_and_preference_policy():
    from diffuser_calculator import select_return_diffusers

    unrestricted = select_return_diffusers(400.0)
    assert unrestricted.pressure_assessment.mode.value == "unspecified"
    assert unrestricted.pressure_assessment.limit_inwg is None

    preferred = select_return_diffusers(
        400.0, max_dp=0.0, pressure_limit_mode="preference",
    )
    assert preferred.pressure_assessment.mode.value == "preference"
    assert preferred.pressure_assessment.compliant is None
    assert any("preference trade-off" in warning
               for warning in preferred.warnings)


def test_legacy_return_hard_pressure_limit_rejects_over_limit():
    from diffuser_calculator import select_return_diffusers

    with pytest.raises(ValueError, match="No return CCD selection"):
        select_return_diffusers(
            400.0, max_dp=0.0, pressure_limit_mode="hard_limit",
        )



def test_phase4_does_not_treat_numeric_nc_without_verified_basis_as_compliant():
    result = _service({}).select(_request(max_nc=35))
    assert result.status is DiffuserSelectionStatus.NO_CANDIDATE
    assert any("catalog NC basis is not verified" in reason
               for reason in result.rejection_reasons)


def test_phase4_does_not_use_throw_without_verified_terminal_velocity_basis():
    result = _service({}).select(_request(required_throw_ft=5))
    assert result.status is DiffuserSelectionStatus.NO_CANDIDATE
    assert any("catalog throw definition is not verified" in reason
               for reason in result.rejection_reasons)


def test_phase4_blocks_three_way_family_without_directional_airflow_evidence():
    result = _service({
        "family": "3SCD",
        "directional_flow_cfm_each": None,
        "throw_data_complete": False,
    }).select(_request(family="3SCD", required_throw_ft=5))
    assert result.status is DiffuserSelectionStatus.NO_CANDIDATE
    assert any("directional airflow" in reason
               or "directional throw" in reason
               for reason in result.rejection_reasons)



def test_interpolation_cannot_promote_unverified_endpoint_or_mixed_sources():
    from diffuser_selection.service import _operating_point_at_flow

    low = {
        "model_id": "M-1", "airflow_cfm": 100.0,
        "total_pressure_inwg": 0.10, "nc_numeric": 20.0,
        "verification_status": "verified",
        "nc_basis_verified": True, "throw_basis_verified": True,
        "throw_data_complete": True, "source_sha256": "a" * 64,
    }
    high = {
        **low, "airflow_cfm": 200.0, "total_pressure_inwg": 0.20,
        "verification_status": "transcribed_needs_vendor_confirmation",
        "nc_basis_verified": False, "throw_basis_verified": False,
    }
    interpolated, *_ = _operating_point_at_flow((low, high), 150.0)
    assert interpolated["verification_status"] == "unverified_interpolated_bracket"
    assert interpolated["nc_basis_verified"] is False
    assert interpolated["throw_basis_verified"] is False

    mixed = {**high, "source_sha256": "b" * 64}
    interpolated_mixed, *_ = _operating_point_at_flow((low, mixed), 150.0)
    assert interpolated_mixed["verification_status"] == "unverified_mixed_sources"
    assert interpolated_mixed["source_sha256"] is None



def test_catalog_registry_rejects_records_from_a_different_source_hash():
    with pytest.raises(ValueError, match="do not match the registered source SHA-256"):
        DiffuserCatalogRegistry((DiffuserCatalog(
            catalog_id="source-test", manufacturer="Test", version="1",
            records=({"model_id": "M-1", "source_sha256": "b" * 64},),
            source_file="source.pdf", source_sha256="a" * 64,
        ),))



def test_pressure_mode_is_part_of_legacy_selection_cache_signature():
    from diffuser_calculator import selection_input_signature

    common = (
        400.0, 2000.0,
        {"vertices": [[0.0, 0.0], [5.0, 0.0], [5.0, 5.0], [0.0, 5.0]],
         "height_m": 3.0},
        "Circular (CCD)", "office_priv", None,
    )
    unspecified = selection_input_signature(
        *common, max_dp_inwg=None, pressure_limit_mode="unspecified")
    hard = selection_input_signature(
        *common, max_dp_inwg=0.20, pressure_limit_mode="hard_limit")
    preference = selection_input_signature(
        *common, max_dp_inwg=0.20, pressure_limit_mode="preference")
    assert unspecified["pressure_limit_mode"] == "unspecified"
    assert hard["pressure_limit_mode"] == "hard_limit"
    assert preference["pressure_limit_mode"] == "preference"
    assert len({str(unspecified), str(hard), str(preference)}) == 3
