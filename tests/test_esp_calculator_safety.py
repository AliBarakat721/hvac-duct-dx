import math

import pytest

from main import ESPInput, calculate_esp


def test_legacy_esp_calculator_is_explicitly_preliminary():
    result = calculate_esp(
        ESPInput(
            supply_duct_length_m=10.0,
            return_duct_length_m=5.0,
            elbow_90_count=2,
            accessories=["filter_standard", "diffuser"],
        )
    )

    assert result.total == pytest.approx(
        15.0 * 0.015 + 2 * 0.010 + 0.08 + 0.03
    )
    assert result.provenance_status == (
        "PRELIMINARY_ESTIMATE_NOT_FOR_VERIFIED_SELECTION"
    )
    assert all(isinstance(value, (int, float)) for value in result.breakdown.values())


@pytest.mark.parametrize(
    "accessories",
    [
        ["unknown_accessory"],
        ["filter_standard", "not_in_catalog"],
    ],
)
def test_unknown_accessories_are_rejected_instead_of_zero_loss(accessories):
    with pytest.raises(ValueError, match="Unsupported accessory"):
        calculate_esp(ESPInput(accessories=accessories))


@pytest.mark.parametrize(
    "field,value",
    [
        ("supply_duct_length_m", -0.1),
        ("return_duct_length_m", -1.0),
        ("custom_additions", -0.01),
        ("supply_duct_length_m", math.nan),
        ("return_duct_length_m", math.inf),
    ],
)
def test_negative_or_non_finite_pressure_inputs_are_rejected(field, value):
    with pytest.raises(ValueError, match="finite number|cannot be negative"):
        calculate_esp(ESPInput(**{field: value}))


@pytest.mark.parametrize(
    "field,value",
    [
        ("elbow_90_count", -1),
        ("tee_count", 1.5),
        ("reducer_count", True),
    ],
)
def test_invalid_fitting_counts_are_rejected(field, value):
    with pytest.raises(ValueError, match="non-negative integer"):
        calculate_esp(ESPInput(**{field: value}))


@pytest.mark.parametrize(
    "field,value",
    [
        ("supply_duct_length_m", True),
        ("return_duct_length_m", False),
        ("custom_additions", True),
    ],
)
def test_boolean_pressure_inputs_are_rejected(field, value):
    with pytest.raises(ValueError, match="finite number"):
        calculate_esp(ESPInput(**{field: value}))


def test_malformed_accessory_collection_is_rejected():
    with pytest.raises(ValueError, match="list or tuple"):
        calculate_esp(ESPInput(accessories=None))
