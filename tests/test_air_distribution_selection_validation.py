import pytest

from air_distribution.selection import evaluate_selected_diffuser_screening


_CANDIDATE = {
    "model_id": "4SCD-12",
    "family": "4SCD",
    "neck_size": "12 x 12 in",
}


@pytest.mark.parametrize("targets", [(None,), ("not-a-number",), (0,), (float("nan"),), ()])
def test_invalid_target_velocities_raise_clear_value_error(targets):
    with pytest.raises(ValueError, match="target"):
        evaluate_selected_diffuser_screening(
            _CANDIDATE,
            airflow_per_diffuser_cfm=150.0,
            target_velocities_fpm=targets,
        )


def test_numeric_string_target_velocity_is_normalized_before_comparison():
    result = evaluate_selected_diffuser_screening(
        _CANDIDATE,
        airflow_per_diffuser_cfm=150.0,
        target_velocities_fpm=("50",),
    )
    assert result["status"] == "screened"
    assert "50.0" in result["throw_zone3_m_by_terminal_velocity_fpm"]


@pytest.mark.parametrize(
    "dimensions",
    [(None, "bad", 3.0), (float("nan"), 6.0, 3.0), (0.0, 6.0, 3.0), "8x6x3", 3.0, {"length": 8, "width": 6}],
)
def test_invalid_room_dimensions_omit_room_span_without_crashing(dimensions):
    result = evaluate_selected_diffuser_screening(
        _CANDIDATE,
        airflow_per_diffuser_cfm=150.0,
        room_dimensions_m=dimensions,
    )
    assert result["status"] == "screened"
    assert result["room_span_m"] is None
    assert any("Room dimensions are incomplete or invalid" in warning
               for warning in result["warnings"])
