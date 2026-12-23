import math
import os

import pytest

from diffuser_calculator import (
    RoomLayout,
    diffuser_face_half_extent_m,
    ft_to_m,
    get_catalog,
    orient_supply_diffusers,
    place_diffusers_in_geometry,
    place_return_diffusers,
    rank_options,
    ray_distance_to_walls,
    return_face_half_extent_m,
    select_return_diffusers,
)
from room_geometry import RoomGeometry
from room_designer import return_placement_status


def _rect(w, l, h=2.8):
    return RoomGeometry.from_vertices([(0, 0), (w, 0), (w, l), (0, l)], h)


def _select(geometry, cfm, type_label, application="office_priv"):
    room = RoomLayout.from_geometry(geometry)
    sel = rank_options(cfm, application=application,
                       catalog=get_catalog(type_label), room=room, top=1)[0]
    placement = place_diffusers_in_geometry(
        geometry, sel.qty, 0.30, 0.60, ft_to_m(sel.throw_t50_ft),
        diffuser_face_half_extent_m(sel))
    assert placement.success
    return sel, placement.positions_m


def test_automatic_return_selection_fails_closed_without_verified_ak_cfm():
    with pytest.raises(ValueError, match="No return CCD selection"):
        select_return_diffusers(995, "conference", floor_area_ft2=700)


def test_returns_are_spread_away_from_supply_and_walls():
    geometry = _rect(10.2, 6.6)
    sel, supply = _select(geometry, 995, "Square 4-way", "conference")
    with pytest.raises(ValueError, match="No return CCD selection"):
        select_return_diffusers(
            995, "conference",
            floor_area_ft2=RoomLayout.from_geometry(geometry).floor_area_ft2)
    ret = type("ManualReturnSpec", (), {"quantity": 2, "size_in": 12})()
    face = return_face_half_extent_m(ret.size_in)
    result = place_return_diffusers(
        geometry, ret.quantity, supply, face_half_extent_m=face,
        supply_throw_t50_m=ft_to_m(sel.throw_t50_ft))
    assert result.success and len(result.positions_m) == ret.quantity == 2
    for point in result.positions_m:
        assert geometry.contains_point(*point)
        assert geometry.distance_to_walls(*point) >= 0.30 + face - 1e-6
    nearest_supply = min(math.dist(r, s) for r in result.positions_m
                         for s in supply)
    assert nearest_supply == pytest.approx(result.min_supply_distance_m)
    assert nearest_supply > ft_to_m(sel.throw_t50_ft)
    assert math.dist(*result.positions_m) > 3.0
    assert result.warnings == []


def test_return_inside_supply_throw_is_warned():
    geometry = _rect(3.0, 3.0)
    result = place_return_diffusers(
        geometry, 1, [(1.5, 1.5)], supply_throw_t50_m=5.0)
    assert result.success
    assert "short-circuit" in result.warnings[0]


def test_return_placement_reports_shortfall():
    geometry = _rect(1.2, 1.2)
    result = place_return_diffusers(geometry, 4, [(0.6, 0.6)])
    assert not result.success
    assert "returns fit" in result.errors[0]


@pytest.mark.parametrize(
    ("expected", "placed", "status", "warning_part"),
    [
        (1, 1, "matched", None),
        (1, 0, "review", "1 selected, 0 placed"),
        (1, 2, "review", "1 selected, 2 placed"),
    ],
)
def test_return_placement_status_compares_selected_and_placed_counts(
        expected, placed, status, warning_part):
    result = return_placement_status(expected, placed)
    assert result["status"] == status
    if warning_part:
        assert warning_part in result["warning"]
    else:
        assert result["warning"] is None


@pytest.mark.parametrize(
    ("expected", "placed", "warning_part"),
    [
        (None, 0, "could not be verified"),
        (1, None, "could not be verified"),
        (-1, 0, "cannot be negative"),
        (1, -1, "cannot be negative"),
    ],
)
def test_return_placement_status_rejects_invalid_or_negative_counts(
        expected, placed, warning_part):
    result = return_placement_status(expected, placed)
    assert result["status"] == "review"
    assert warning_part in result["warning"]


def test_ray_distance_to_walls_in_l_shape():
    geometry = RoomGeometry.from_vertices(
        [(0, 0), (6, 0), (6, 3), (3, 3), (3, 6), (0, 6)], 2.8)
    assert ray_distance_to_walls(geometry, 1.0, 1.0, 0) == pytest.approx(5.0)
    assert ray_distance_to_walls(geometry, 4.0, 1.0, 90) == pytest.approx(2.0)
    assert ray_distance_to_walls(geometry, 1.0, 1.0, 180) == pytest.approx(1.0)


def test_four_way_near_wall_becomes_three_way_blanked_toward_wall():
    geometry = _rect(10.0, 6.0)
    sel, _ = _select(geometry, 995, "Square 4-way", "conference")
    t50 = ft_to_m(sel.throw_t50_ft)
    near_wall = (5.0, 0.30 + 0.5 * t50 / 1.2)
    centre = (5.0, 3.0)
    first, second = orient_supply_diffusers(geometry, [near_wall, centre], sel)
    assert first.pattern == "3-way"
    assert first.blank_side_deg == 270
    assert first.model.startswith("3SCD-")
    assert 270 not in first.wall_ratios
    assert "changed to 3SCD" in first.warnings[0]
    assert second.pattern == "4-way" and second.blank_side_deg is None


def test_three_way_selection_blanks_nearest_wall():
    geometry = _rect(10.0, 6.0)
    sel, _ = _select(geometry, 995, "Square 3-way", "conference")
    (orient,) = orient_supply_diffusers(geometry, [(1.0, 3.0)], sel)
    assert orient.pattern == "3-way"
    assert orient.blank_side_deg == 180


def test_round_diffuser_only_warns():
    geometry = _rect(10.0, 6.0)
    sel, _ = _select(geometry, 995, "Circular", "conference")
    (orient,) = orient_supply_diffusers(geometry, [(5.0, 0.4)], sel)
    assert orient.pattern == "round" and orient.blank_side_deg is None
    assert "3SCD" in orient.warnings[0]


@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _room_dict(w, l, h=2.8):
    return {
        "name": "R", "height": h, "wall_thickness": 0.2, "openings": [],
        "diffusers": [],
        "walls": [{"length": w, "angle": 0.0}, {"length": l, "angle": 90.0},
                  {"length": w, "angle": 180.0}, {"length": l, "angle": 270.0}],
    }


def test_room_designer_places_returns_and_patterns(qapp):
    from room_designer import Room, RoomDesignerDialog

    catalog = get_catalog("Square 4-way")

    def supply(room_layout):
        return rank_options(995, application="conference", catalog=catalog,
                            room=room_layout, top=1)[0]

    def returns(room_layout):
        return select_return_diffusers(
            995, "conference", floor_area_ft2=room_layout.floor_area_ft2)

    dlg = RoomDesignerDialog(
        room_data=_room_dict(10.2, 6.6), system_cfm=995,
        n_target_provider=supply, return_spec_provider=returns)
    try:
        dlg.auto_distribute_diffusers()
        assert len(dlg.room.diffusers) == 2
        assert dlg.room.returns == []
        assert any("Return diffuser specification could not be recalculated" in warning
                   for warning in dlg.return_warnings)
        assert all(d.pattern in ("4-way", "3-way") for d in dlg.room.diffusers)
        data = dlg.get_result_data()
        assert data["returns"] == []
        restored = Room.from_dict(data["room_dict"])
        assert restored.returns == []
        assert [d.pattern for d in restored.diffusers] == [
            d.pattern for d in dlg.room.diffusers]
    finally:
        dlg.done(0)


@pytest.mark.parametrize(("max_area", "min_area", "expected"), [
    (400.0, 60.0, 2), (200.0, 60.0, 4), (100.0, 200.0, 3)])
def test_auto_distribute_fallback_uses_area_limits(
        qapp, max_area, min_area, expected):
    from room_designer import RoomDesignerDialog

    dlg = RoomDesignerDialog(
        room_data=_room_dict(10.2, 6.6),
        max_area_per_diffuser_ft2=max_area,
        min_area_per_diffuser_ft2=min_area)
    try:
        assert dlg._area_based_diffuser_count() == expected
    finally:
        dlg.done(0)


def test_cad_records_keep_supply_orientation(qapp):
    from main import _cad_diffuser_records

    room = {"diffusers": [
        {"id": "a", "tag": "D1", "x_m": 1.0, "y_m": 1.0,
         "pattern": "3-way", "blank_side_deg": 270},
    ]}
    kept, new = _cad_diffuser_records(room, [(1.0, 1.0), (4.0, 2.0)], 2.0)
    assert (kept["id"], kept["pattern"], kept["blank_side_deg"]) == (
        "a", "3-way", 270)
    assert new["pattern"] == "" and new["blank_side_deg"] is None


def test_non_50fpm_throw_distance_is_preserved_without_t50_label():
    geometry = _rect(8.0, 6.0)
    result = place_diffusers_in_geometry(
        geometry, 2, min_wall_clearance_m=0.30, min_spacing_m=0.60,
        throw_m=1.62, throw_target_velocity_fpm=49.2125984,
        face_half_extent_m=0.10,
    )
    assert result.success
    assert result.throw_m == pytest.approx(1.62)
    assert result.throw_target_velocity_fpm == pytest.approx(49.2125984)
    assert result.throw_t50_m is None


def test_return_short_circuit_warning_uses_exact_supply_terminal_velocity():
    geometry = _rect(3.0, 3.0)
    result = place_return_diffusers(
        geometry, 1, [(1.5, 1.5)],
        supply_throw_m=5.0,
        supply_throw_target_velocity_fpm=49.2125984,
    )
    assert result.success
    assert "49.21 fpm throw distance" in result.warnings[0]
    assert "T50" not in result.warnings[0]


def test_rectangular_nominal_diffuser_size_preserves_width_and_height():
    from diffuser_calculator import diffuser_face_half_extent_m, diffuser_nominal_dimensions_m

    spec = type("RectangularSpec", (), {
        "size_label": "12 x 6 in", "kind": "square",
    })()
    width_m, height_m = diffuser_nominal_dimensions_m(spec)
    assert width_m == pytest.approx(0.3048)
    assert height_m == pytest.approx(0.1524)
    assert diffuser_face_half_extent_m(spec) == pytest.approx(
        math.hypot(width_m / 2.0, height_m / 2.0)
    )


def test_metric_nominal_diffuser_size_uses_millimetres_not_inches():
    from diffuser_calculator import diffuser_nominal_dimensions_m

    spec = type("MetricSpec", (), {
        "size_label": "150 x 100 mm", "kind": "square",
    })()
    assert diffuser_nominal_dimensions_m(spec) == pytest.approx((0.15, 0.10))
