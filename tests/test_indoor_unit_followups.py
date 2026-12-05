import math

import pytest

import indoor_unit_placement as module
from indoor_unit_placement import (
    UnitFootprint,
    UnitPlacementStatus,
    _trunk_branch_length,
    airflow_input_warnings,
    auto_place_indoor_unit,
    footprint_rect,
    validate_indoor_unit_position,
)

ROOM = [(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)]
FOUR = [(1.5, 1.0), (4.5, 1.0), (1.5, 3.0), (4.5, 3.0)]
UNIT = UnitFootprint(0.9, 0.7)


def _gap(point, x, y, rotation=0):
    x0, y0, x1, y1 = footprint_rect(x, y, UNIT, rotation)
    return math.hypot(max(x0 - point[0], 0.0, point[0] - x1),
                      max(y0 - point[1], 0.0, point[1] - y1))


# --- return grilles are exclusion zones, not only a score term -------------

def test_manual_unit_on_top_of_return_is_rejected():
    errors = validate_indoor_unit_position(
        ROOM, 3.0, 2.0, UNIT, 0, FOUR, returns=[(3.0, 2.0)])
    assert any("return #1" in e for e in errors)


def test_manual_return_gap_boundary():
    # Unit spans x 2.55..3.45. A return at 3.70 is 0.25 m away (too close);
    # one at 3.80 is 0.35 m away (clear of the 0.30 m gap).
    assert any("return #1" in e for e in validate_indoor_unit_position(
        ROOM, 3.0, 2.0, UNIT, 0, FOUR, returns=[(3.70, 2.0)]))
    assert validate_indoor_unit_position(
        ROOM, 3.0, 2.0, UNIT, 0, FOUR, returns=[(3.80, 2.0)]) == ()


def test_returns_argument_is_optional_and_changes_nothing_when_absent():
    assert validate_indoor_unit_position(ROOM, 3.0, 2.0, UNIT, 0, FOUR) == \
        validate_indoor_unit_position(ROOM, 3.0, 2.0, UNIT, 0, FOUR, returns=())


def test_auto_placement_keeps_clear_of_a_return_at_the_best_spot():
    free = auto_place_indoor_unit(ROOM, UNIT, FOUR)
    ret = (free.best.x_m, free.best.y_m)  # a return exactly where the unit wants to go
    result = auto_place_indoor_unit(ROOM, UNIT, FOUR, returns=[ret])
    assert result.status is UnitPlacementStatus.SUCCESS
    for cand in (result.best, *result.alternatives):
        assert _gap(ret, cand.x_m, cand.y_m, cand.rotation_deg) >= module.DEFAULT_RETURN_GAP_M - 1e-9
        assert validate_indoor_unit_position(
            ROOM, cand.x_m, cand.y_m, UNIT, cand.rotation_deg, FOUR, returns=[ret]) == ()


# --- partial airflow data is reported instead of silently guessed ----------

def test_mixed_airflow_names_the_guessed_diffusers():
    warnings = airflow_input_warnings(4, [100.0, 0.0, 100.0, float("nan")])
    assert len(warnings) == 1
    assert "#2" in warnings[0] and "#4" in warnings[0]


def test_complete_none_or_all_missing_airflow_has_no_warning():
    assert airflow_input_warnings(4, [100.0] * 4) == ()
    assert airflow_input_warnings(4, None) == ()
    assert airflow_input_warnings(4, [0.0] * 4) == ()


def test_short_airflow_list_counts_missing_entries():
    assert "#3" in airflow_input_warnings(3, [100.0, 200.0])[0]


def test_auto_place_surfaces_the_airflow_warning():
    result = auto_place_indoor_unit(
        ROOM, UNIT, FOUR, diffuser_airflows_cfm=[100.0, 0.0, 100.0, 100.0])
    assert result.status is UnitPlacementStatus.SUCCESS
    assert any("#2" in m for m in result.messages)
    clean = auto_place_indoor_unit(
        ROOM, UNIT, FOUR, diffuser_airflows_cfm=[100.0] * 4)
    assert not any("Airflow" in m for m in clean.messages)


def test_manual_unit_rejects_overlap_with_another_unit():
    errors = validate_indoor_unit_position(
        ROOM, 3.0, 2.0, UNIT, 0, FOUR,
        other_units=[((3.0, 2.0), UNIT, 0)])
    assert any("overlaps indoor unit #1" in error for error in errors)


def test_auto_place_avoids_existing_unit_footprint():
    existing = ((3.0, 2.0), UNIT, 0)
    result = auto_place_indoor_unit(ROOM, UNIT, FOUR, other_units=[existing])
    assert result.status is UnitPlacementStatus.SUCCESS
    for candidate in (result.best, *result.alternatives):
        assert not validate_indoor_unit_position(
            ROOM, candidate.x_m, candidate.y_m, UNIT, candidate.rotation_deg,
            FOUR, other_units=[existing])


def test_cfm_weighting_numbers_are_unchanged_by_the_refactor():
    points = [(1.0, 1.0), (4.0, 1.0), (1.0, 3.0), (4.0, 2.0)]
    assert _trunk_branch_length((2.5, 2.0), points) == pytest.approx(6.0)
    assert _trunk_branch_length(
        (2.5, 2.0), points, airflow_cfm=[100.0, 100.0, 100.0, 400.0]
    ) == pytest.approx(3.0 + 3.0 / 1.75)
    assert _trunk_branch_length(
        (2.5, 2.0), points, airflow_cfm=[250.0] * 4) == pytest.approx(6.0)


def test_module_docstring_does_not_claim_a_duct_router_exists():
    doc = " ".join(module.__doc__.split())
    assert "duct router builds" not in doc
    assert "No duct router exists yet" in doc
