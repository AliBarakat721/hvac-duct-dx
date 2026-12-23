import math

import pytest

from air_distribution.adpi import (
    ADPIError,
    OccupiedZonePoint,
    calculate_adpi,
    effective_draft_temperature_k,
    maximum_vertical_temperature_gradient_k_per_m,
    uncalculated_air_distribution_assessment,
)


def _calculate(points, **kwargs):
    return calculate_adpi(
        points, application="mixed_air_cooling", **kwargs)


def _point(temperature, velocity, point_id="P1", x=1.0, y=1.0, z=1.1):
    return OccupiedZonePoint(
        point_id=point_id,
        x_m=x,
        y_m=y,
        z_m=z,
        local_temperature_c=temperature,
        local_velocity_m_s=velocity,
    )


def test_effective_draft_temperature_uses_ashrae_ch57_si_equation():
    assert effective_draft_temperature_k(
        local_temperature_c=24.0,
        control_temperature_c=24.0,
        local_velocity_m_s=0.15,
    ) == pytest.approx(0.0)


def test_effective_draft_temperature_kombines_temperature_and_velocity():
    expected = (25.0 - 24.0) - 7.73 * (0.25 - 0.15)
    assert effective_draft_temperature_k(
        local_temperature_c=25.0,
        control_temperature_c=24.0,
        local_velocity_m_s=0.25,
    ) == pytest.approx(expected)


def test_adpi_counts_only_points_meeting_both_criteria():
    points = (
        _point(24.0, 0.20, "P1"),
        _point(24.5, 0.30, "P2"),
        _point(26.0, 0.20, "P3"),
        _point(24.0, 0.36, "P4"),
    )
    result = _calculate(points, control_temperature_c=24.0)

    assert result.comfortable_points == 2
    assert result.total_points == 4
    assert result.sample_point_ids == ("P1", "P2", "P3", "P4")
    assert result.adpi_percent == pytest.approx(50.0)
    assert result.status == "below_target"
    assert result.reference.endswith("2015 Chapter 57, Equation (2)")


def test_adpi_uses_strict_effective_draft_temperature_bounds():
    points = (
        _point(-1.7, 0.15, "lower-bound"),
        _point(1.1, 0.15, "upper-bound"),
        _point(0.0, 0.15, "inside"),
    )
    result = _calculate(points, control_temperature_c=0.0)
    assert result.comfortable_points == 1
    assert result.adpi_percent == pytest.approx(100.0 / 3.0)


def test_adpi_meets_eighty_percent_target():
    points = tuple(_point(24.0, 0.20, f"P{i}") for i in range(8))
    points += (_point(26.0, 0.20, "P8"), _point(24.0, 0.36, "P9"))
    result = _calculate(points, control_temperature_c=24.0)
    assert result.adpi_percent == pytest.approx(80.0)
    assert result.status == "meets_target"


@pytest.mark.parametrize("velocity", [-0.01, math.nan, math.inf, True])
def test_adpi_rejects_invalid_velocity(velocity):
    with pytest.raises(ADPIError):
        _calculate(
            (_point(24.0, velocity),),
            control_temperature_c=24.0,
        )


@pytest.mark.parametrize("temperature", [math.nan, math.inf, True, "bad"])
def test_adpi_rejects_invalid_temperature(temperature):
    with pytest.raises(ADPIError):
        _calculate(
            (_point(temperature, 0.2),),
            control_temperature_c=24.0,
        )


def test_adpi_requires_complete_non_empty_sample_set():
    with pytest.raises(ADPIError, match="at least one"):
        _calculate((), control_temperature_c=24.0)
    with pytest.raises(ADPIError, match="OccupiedZonePoint"):
        _calculate(({"temperature": 24.0},), control_temperature_c=24.0)


def test_adpi_rejects_invalid_control_temperature_and_target():
    with pytest.raises(ADPIError):
        _calculate(
            (_point(24.0, 0.2),),
            control_temperature_c=math.nan,
        )
    with pytest.raises(ADPIError):
        _calculate(
            (_point(24.0, 0.2),),
            control_temperature_c=24.0,
            target_percent=101,
        )


def test_room_designer_assessment_does_not_claim_uncomputed_results():
    assert uncalculated_air_distribution_assessment() == {
        "coverage_status": "not_calculated",
        "geometric_coverage_status": "not_calculated",
        "occupied_zone_velocity_status": "not_calculated",
        "vertical_temperature_gradient_status": "not_calculated",
        "adpi_status": "not_calculated",
        "jet_interaction_status": "not_verified",
        "engineering_status": "PRELIMINARY",
    }



def test_adpi_rejects_missing_or_duplicate_point_identity():
    with pytest.raises(ADPIError, match="point_id"):
        _calculate(
            (_point(24.0, 0.2, ""),),
            control_temperature_c=24.0,
        )
    with pytest.raises(ADPIError, match="duplicate"):
        _calculate(
            (_point(24.0, 0.2, "P1"), _point(24.0, 0.2, "P1")),
            control_temperature_c=24.0,
        )


def test_adpi_rejects_non_finite_sample_coordinates():
    with pytest.raises(ADPIError, match="x_m"):
        _calculate(
            (_point(24.0, 0.2, x=math.nan),),
            control_temperature_c=24.0,
        )


def test_adpi_rejects_non_cooling_or_unmixed_application():
    with pytest.raises(ADPIError, match="mixed-air cooling"):
        calculate_adpi(
            (_point(24.0, 0.2),),
            control_temperature_c=24.0,
            application="heating",
        )


def test_vertical_temperature_gradient_uses_only_paired_plan_locations():
    points = (
        _point(22.0, 0.1, "low", x=1, y=1, z=0.1),
        _point(23.5, 0.1, "mid", x=1, y=1, z=1.1),
        _point(24.1, 0.1, "high", x=1, y=1, z=1.7),
        _point(24.0, 0.1, "unpaired", x=2, y=2, z=0.1),
    )
    assert maximum_vertical_temperature_gradient_k_per_m(points) == pytest.approx(1.5)


def test_vertical_temperature_gradient_is_not_invented_without_vertical_pairs():
    points = (_point(22, 0.1, "P1", x=1, y=1, z=1.1),
              _point(23, 0.1, "P2", x=2, y=2, z=1.1))
    assert maximum_vertical_temperature_gradient_k_per_m(points) is None
