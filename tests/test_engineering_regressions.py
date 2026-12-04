import math

import pytest

from diffuser_calculator import (
    RoomLayout,
    _t50_l_ratios,
    calculate_supply_delta_t,
    evaluate_layout,
    jet_collision_warnings,
    performance,
    rules_load_w_m2,
    rules_tl_band,
    rules_tl_band_details,
    listener_distance_correction_db,
    get_catalog,
)
from placement_engine import validate_polygon, verify_placement
from room_geometry import RoomGeometry


def test_sensible_load_delta_t_uses_documented_factor_and_rejects_invalid_inputs():
    assert calculate_supply_delta_t(10_800, 1_000) == pytest.approx(10.0)
    assert calculate_supply_delta_t(0, 1_000) is None
    assert calculate_supply_delta_t(10_800, 0) is None
    assert calculate_supply_delta_t(math.nan, 1_000) is None
    assert calculate_supply_delta_t(10_800, math.inf) is None


def test_total_load_is_not_accepted_as_sensible_load():
    room = RoomLayout(20, 20, room_h_ft=10)
    with pytest.raises(ValueError, match="total_load_btuh"):
        evaluate_layout(
            1_000,
            positions_ft=[(5, 5)],
            room=room,
            total_load_btuh=12_000,
        )


@pytest.mark.parametrize(
    ("load", "expected"),
    [
        (None, (0.7, 1.2)),
        (60, (0.7, 1.3)),
        (125, (0.5, 1.5)),
        (190, (0.7, 1.2)),
        (250, (0.7, 1.3)),
        (59.99, (0.7, 1.2)),
        (250.01, (0.7, 1.2)),
        (92.5, (0.6, 1.4)),
    ],
)
def test_t50_l_bands_use_only_documented_rows_and_fallback(load, expected):
    assert rules_tl_band(load) == expected


def test_load_normalization_rejects_missing_or_nonpositive_area():
    assert rules_load_w_m2(10_000, 100) == pytest.approx(
        10_000 / 100 * 0.29307107 * 10.7639104
    )
    assert rules_load_w_m2(None, 100) is None
    assert rules_load_w_m2(10_000, 0) is None
    assert rules_load_w_m2(-1, 100) is None


def test_catalog_performance_interpolates_and_marks_out_of_range():
    from diffuser_calculator import get_catalog

    diffuser = next(d for d in get_catalog("ccd") if d.neck_dia_inch == 10)
    midpoint = (diffuser.v[0] + diffuser.v[1]) / 2
    p = performance(diffuser, midpoint * diffuser.neck_area_ft2)
    assert p.in_range
    assert p.pt == pytest.approx((diffuser.pt[0] + diffuser.pt[1]) / 2)

    outside = performance(diffuser, diffuser.v[-1] * diffuser.neck_area_ft2 * 1.1)
    assert not outside.in_range


def test_actual_layout_uses_positions_not_default_grid_for_characteristic_length():
    polygon = [(0, 0), (20, 0), (20, 10), (0, 10)]
    positions = [(2, 5), (18, 5)]
    r_hi, r_lo, ok, characteristic = _t50_l_ratios(
        10, 10, (0.7, 1.2), positions=positions, polygon=polygon
    )
    assert characteristic == pytest.approx(2.0)
    assert r_hi == pytest.approx(5.0)
    assert r_lo == pytest.approx(1.25)
    assert not ok


def test_polygon_and_placement_reject_invalid_outside_clearance_and_spacing_cases():
    valid = [(0, 0), (10, 0), (10, 10), (0, 10)]
    assert validate_polygon(valid)[0]
    assert not validate_polygon([(0, 0), (2, 2), (0, 2), (2, 0)])[0]

    outside = verify_placement(valid, [(11, 5)], wall_clearance_m=0.3)
    assert not outside.valid
    assert outside.diagnostics["reason"] == "point_outside_polygon"

    too_close_to_wall = verify_placement(valid, [(0.1, 5)], wall_clearance_m=0.3)
    assert not too_close_to_wall.valid
    assert too_close_to_wall.diagnostics["reason"] == "wall_clearance_violation"

    too_close = verify_placement(
        valid, [(5, 5), (5.2, 5)], wall_clearance_m=0.3, min_spacing_m=0.6
    )
    assert not too_close.valid
    assert too_close.diagnostics["reason"] == "spacing_violation"


def test_geometry_path_rejects_positions_outside_room_polygon():
    geometry = RoomGeometry.from_vertices([(0, 0), (5, 0), (5, 5), (0, 5)], 3)
    room = RoomLayout.from_geometry(geometry)
    with pytest.raises(ValueError, match="outside room polygon"):
        evaluate_layout(500, positions_ft=[(100, 100)], room=room)


def test_selection_keeps_catalog_total_pressure_separate_and_checks_limit():
    from diffuser_calculator import get_catalog

    room = RoomLayout(20, 20, room_h_ft=10)
    model = next(d for d in get_catalog("ccd") if d.neck_dia_inch == 10)
    selected, _ = evaluate_layout(
        500,
        positions_ft=[(10, 10)],
        room=room,
        catalog=[model],
        max_dp_inwg=0.0,
    )
    assert not selected.pressure_ok
    assert any(warning.startswith("ΔP ") for warning in selected.warnings)
    assert selected.rationale["pressure_basis"].startswith(
        "catalog total-pressure loss"
    )


def test_selection_checks_catalog_nc_limit_without_claiming_room_acoustic_compliance():
    from diffuser_calculator import get_catalog

    room = RoomLayout(20, 20, room_h_ft=10)
    model = next(d for d in get_catalog("ccd") if d.neck_dia_inch == 10)
    selected, _ = evaluate_layout(
        165,
        positions_ft=[(10, 10)],
        room=room,
        catalog=[model],
        max_nc=19,
    )
    assert any(warning.startswith("Noise NC ") for warning in selected.warnings)
    assert selected.rationale["noise_compliant"] is False
    assert selected.rationale["acoustic_verification_status"].startswith(
        "Acoustic screening"
    )


def test_jet_collision_screen_flags_envelope_overlap_only():
    warnings = jet_collision_warnings([(0, 0), (9, 0)], [5, 5])
    assert len(warnings) == 1
    assert warnings[0].startswith("Potential jet interaction between diffusers 1 and 2")
    assert "occupied-zone velocity are not verified" in warnings[0]


def test_jet_collision_screen_does_not_warn_when_envelopes_do_not_overlap():
    assert jet_collision_warnings([(0, 0), (10, 0)], [5, 5]) == []


def test_jet_collision_screen_rejects_mismatched_or_invalid_inputs():
    with pytest.raises(ValueError, match="equal lengths"):
        jet_collision_warnings([(0, 0)], [1, 1])
    with pytest.raises(ValueError, match="finite 2D"):
        jet_collision_warnings([(0, math.nan)], [1])
    with pytest.raises(ValueError, match="non-negative"):
        jet_collision_warnings([(0, 0)], [-1])


def test_evaluate_layout_surfaces_jet_collision_as_noncompliance_warning_only():
    room = RoomLayout(20, 10, room_h_ft=10)
    selected, _ = evaluate_layout(
        500,
        positions_ft=[(5, 5), (9, 5)],
        room=room,
    )
    assert any(
        warning.startswith("Potential jet interaction")
        for warning in selected.warnings
    )
    assert selected.rationale["jet_collision_screening"].startswith(
        "Potential overlap flagged"
    )
    assert "R-JET-COLLISION" in selected.rationale["violated_rules"]
    assert "occupied-zone velocity" not in selected.rationale["summary"]


def test_missing_sensible_load_does_not_invent_supply_delta_t():
    room = RoomLayout(20, 20, room_h_ft=10)
    selected, _ = evaluate_layout(500, positions_ft=[(10, 10)], room=room)
    assert selected.delta_t_f is None


def test_selection_exposes_screening_and_unresolved_rule_statuses():
    geometry = RoomGeometry.from_vertices([(0, 0), (6, 0), (6, 5), (0, 5)], 3)
    room = RoomLayout.from_geometry(geometry)
    selected, _ = evaluate_layout(
        1_000,
        positions_ft=[(3, 2.5)],
        room=room,
        sensible_load_btuh=8_000,
    )
    rationale = selected.rationale
    assert rationale["verification_status"] == (
        "ASHRAE-aligned screening; ADPI not verified"
    )
    assert rationale["adpi_verified"] is False
    assert rationale["pressure_basis"] == (
        "catalog total-pressure loss; system losses not included"
    )
    assert rationale["acoustic_verification_status"] == (
        "Acoustic screening; catalog NC basis unresolved"
    )
    assert "R-JET-COLLISION" in rationale["unresolved_or_unimplemented_rules"]
    assert "R-HEATING-OVERHEAD" in rationale["unresolved_or_unimplemented_rules"]
    assert "R-VAV" in rationale["unresolved_or_unimplemented_rules"]
    assert rationale["terminal_velocity_status"] == "unresolved"


def test_tl_band_metadata_distinguishes_direct_interpolated_and_fallback():
    assert rules_tl_band_details(60)["status"] == "direct"
    mid = rules_tl_band_details(92.5)
    assert mid["status"] == "interpolated"
    assert mid["band"][0] < mid["band"][1]
    assert rules_tl_band_details(None)["source"] == "documented_fallback"


def test_supported_ceiling_diffusers_do_not_add_occupied_zone_drop():
    from diffuser_calculator import rules_drop_to_occupied_zone_ft
    assert rules_drop_to_occupied_zone_ft(12, "round") == 0
    assert rules_drop_to_occupied_zone_ft(12, "square") == 0
    assert rules_drop_to_occupied_zone_ft(12, "square3") == 0
    assert rules_drop_to_occupied_zone_ft(12, "light_troffer") == 6


@pytest.mark.parametrize(
    ("distance", "correction", "status"),
    [(None, 0.0, "not_specified"), (20, -3.0, "applied_20_ft"),
     (30, -7.0, "applied_30_ft"), (25, 0.0, "unsupported_distance_no_correction")],
)
def test_listener_distance_correction_is_explicit(distance, correction, status):
    assert listener_distance_correction_db(distance) == (correction, status)


def test_invalid_listener_distance_is_rejected():
    with pytest.raises(ValueError, match="finite and greater than zero"):
        listener_distance_correction_db(0)


def test_geometry_tolerance_preserves_area_perimeter_and_rejects_bad_boundaries():
    rectangular = RoomGeometry.from_vertices(
        [(0, 0), (10, 0), (10, 5), (0, 5)], 3)
    assert rectangular.is_valid
    assert rectangular.area_m2 == pytest.approx(50)
    assert rectangular.perimeter_m == pytest.approx(30)

    irregular = RoomGeometry.from_vertices(
        [(0, 0), (6, 0), (6, 2), (3, 5), (0, 2)], 3)
    assert irregular.is_valid
    assert irregular.area_m2 == pytest.approx(21)
    assert irregular.perimeter_m == pytest.approx(6 + 2 + 2 * math.sqrt(18) + 2)

    nearly_closed = RoomGeometry.from_vertices(
        [(0, 0), (4, 0), (4, 4), (0, 4), (1e-5, -1e-5)], 3)
    assert nearly_closed.is_valid
    assert nearly_closed.closure_gap_m == pytest.approx(math.sqrt(2e-10))

    duplicate = RoomGeometry.from_vertices(
        [(0, 0), (4, 0), (4, 0), (4, 4), (0, 4)], 3)
    assert duplicate.is_valid
    assert len(duplicate.vertices) == 4

    open_boundary = RoomGeometry.from_vertices(
        [(0, 0), (4, 0), (4, 4)], 3, closed=False)
    assert not open_boundary.is_valid
    assert any("open" in error.lower() for error in open_boundary.validate())

    degenerate = RoomGeometry.from_vertices([(0, 0), (1, 0), (2, 0)], 3)
    assert not degenerate.is_valid
    assert any("positive area" in error for error in degenerate.validate())

    self_crossing = RoomGeometry.from_vertices(
        [(0, 0), (4, 4), (0, 4), (4, 0)], 3)
    assert not self_crossing.is_valid
    assert any("self-intersects" in error for error in self_crossing.validate())


def test_supported_diffuser_characteristic_length_excludes_unsupported_drop():
    room = RoomLayout(20, 10, room_h_ft=12)
    positions = [(8, 5), (12, 5)]
    for kind in ("round", "square", "square3"):
        model = get_catalog(kind)[0]
        selected, _ = evaluate_layout(
            500, positions_ft=positions, room=room, catalog=[model])
        assert selected.char_L_ft == pytest.approx(2.0)


def test_listener_distance_changes_evaluated_nc_not_catalog_nc_or_room_attenuation():
    room = RoomLayout(20, 20, room_h_ft=10)
    model = next(d for d in get_catalog("ccd") if d.neck_dia_inch == 10)
    baseline, _ = evaluate_layout(
        165, positions_ft=[(10, 10)], room=room, catalog=[model])
    corrected, _ = evaluate_layout(
        165, positions_ft=[(10, 10)], room=room, catalog=[model],
        listener_distance_ft=20)
    assert baseline.nc_estimated == corrected.rationale["catalog_nc"]
    assert corrected.nc_estimated == pytest.approx(baseline.nc_estimated - 3)
    assert corrected.rationale["listener_distance_correction_db"] == -3
    assert corrected.rationale["room_nc_limit"] == corrected.max_nc_limit
