import pytest

from air_distribution.engine import calculate_throw
from air_distribution.physics import (
    archimedes_number,
    ashrae_zone3_velocity_profile,
    circular_jet_entrainment_ratio,
    coanda_separation_distance,
    direction_from_yaw_pitch,
    slot_jet_entrainment_ratio,
    zone3_jet_decay,
    zone4_50fpm_throw_estimate,
)


def test_ashrae_fundamentals_2025_ch20_example_1_50fpm_throw():
    # ASHRAE example: 12x18 in grille, 11.25x17.25 in core,
    # Ao=80% core, Q=600 CFM, Kc3=5.0.
    core_area_m2 = (11.25 * 17.25 * 0.8) * (0.0254 ** 2)
    result = calculate_throw(
        airflow_cfm=600.0,
        effective_outlet_area_m2=core_area_m2,
        target_velocity_m_s=50.0 * 0.00508,
        family="four_way_ceiling",
        kc3=5.0,
    )
    # Independent hand result from the published IP-unit example equation.
    assert result.throw_ft == pytest.approx(57.8, abs=0.15)
    zone4 = zone4_50fpm_throw_estimate(result.throw_m)
    assert zone4.value / 0.3048 == pytest.approx(40.45, abs=0.15)


@pytest.mark.parametrize(
    ("terminal_fpm", "expected_throw_ft"),
    [(100.0, 28.9), (150.0, 19.3)],
)
def test_ashrae_example_1_other_terminal_velocities(terminal_fpm, expected_throw_ft):
    core_area_m2 = (11.25 * 17.25 * 0.8) * (0.0254 ** 2)
    result = calculate_throw(
        airflow_cfm=600.0,
        effective_outlet_area_m2=core_area_m2,
        target_velocity_m_s=terminal_fpm * 0.00508,
        family="unknown",
        kc3=5.0,
    )
    assert result.throw_ft == pytest.approx(expected_throw_ft, abs=0.15)


def test_ashrae_equation_6_half_velocity_radius():
    result = ashrae_zone3_velocity_profile(
        centerline_velocity_m_s=1.0,
        radial_distance_m=0.25,
        half_velocity_radius_m=0.25,
    )
    assert result.value == pytest.approx(0.5, abs=0.004)
    assert result.method == "ASHRAE_Fundamentals_2025_Ch20_Eq6"


def test_circular_entrainment_ratio_increases_linearly_with_distance():
    short = circular_jet_entrainment_ratio(
        distance_m=5.0, centerline_constant=5.0, outlet_area_m2=0.1,
    )
    long = circular_jet_entrainment_ratio(
        distance_m=10.0, centerline_constant=5.0, outlet_area_m2=0.1,
    )
    assert long.value == pytest.approx(2.0 * short.value)


def test_slot_entrainment_ratio_scales_with_sqrt_distance():
    short = slot_jet_entrainment_ratio(
        distance_m=2.0, centerline_constant=5.5, outlet_slot_height_m=0.05,
    )
    long = slot_jet_entrainment_ratio(
        distance_m=8.0, centerline_constant=5.5, outlet_slot_height_m=0.05,
    )
    assert long.value == pytest.approx(2.0 * short.value)


def test_archimedes_number_changes_sign_with_temperature_difference():
    hot = archimedes_number(
        characteristic_length_m=0.2, jet_temperature_k=303.15,
        ambient_temperature_k=295.15, initial_velocity_m_s=4.0,
    )
    cold = archimedes_number(
        characteristic_length_m=0.2, jet_temperature_k=285.15,
        ambient_temperature_k=295.15, initial_velocity_m_s=4.0,
    )
    assert hot.value > 0
    assert cold.value < 0


def test_coanda_separation_correlation_requires_supported_outlet_and_ip_units():
    result = coanda_separation_distance(
        outlet_type="round", centerline_constant=1.1,
        room_jet_delta_t_f=10.0, mean_room_temperature_rankine=530.0,
        airflow_cfm=250.0, diffuser_static_pressure_inwg=0.08,
    )
    assert result.value > 0
    assert result.unit == "ft"
    with pytest.raises(ValueError, match="slot or round"):
        coanda_separation_distance(
            outlet_type="square", centerline_constant=3.8,
            room_jet_delta_t_f=10.0, mean_room_temperature_rankine=530.0,
            airflow_cfm=500.0, diffuser_static_pressure_inwg=0.08,
        )


@pytest.mark.parametrize(
    ("yaw", "pitch", "expected"),
    [
        (0.0, 0.0, (1.0, 0.0, 0.0)),
        (90.0, 0.0, (0.0, 1.0, 0.0)),
        (0.0, -90.0, (0.0, 0.0, -1.0)),
        (180.0, 0.0, (-1.0, 0.0, 0.0)),
    ],
)
def test_deflector_orientation_vector(yaw, pitch, expected):
    result = direction_from_yaw_pitch(yaw_deg=yaw, pitch_deg=pitch)
    assert (result.x, result.y, result.z) == pytest.approx(expected, abs=1e-12)


def test_zone4_correction_is_conditional_documented_estimate():
    result = zone4_50fpm_throw_estimate(10.0)
    assert result.value == pytest.approx(7.0)
    assert result.verification_status == "conditional_engineering_approximation"


def test_zone3_jet_decay_matches_zone3_centerline_relation():
    first = zone3_jet_decay(
        airflow_m3_s=0.25, centerline_constant=3.8,
        outlet_area_m2=0.09, distance_m=4.0,
    )
    second = zone3_jet_decay(
        airflow_m3_s=0.25, centerline_constant=3.8,
        outlet_area_m2=0.09, distance_m=8.0,
    )
    assert first.value == pytest.approx(3.8 * 0.25 / (4.0 * 0.3))
    assert second.value == pytest.approx(first.value / 2.0)


def test_ashrae_eq13_ip_unit_correlation_matches_hand_calculation():
    result = coanda_separation_distance(
        outlet_type="round",
        centerline_constant=1.1,
        room_jet_delta_t_f=10.0,
        mean_room_temperature_rankine=530.0,
        airflow_cfm=250.0,
        diffuser_static_pressure_inwg=0.08,
        separation_coefficient=1.2,
    )
    expected_ft = (
        11.91 * 1.2 * (1.1 ** 0.5) * ((530.0 / 10.0) ** 0.5)
        * (250.0 ** 0.25) * (0.08 ** 0.375)
    )
    assert result.value == pytest.approx(expected_ft, rel=1e-12)
    assert result.unit == "ft"


def test_ashrae_circular_entrainment_matches_direct_reference_equation():
    result = circular_jet_entrainment_ratio(
        distance_m=4.0, centerline_constant=5.0, outlet_area_m2=0.09,
    )
    assert result.value == pytest.approx(2.0 * 4.0 / (5.0 * 0.3))


def test_ashrae_slot_entrainment_matches_direct_reference_equation():
    result = slot_jet_entrainment_ratio(
        distance_m=2.0, centerline_constant=5.5, outlet_slot_height_m=0.05,
    )
    assert result.value == pytest.approx(((2.0 / 5.5) * (2.0 / 0.05)) ** 0.5)
