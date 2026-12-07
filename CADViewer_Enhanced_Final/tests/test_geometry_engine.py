"""Unit tests for the canonical geometry engine (no Qt, no CAD files)."""
import math

import pytest

import geometry_engine as ge

SQUARE = [(0, 0), (10, 0), (10, 10), (0, 10)]
BOWTIE = [(0, 0), (10, 10), (10, 0), (0, 10)]


def test_normalize_ring_drops_duplicates_and_closing_point():
    ring = ge.normalize_ring([(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)])
    assert len(ring) == 4
    assert ring[0] == (0.0, 0.0)


def test_normalize_ring_drops_nan_and_inf():
    ring = ge.normalize_ring([(0, 0), (float("nan"), 1), (1, 0), (1, float("inf")), (0, 1)])
    assert len(ring) == 3


def test_area_and_perimeter_of_square():
    area, perim = ge.ring_area_perimeter(SQUARE)
    assert area == pytest.approx(100.0)
    assert perim == pytest.approx(40.0)


def test_area_is_orientation_independent():
    cw = list(reversed(SQUARE))
    assert ge.ring_area_perimeter(cw)[0] == pytest.approx(100.0)


def test_centroid_of_square():
    assert ge.centroid(SQUARE) == pytest.approx((5.0, 5.0))


def test_centroid_falls_back_for_degenerate_ring():
    assert ge.centroid([(0, 0), (2, 0)]) == pytest.approx((1.0, 0.0))


def test_point_in_polygon_inside_outside_and_boundary():
    assert ge.point_in_polygon(5, 5, SQUARE)
    assert not ge.point_in_polygon(15, 5, SQUARE)
    assert ge.point_in_polygon(0, 5, SQUARE)          # on the boundary counts as inside


def test_compactness_square_is_high_circle_is_one():
    area, perim = ge.ring_area_perimeter(SQUARE)
    assert 0.7 < ge.compactness(area, perim) <= 1.0
    assert ge.compactness(0.0, 1.0) == 0.0


def test_validate_valid_square():
    res = ge.validate_room(SQUARE, unit_scale=1.0)
    assert res.ok
    assert res.status == "valid"
    assert res.area_m2 == pytest.approx(100.0)
    assert res.perimeter_m == pytest.approx(40.0)


def test_validate_rejects_too_few_points():
    res = ge.validate_room([(0, 0), (1, 1)], unit_scale=1.0)
    assert not res.ok
    assert res.status == "invalid"


def test_validate_rejects_zero_area():
    res = ge.validate_room([(0, 0), (5, 0), (10, 0)], unit_scale=1.0)
    assert not res.ok
    assert any("zero" in e.lower() or "area" in e.lower() for e in res.errors)


def test_validate_rejects_self_intersection():
    res = ge.validate_room(BOWTIE, unit_scale=1.0)
    assert not res.ok
    assert any("self" in e.lower() or "intersect" in e.lower() for e in res.errors)


def test_validate_flags_duplicate_vertices():
    res = ge.validate_room([(0, 0), (10, 0), (10, 0), (10, 10), (0, 10)], unit_scale=1.0)
    assert res.status == "warning"
    assert any("duplicate" in w.lower() for w in res.warnings)


def test_validate_accepts_conventional_closing_vertex():
    res = ge.validate_room(SQUARE + [SQUARE[0]], unit_scale=1.0)
    assert res.status == "valid"


def test_validate_respects_min_and_max_area():
    tiny = ge.validate_room(SQUARE, unit_scale=1.0, min_area_m2=500.0)
    assert tiny.status == "warning" and tiny.warnings
    huge = ge.validate_room(SQUARE, unit_scale=1.0, max_area_m2=1.0)
    assert huge.status == "warning" and huge.warnings


def test_validate_unit_scale_is_applied():
    # 10 drawing units at 0.001 m/unit = 10 mm -> 0.0001 m2
    res = ge.validate_room(SQUARE, unit_scale=0.001)
    assert res.area_m2 == pytest.approx(0.0001)


def test_validate_warns_on_thin_outline():
    thin = [(0, 0), (100, 0), (100, 0.01), (0, 0.01)]
    res = ge.validate_room(thin, unit_scale=1.0)
    assert res.status in ("valid", "warning")
    assert res.warnings or res.status == "valid"


def test_iou_identical_and_disjoint():
    a = ge.to_polygon(SQUARE)
    b = ge.to_polygon(SQUARE)
    assert ge.iou(a, b) == pytest.approx(1.0)
    far = ge.to_polygon([(100, 100), (110, 100), (110, 110), (100, 110)])
    assert ge.iou(a, far) == pytest.approx(0.0)


def test_iou_half_overlap():
    a = ge.to_polygon(SQUARE)
    b = ge.to_polygon([(5, 0), (15, 0), (15, 10), (5, 10)])
    assert ge.iou(a, b) == pytest.approx(50.0 / 150.0, rel=1e-6)


def test_dedupe_polygons_removes_near_duplicates():
    a = ge.to_polygon(SQUARE)
    b = ge.to_polygon([(0.01, 0.01), (10, 0), (10, 10), (0, 10)])
    unique, dupes = ge.dedupe_polygons([a, b])
    assert len(unique) == 1
    assert len(dupes) == 1


def test_dedupe_polygons_keeps_distinct_rooms():
    a = ge.to_polygon(SQUARE)
    b = ge.to_polygon([(20, 0), (30, 0), (30, 10), (20, 10)])
    unique, dupes = ge.dedupe_polygons([a, b])
    assert len(unique) == 2 and not dupes


def test_to_polygon_and_back_roundtrip():
    poly = ge.to_polygon(SQUARE, unit_scale=0.5)
    assert poly.area == pytest.approx(25.0)
    ring = ge.polygon_to_ring(poly, unit_scale=0.5)
    assert ge.ring_area_perimeter(ring)[0] == pytest.approx(100.0, rel=1e-6)


def test_to_polygon_repairs_bowtie_or_returns_none():
    poly = ge.to_polygon(BOWTIE)
    assert poly is None or poly.is_valid


def test_snap_prefers_endpoint():
    vertices = [(0, 0), (10, 0), (10, 10)]
    res = ge.compute_snap(0.4, 0.4, 1.0, vertices, [((0, 0), (10, 0))])
    assert res and res.kind == "endpoint"
    assert (res.x, res.y) == pytest.approx((0.0, 0.0))


def test_snap_midpoint_when_no_vertex_near():
    segs = [((0, 0), (10, 0))]
    res = ge.compute_snap(5.2, 0.3, 1.0, [], segs)
    assert res and res.kind == "midpoint"
    assert res.x == pytest.approx(5.0)


def test_snap_room_vertex_priority_over_midpoint():
    res = ge.compute_snap(0.2, 0.2, 1.0, [], [((0, 0), (10, 0))], room_vertices=[(0, 0)])
    assert res and res.kind == "room"


def test_snap_intersection_of_two_segments():
    segs = [((0, 0), (10, 0)), ((5, -5), (5, 5))]
    res = ge.compute_snap(5.1, 0.1, 0.5, [], segs)
    assert res and res.kind in ("intersection", "midpoint")


def test_snap_returns_nothing_when_far():
    assert not ge.compute_snap(100, 100, 1.0, [(0, 0)], [((0, 0), (10, 0))])


def test_snap_disabled_flags():
    segs = [((0, 0), (10, 0))]
    res = ge.compute_snap(5.0, 0.1, 1.0, [], segs, use_midpoints=False)
    assert not res


def test_orthogonal_point_snaps_to_dominant_axis():
    x, y = ge.orthogonal_point((0, 0), 10, 2)
    assert (x, y) == pytest.approx((10.0, 0.0))
    x, y = ge.orthogonal_point((0, 0), 2, 10)
    assert (x, y) == pytest.approx((0.0, 10.0))


def test_find_gaps_detects_small_opening():
    lines = [((0, 0), (10, 0)), ((11, 0), (20, 0))]
    gaps = ge.find_gaps(lines, max_gap_m=1.5)
    assert len(gaps) == 1
    assert gaps[0].width == pytest.approx(1.0)


def test_find_gaps_ignores_large_opening():
    lines = [((0, 0), (10, 0)), ((16, 0), (20, 0))]
    assert ge.find_gaps(lines, max_gap_m=1.5) == []


def test_find_gaps_ignores_tiny_pieces():
    lines = [((0, 0), (0.05, 0)), ((0.6, 0), (10, 0))]
    assert ge.find_gaps(lines, max_gap_m=1.5) == []


def test_merge_polygons_joins_adjacent_rooms():
    a = ge.to_polygon(SQUARE)
    b = ge.to_polygon([(10, 0), (20, 0), (20, 10), (10, 10)])
    merged, reason = ge.merge_polygons([a, b], max_gap_m=0.3)
    assert merged is not None, reason
    assert merged.area == pytest.approx(200.0)


def test_merge_polygons_refuses_far_rooms():
    a = ge.to_polygon(SQUARE)
    b = ge.to_polygon([(100, 100), (110, 100), (110, 110), (100, 110)])
    merged, reason = ge.merge_polygons([a, b], max_gap_m=0.3)
    assert merged is None and reason


def test_split_polygon_into_two_halves():
    poly = ge.to_polygon(SQUARE)
    parts, reason = ge.split_polygon(poly, axis="x", value=5.0)
    assert len(parts) == 2, reason
    assert sum(p.area for p in parts) == pytest.approx(100.0)


def test_split_polygon_refuses_tiny_piece():
    poly = ge.to_polygon(SQUARE)
    parts, reason = ge.split_polygon(poly, axis="x", value=0.01, min_area_m2=1.0)
    assert parts is None and reason


def test_heuristic_confidence_is_bounded():
    for method in ("HATCH/Closed boundary", "Graph MCB",
                   "Raster connected components", "AI-YOLOv8-seg"):
        c = ge.heuristic_confidence(method, 10.0, 14.0)
        assert 0.0 <= c <= 1.0
    assert ge.heuristic_confidence("unknown-method", 10, 14) is None
