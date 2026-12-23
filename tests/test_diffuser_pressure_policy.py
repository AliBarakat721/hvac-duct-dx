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
            "automatic_selection_approved": True,
            "family_engine_approved": True,
            **record,
        },),
    ),)))


def _request(**kwargs):
    return DiffuserSelectionRequest(
        room_id="R-1", equipment_id="AHU-1", room_airflow_cfm=400,
        equipment_airflow_cfm=500, catalog_id="test", family="test-supply",
        **kwargs,
    )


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


def test_pressure_loss_requires_explicit_verified_basis():
    unverified = assess_pressure(
        {"pressure_loss_inwg": 0.12},
        basis="pressure_loss", mode="hard_limit", limit_inwg=0.20,
    )
    assert unverified.compliant is False
    assert "pressure_loss pressure is missing" in unverified.rejection_reason

    verified = assess_pressure(
        {"pressure_loss_inwg": 0.12, "pressure_loss_basis_verified": True},
        basis="pressure_loss", mode="hard_limit", limit_inwg=0.20,
    )
    assert verified.compliant is True
    assert verified.value_inwg == pytest.approx(0.12)


def test_typed_pressure_loss_is_not_mislabeled_as_total_pressure_drop():
    result = _service({
        "pressure_loss_inwg": 0.12,
        "pressure_loss_basis_verified": True,
    }).select(_request(
        max_pressure_drop_inwg=0.20,
        pressure_basis="pressure_loss",
    ))
    assert result.status is DiffuserSelectionStatus.SELECTED
    assert result.pressure_drop_inwg is None
    assert result.candidate["pressure_value_inwg"] == pytest.approx(0.12)
    assert result.candidate["pressure_value_basis"] == "pressure_loss"

def test_interpolated_pressure_loss_preference_requires_both_verified_brackets():
    records = (
        {
            "model_id": "T-INTERP", "family": "test-supply", "neck_size": "10 in",
            "airflow_cfm": 300, "total_pressure_inwg": 0.30,
            "pressure_loss_inwg": 0.10, "pressure_loss_basis_verified": True,
            "throw_max_ft": 20, "nc_numeric": 25,
            "verification_status": "verified",
            "automatic_selection_approved": True, "family_engine_approved": True,
        },
        {
            "model_id": "T-INTERP", "family": "test-supply", "neck_size": "10 in",
            "airflow_cfm": 500, "total_pressure_inwg": 0.34,
            "pressure_loss_inwg": 0.20, "pressure_loss_basis_verified": False,
            "throw_max_ft": 20, "nc_numeric": 25,
            "verification_status": "verified",
            "automatic_selection_approved": True, "family_engine_approved": True,
        },
    )
    service = DiffuserSelectionService(DiffuserCatalogRegistry((DiffuserCatalog(
        catalog_id="test", manufacturer="Test Vendor", version="1", records=records,
    ),)))
    result = service.select(DiffuserSelectionRequest(
        room_id="R-1", equipment_id="AHU-1", room_airflow_cfm=400,
        equipment_airflow_cfm=500, catalog_id="test", family="test-supply",
        max_pressure_drop_inwg=0.15, pressure_basis="pressure_loss",
        pressure_limit_mode="preference",
    ))

    assert result.status is DiffuserSelectionStatus.SELECTED
    assert result.candidate["pressure_assessment"]["comparable"] is False
    assert result.candidate["pressure_assessment"]["value_inwg"] is None
    assert any("pressure_loss pressure is missing" in warning
               for warning in result.warnings)
