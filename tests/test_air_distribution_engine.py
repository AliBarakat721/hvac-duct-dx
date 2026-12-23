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

    
def test_ashrae_table1_generic_coefficients_and_area_bases():
    from air_distribution.engine import GENERIC_KC3, ao_basis_for_family

    expected = {
        JetFamily.CCD_RADIAL: (1.1, "neck"),
        JetFamily.FOUR_WAY_CEILING: (3.8, "neck"),
        JetFamily.HIGH_SIDEWALL_ZERO_DEFLECTION: (5.7, "free"),
        JetFamily.HIGH_SIDEWALL_WIDE_DEFLECTION: (4.2, "free"),
        JetFamily.HIGH_SIDEWALL_LINEAR_CORE_LT_100MM: (4.4, "free"),
        JetFamily.HIGH_SIDEWALL_LINEAR_CORE_GT_100MM: (5.0, "free"),
        JetFamily.LOW_SIDEWALL_UP_WALL_NO_DEFLECTION: (4.5, "free"),
        JetFamily.LOW_SIDEWALL_WIDE_DEFLECTION: (3.0, "free"),
        JetFamily.BASEBOARD_UP_WALL_NO_SPREAD: (4.0, "core"),
        JetFamily.BASEBOARD_WIDE_SPREAD: (2.0, "core"),
        JetFamily.FLOOR_GRILLE_NO_DEFLECTION: (4.7, "free"),
        JetFamily.FLOOR_GRILLE_WIDE_DEFLECTION: (1.6, "free"),
        JetFamily.CEILING_LINEAR_SLOT_SURFACE: (5.5, "free"),
        JetFamily.CEILING_LINEAR_SLOT_FREE_JET: (3.9, "free"),
        JetFamily.AIR_CURTAIN_FREE_JET: (6.0, "free"),
    }
    assert set(GENERIC_KC3) == set(expected)
    for family, (coefficient, basis) in expected.items():
        assert GENERIC_KC3[family] == pytest.approx(coefficient)
        assert ao_basis_for_family(family) == basis


def test_three_way_ceiling_has_no_generic_table1_coefficient():
    from air_distribution.engine import GENERIC_KC3
    assert JetFamily.THREE_WAY_CEILING not in GENERIC_KC3


@pytest.mark.parametrize(
    ("core_height_mm", "expected_family"),
    [
        (99.9, JetFamily.HIGH_SIDEWALL_LINEAR_CORE_LT_100MM),
        (100.1, JetFamily.HIGH_SIDEWALL_LINEAR_CORE_GT_100MM),
        (100.0, None),
    ],
)
def test_high_sidewall_linear_kc3_threshold_is_strict(core_height_mm, expected_family):
    from air_distribution.engine import high_sidewall_linear_family

    assert high_sidewall_linear_family(core_height_mm) is expected_family



def test_50_fpm_throw_warns_about_conditional_zone4_correction_without_applying_it():
    result = calculate_throw(
        airflow_cfm=500,
        effective_outlet_area_m2=0.02,
        target_velocity_m_s=50.0 / 196.850394,
        family=JetFamily.CCD_RADIAL,
    )
    assert any("50 fpm terminal point may fall in Zone 4" in item for item in result.warnings)
    assert result.throw_m == pytest.approx(
        1.1 * (500 / 2118.880003)
        / ((50.0 / 196.850394) * math.sqrt(0.02))
    )


def test_non_50_fpm_throw_does_not_emit_zone4_50_fpm_warning():
    result = calculate_throw(
        airflow_cfm=500,
        effective_outlet_area_m2=0.02,
        target_velocity_m_s=100.0 / 196.850394,
        family=JetFamily.CCD_RADIAL,
    )
    assert not any("50 fpm terminal point may fall in Zone 4" in item for item in result.warnings)
