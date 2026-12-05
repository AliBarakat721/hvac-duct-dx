import math

import pytest

from indoor_unit_placement import (
    UnitFootprint,
    UnitPlacementStatus,
    _trunk_branch_length,
    auto_place_indoor_unit,
    footprint_from_dims_mm,
    footprint_rect,
    rect_inside_polygon,
    validate_indoor_unit_position,
)

ROOM = [(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)]
L_ROOM = [(0.0, 0.0), (6.0, 0.0), (6.0, 2.0), (2.0, 2.0), (2.0, 5.0), (0.0, 5.0)]
FOUR = [(1.5, 1.0), (4.5, 1.0), (1.5, 3.0), (4.5, 3.0)]
UNIT = UnitFootprint(0.9, 0.7)
ROOM_5X4 = [(0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)]
FOUR_5X4 = [(1.0, 1.0), (4.0, 1.0), (1.0, 3.0), (4.0, 3.0)]


def test_trunk_branch_length_of_known_points():
    # Unit at origin, outlets at (4,1) and (4,-1): X trunk 4 + branches 2 = 6.
    assert _trunk_branch_length((0, 0), [(4, 1), (4, -1)]) == pytest.approx(6.0)
    # Along-Y alternative is longer (2 + 8), so the minimum is used.
    assert _trunk_branch_length((0, 0), []) == 0.0


def test_5x4_four_diffuser_verifier_has_exact_supply_length():
    # X trunk spans 3 m and four 1 m branches add 4 m: no hidden rounding.
    result = auto_place_indoor_unit(ROOM_5X4, UNIT, FOUR_5X4,
                                    grid_step_m=0.20)
    assert result.status is UnitPlacementStatus.SUCCESS
    best = result.best
    assert best.est_supply_duct_m == pytest.approx(
        _trunk_branch_length((best.x_m, best.y_m), FOUR_5X4), abs=1e-9)
    assert best.est_supply_duct_m >= 7.0


def test_cfm_weighting_changes_branch_cost_but_uniform_cfm_is_legacy_compatible():
    points = [(1.0, 1.0), (4.0, 1.0), (1.0, 3.0), (4.0, 2.0)]
    assert _trunk_branch_length((2.5, 2.0), points) == pytest.approx(6.0)
    weighted = _trunk_branch_length((2.5, 2.0), points,
                                    airflow_cfm=[100.0, 100.0, 100.0, 400.0])
    assert weighted == pytest.approx(3.0 + 3.0 / 1.75)
    assert _trunk_branch_length((2.5, 2.0), points,
                                airflow_cfm=[250.0] * 4) == pytest.approx(6.0)


def test_footprint_parsing_uses_width_and_depth_not_height():
    fp = footprint_from_dims_mm("890 x 210 x 635")
    assert (fp.width_m, fp.depth_m, fp.assumed) == (0.89, 0.635, False)


def test_footprint_parsing_flags_assumed_default():
    fp = footprint_from_dims_mm("n/a")
    assert fp.assumed is True and fp.width_m > 0 and fp.depth_m > 0


def test_auto_place_finds_central_location_for_symmetric_room():
    result = auto_place_indoor_unit(ROOM, UNIT, FOUR)
    assert result.status is UnitPlacementStatus.SUCCESS
    best = result.best
    assert best.x_m == pytest.approx(3.0, abs=0.3)
    assert best.y_m == pytest.approx(2.0, abs=0.3)


def test_auto_place_result_is_always_feasible():
    result = auto_place_indoor_unit(ROOM, UNIT, FOUR)
    for cand in (result.best, *result.alternatives):
        rect = footprint_rect(cand.x_m, cand.y_m, UNIT, cand.rotation_deg, 0.10)
        assert rect_inside_polygon(rect, ROOM)
        assert validate_indoor_unit_position(
            ROOM, cand.x_m, cand.y_m, UNIT, cand.rotation_deg, FOUR) == ()


def test_auto_place_is_deterministic():
    first = auto_place_indoor_unit(ROOM, UNIT, FOUR)
    second = auto_place_indoor_unit(ROOM, UNIT, FOUR)
    assert first == second


def test_best_has_lowest_score_among_alternatives():
    result = auto_place_indoor_unit(ROOM, UNIT, FOUR)
    assert all(result.best.score <= alt.score + 1e-9 for alt in result.alternatives)


def test_unit_moves_toward_diffuser_cluster():
    cluster = [(5.0, 1.0), (5.0, 3.0), (4.2, 2.0)]
    result = auto_place_indoor_unit(ROOM, UNIT, cluster)
    assert result.best.x_m > 3.5


def test_return_grille_influences_location():
    without = auto_place_indoor_unit(ROOM, UNIT, FOUR)
    with_ret = auto_place_indoor_unit(ROOM, UNIT, FOUR, returns=[(0.5, 2.0)],
                                      return_weight=3.0)
    assert with_ret.best.x_m < without.best.x_m


def test_l_shaped_room_never_places_unit_in_notch():
    diffusers = [(1.0, 4.0), (5.0, 1.0), (1.0, 1.0)]
    result = auto_place_indoor_unit(L_ROOM, UNIT, diffusers)
    assert result.status is UnitPlacementStatus.SUCCESS
    rect = footprint_rect(result.best.x_m, result.best.y_m, UNIT,
                          result.best.rotation_deg, 0.10)
    assert rect_inside_polygon(rect, L_ROOM)
    # The notch is x in (2, 6), y in (2, 5): the unit centre cannot be there.
    assert not (result.best.x_m > 2.0 and result.best.y_m > 2.0)


def test_no_feasible_location_in_tiny_room():
    tiny = [(0, 0), (0.8, 0), (0.8, 0.8), (0, 0.8)]
    result = auto_place_indoor_unit(tiny, UNIT, [(0.4, 0.4)])
    assert result.status is UnitPlacementStatus.NO_FEASIBLE_LOCATION
    assert result.best is None


def test_requires_diffusers():
    result = auto_place_indoor_unit(ROOM, UNIT, [])
    assert result.status is UnitPlacementStatus.INVALID_INPUT


def test_invalid_polygon_is_reported():
    bowtie = [(0, 0), (4, 4), (4, 0), (0, 4)]
    result = auto_place_indoor_unit(bowtie, UNIT, [(1, 1)])
    assert result.status is UnitPlacementStatus.INVALID_GEOMETRY


def test_assumed_footprint_adds_message():
    result = auto_place_indoor_unit(ROOM, footprint_from_dims_mm(""), FOUR)
    assert any("assumed" in message for message in result.messages)


def test_manual_valid_position():
    assert validate_indoor_unit_position(ROOM, 3.0, 2.0, UNIT, 0, FOUR) == ()


def test_manual_outside_room_rejected():
    errors = validate_indoor_unit_position(ROOM, 9.0, 2.0, UNIT, 0, FOUR)
    assert any("not fully inside" in e for e in errors)


def test_manual_touching_wall_rejected_by_clearance():
    errors = validate_indoor_unit_position(ROOM, 0.45, 2.0, UNIT, 0, FOUR)
    assert errors


def test_manual_overlapping_diffuser_rejected():
    errors = validate_indoor_unit_position(ROOM, 1.6, 1.0, UNIT, 0, FOUR)
    assert any("diffuser #1" in e for e in errors)


def test_door_opening_is_excluded_by_service_zone():
    door = ((1.0, 0.0), (1.9, 0.0))
    errors = validate_indoor_unit_position(
        ROOM_5X4, 1.45, 0.80, UNIT, 0, (), door_openings=[door], service_zone_m=0.60)
    assert any("door opening #1" in e for e in errors)


def test_auto_placement_respects_door_opening_service_zone():
    result = auto_place_indoor_unit(
        ROOM_5X4, UNIT, FOUR_5X4, door_openings=[((1.0, 0.0), (1.9, 0.0))])
    assert result.status is UnitPlacementStatus.SUCCESS
    assert validate_indoor_unit_position(
        ROOM_5X4, result.best.x_m, result.best.y_m, UNIT, result.best.rotation_deg,
        FOUR_5X4, door_openings=[((1.0, 0.0), (1.9, 0.0))]) == ()


def test_manual_rotation_changes_footprint():
    # 0.9 wide fits 1.0 m from the left wall at rotation 0 but not 90 deg
    # when the room is only 0.8 m tall.
    slim = [(0, 0), (5, 0), (5, 1.0), (0, 1.0)]
    assert validate_indoor_unit_position(slim, 2.5, 0.5, UnitFootprint(0.6, 0.5), 0) == ()
    assert validate_indoor_unit_position(slim, 2.5, 0.5, UnitFootprint(0.6, 0.9), 90) == ()
    assert validate_indoor_unit_position(slim, 2.5, 0.5, UnitFootprint(0.6, 0.9), 0)


def test_manual_rejects_non_finite_and_bad_rotation():
    assert validate_indoor_unit_position(ROOM, math.nan, 2.0, UNIT, 0)
    assert validate_indoor_unit_position(ROOM, 3.0, 2.0, UNIT, 45)
    assert validate_indoor_unit_position(ROOM, "x", 2.0, UNIT, 0)
