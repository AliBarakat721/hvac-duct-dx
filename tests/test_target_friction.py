import math

import pytest

from duct_design import (
    DuctDesignCalculationError,
    DuctDesignOptions,
    DuctSegmentInput,
    evaluate_rectangular_duct,
    run_design,
    search_target_friction,
)
from duct_design.target_friction import (
    TargetFrictionSearchRequest,
    TargetFrictionSearchResult,
    _candidate_dimensions as target_candidate_dimensions,
)
from duct_design.engine import _candidate_dimensions as engine_candidate_dimensions


def test_target_friction_reuses_engine_candidate_grid():
    assert target_candidate_dimensions is engine_candidate_dimensions


def _request(*, target=0.08, airflow=1000, fitting_k=0, options=None):
    return TargetFrictionSearchRequest(
        segment=DuctSegmentInput("S1", airflow, 50, fitting_k),
        options=options or DuctDesignOptions(
            max_velocity_fpm=1500,
            max_friction_inwg_100ft=0.001,
            min_width_in=8,
            max_width_in=24,
            min_height_in=8,
            max_height_in=16,
            size_step_in=1,
            max_aspect_ratio=3,
        ),
        target_friction_inwg_100ft=target,
    )


def test_valid_request_returns_auditably_typed_candidate():
    result = search_target_friction(_request())

    assert isinstance(result, TargetFrictionSearchResult)
    assert result.tag == "S1"
    assert result.airflow_cfm == 1000
    assert result.target_friction_inwg_100ft == 0.08
    assert result.actual_friction_inwg_100ft == result.sizing_result.friction_rate_inwg_100ft
    assert result.friction_deviation_inwg_100ft == pytest.approx(
        abs(result.actual_friction_inwg_100ft - result.target_friction_inwg_100ft)
    )


def test_selected_candidate_has_smallest_deviation_among_valid_candidates():
    request = _request(target=0.06)
    result = search_target_friction(request)
    valid = []
    for height in range(8, 17):
        for width in range(8, 25):
            if max(width, height) / min(width, height) > 3:
                continue
            evaluated = evaluate_rectangular_duct(request.segment, width, height, request.options)
            if evaluated.velocity_fpm <= request.options.max_velocity_fpm:
                valid.append(abs(evaluated.friction_rate_inwg_100ft - request.target_friction_inwg_100ft))
    assert valid
    assert result.friction_deviation_inwg_100ft == pytest.approx(min(valid))


def test_actual_friction_is_from_the_shared_evaluator_not_the_target():
    request = _request(target=0.123456)
    result = search_target_friction(request)
    expected = evaluate_rectangular_duct(
        request.segment, result.width_in, result.height_in, request.options
    )
    assert result.actual_friction_inwg_100ft == pytest.approx(expected.friction_rate_inwg_100ft)
    assert result.actual_friction_inwg_100ft != request.target_friction_inwg_100ft


def test_target_is_not_applied_as_existing_maximum_friction_constraint():
    request = _request(target=0.01)
    result = search_target_friction(request)
    assert result.actual_friction_inwg_100ft > request.options.max_friction_inwg_100ft


def test_target_selection_is_independent_of_maximum_friction_option():
    permissive = _request(
        target=0.06,
        options=DuctDesignOptions(
            max_velocity_fpm=1500,
            max_friction_inwg_100ft=0.01,
            min_width_in=8,
            max_width_in=24,
            min_height_in=8,
            max_height_in=16,
            size_step_in=1,
            max_aspect_ratio=3,
        ),
    )
    relaxed = _request(
        target=0.06,
        options=DuctDesignOptions(
            max_velocity_fpm=1500,
            max_friction_inwg_100ft=1.0,
            min_width_in=8,
            max_width_in=24,
            min_height_in=8,
            max_height_in=16,
            size_step_in=1,
            max_aspect_ratio=3,
        ),
    )
    first = search_target_friction(permissive)
    second = search_target_friction(relaxed)
    assert (first.width_in, first.height_in) == (second.width_in, second.height_in)
    assert first.actual_friction_inwg_100ft == pytest.approx(second.actual_friction_inwg_100ft)
    assert first.target_friction_inwg_100ft == second.target_friction_inwg_100ft


def test_maximum_velocity_dimension_grid_and_aspect_constraints_are_respected():
    request = _request()
    result = search_target_friction(request)
    assert result.velocity_fpm <= request.options.max_velocity_fpm
    assert request.options.min_width_in <= result.width_in <= request.options.max_width_in
    assert request.options.min_height_in <= result.height_in <= request.options.max_height_in
    assert max(result.width_in, result.height_in) / min(result.width_in, result.height_in) <= 3
    assert result.width_in.is_integer() and result.height_in.is_integer()


def test_size_increment_is_respected_when_minimum_is_not_zero_aligned():
    options = DuctDesignOptions(
        max_velocity_fpm=5000,
        max_friction_inwg_100ft=0.08,
        min_width_in=8.5,
        max_width_in=12.5,
        min_height_in=8.5,
        max_height_in=12.5,
        size_step_in=0.5,
        max_aspect_ratio=2,
    )
    result = search_target_friction(_request(options=options))
    assert (result.width_in / options.size_step_in).is_integer()
    assert (result.height_in / options.size_step_in).is_integer()
    assert result.width_in >= options.min_width_in
    assert result.height_in >= options.min_height_in


@pytest.mark.parametrize("target", [0, -0.1, math.nan, math.inf, -math.inf])
def test_invalid_target_is_rejected(target):
    with pytest.raises(DuctDesignCalculationError, match="Target friction"):
        search_target_friction(_request(target=target))


@pytest.mark.parametrize(
    "search_request",
    [
        _request(airflow=0),
        _request(airflow=math.nan),
        _request(options=DuctDesignOptions(size_step_in=0)),
    ],
)
def test_invalid_airflow_or_options_are_rejected(search_request):
    with pytest.raises(DuctDesignCalculationError):
        search_target_friction(search_request)


def test_no_valid_candidate_has_a_clear_error():
    options = DuctDesignOptions(
        max_velocity_fpm=1,
        max_friction_inwg_100ft=0.08,
        min_width_in=8,
        max_width_in=8,
        min_height_in=8,
        max_height_in=8,
        size_step_in=1,
        max_aspect_ratio=1,
    )
    with pytest.raises(DuctDesignCalculationError, match="No rectangular duct size"):
        search_target_friction(_request(options=options))


def test_equal_ranking_is_deterministic_and_does_not_use_fitting_loss():
    options = DuctDesignOptions(
        max_velocity_fpm=5000,
        max_friction_inwg_100ft=0.08,
        min_width_in=8,
        max_width_in=12,
        min_height_in=8,
        max_height_in=12,
        size_step_in=1,
        max_aspect_ratio=2,
    )
    no_fittings = search_target_friction(_request(target=0.1, fitting_k=0, options=options))
    with_fittings = search_target_friction(_request(target=0.1, fitting_k=20, options=options))
    assert (no_fittings.width_in, no_fittings.height_in) == (
        with_fittings.width_in, with_fittings.height_in
    )


def test_search_calls_evaluate_rectangular_duct_for_candidates(monkeypatch):
    import duct_design.target_friction as service

    original = service.evaluate_rectangular_duct
    calls = []

    def observe(*args, **kwargs):
        calls.append((args[1], args[2]))
        return original(*args, **kwargs)

    monkeypatch.setattr(service, "evaluate_rectangular_duct", observe)
    search_target_friction(_request())
    assert calls


def test_existing_size_rect_and_run_design_behavior_remains_available():
    options = DuctDesignOptions()
    results = run_design((DuctSegmentInput("S1", 1000, 50),), options)
    assert len(results) == 1
    assert results[0].friction_rate_inwg_100ft <= options.max_friction_inwg_100ft
