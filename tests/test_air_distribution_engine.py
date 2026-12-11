import math

import pytest

from air_distribution.engine import (
    AirDistributionError,
    JetFamily,
    calculate_centerline_velocity,
    calculate_throw,
    cfm_to_m3s,
)


def test_cfm_conversion():
    assert cfm_to_m3s(2118.880003) == pytest.approx(1.0)


@pytest.mark.parametrize(
    ("family", "expected_k"),
    [(JetFamily.CCD_RADIAL, 1.1), (JetFamily.FOUR_WAY_CEILING, 3.8)],
)
def test_generic_coefficients_are_explicit(family, expected_k):
    result = calculate_throw(
        airflow_cfm=500,
        effective_outlet_area_m2=0.01,
        target_velocity_m_s=0.254,
        family=family,
    )
    assert result.kc3 == expected_k
    assert result.verification_status == "engineering_estimate_not_product_verified"


def test_throw_increases_with_airflow():
    common = dict(
        effective_outlet_area_m2=0.02,
        target_velocity_m_s=0.254,
        family=JetFamily.CCD_RADIAL,
    )
    low = calculate_throw(airflow_cfm=300, **common)
    high = calculate_throw(airflow_cfm=600, **common)
    assert high.throw_m == pytest.approx(2 * low.throw_m)


def test_throw_decreases_with_target_velocity():
    common = dict(
        airflow_cfm=500,
        effective_outlet_area_m2=0.02,
        family=JetFamily.CCD_RADIAL,
    )
    low = calculate_throw(target_velocity_m_s=0.2, **common)
    high = calculate_throw(target_velocity_m_s=0.4, **common)
    assert low.throw_m == pytest.approx(2 * high.throw_m)


def test_velocity_and_throw_are_inverse():
    values = dict(
        airflow_cfm=500,
        effective_outlet_area_m2=0.02,
        family=JetFamily.FOUR_WAY_CEILING,
    )
    throw = calculate_throw(target_velocity_m_s=0.254, **values)
    velocity = calculate_centerline_velocity(
        airflow_cfm=values["airflow_cfm"],
        effective_outlet_area_m2=values["effective_outlet_area_m2"],
        distance_m=throw.throw_m,
        family=values["family"],
    )
    assert velocity == pytest.approx(0.254)


def test_three_way_family_fails_closed():
    with pytest.raises(AirDistributionError, match="no generic Kc3"):
        calculate_throw(
            airflow_cfm=500,
            effective_outlet_area_m2=0.02,
            target_velocity_m_s=0.254,
            family=JetFamily.THREE_WAY_CEILING,
        )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"airflow_cfm": 0, "effective_outlet_area_m2": 0.02, "target_velocity_m_s": 0.254, "family": JetFamily.CCD_RADIAL},
        {"airflow_cfm": 500, "effective_outlet_area_m2": 0, "target_velocity_m_s": 0.254, "family": JetFamily.CCD_RADIAL},
        {"airflow_cfm": 500, "effective_outlet_area_m2": 0.02, "target_velocity_m_s": math.nan, "family": JetFamily.CCD_RADIAL},
    ],
)
def test_invalid_inputs_rejected(kwargs):
    with pytest.raises(AirDistributionError):
        calculate_throw(**kwargs)
