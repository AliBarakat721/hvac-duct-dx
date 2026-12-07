"""Tests for the unified Room model, validation plumbing and detection reports."""
import pytest

from core import Drawing, Layer, Polyline, Room
import geometry_engine as ge
import rooms as roomtools

SQUARE = [(0, 0), (10, 0), (10, 10), (0, 10)]
BIG = [(20, 0), (40, 0), (40, 20), (20, 20)]


def test_room_has_stable_uid_and_defaults():
    a = Room(SQUARE)
    b = Room(SQUARE)
    assert a.uid and a.uid != b.uid
    assert a.status == "valid"
    assert a.source == "detected"
    assert a.manual is False
    assert a.confidence is None
    assert a.warnings == []


def test_room_clone_keeps_uid_but_is_independent():
    a = Room(SQUARE, name="Kitchen", color=(1, 2, 3), manual=True)
    b = a.clone()
    assert b.uid == a.uid
    assert b.name == "Kitchen" and b.color == (1, 2, 3) and b.manual
    b.points.append((99, 99))
    assert len(a.points) == 4


def test_room_normalises_closing_vertex():
    r = Room(SQUARE + [SQUARE[0]])
    assert len(r.points) == 4


def test_room_confidence_is_clamped():
    assert Room(SQUARE, confidence=5.0).confidence == 1.0
    assert Room(SQUARE, confidence=-2.0).confidence == 0.0


def test_room_area_and_perimeter_use_unit_scale():
    r = Room(SQUARE, unit_scale=0.001)
    assert r.area_m2() == pytest.approx(0.0001)
    assert r.perimeter_m() == pytest.approx(0.04)


def test_room_area_subtracts_holes():
    hole = [(4, 4), (6, 4), (6, 6), (4, 6)]
    r = Room(SQUARE, holes=[hole])
    assert r.area_m2() == pytest.approx(96.0)


def test_room_scale_resolves_unit_factor():
    r = Room(SQUARE, unit_scale=1.0)
    assert r.scale(2.0) == pytest.approx(1.0)      # explicit unit_scale wins
    r2 = Room(SQUARE, unit_scale=None)
    assert r2.scale(2.0) == pytest.approx(2.0)     # fallback used
    assert r2.area_m2(2.0) == pytest.approx(400.0)


def test_apply_validation_flags_thin_outline():
    r = Room([(0, 0), (100, 0), (100, 0.01), (0, 0.01)])
    ge.apply_validation(r, unit_scale=1.0, min_compactness=0.5)
    assert r.status == "warning"
    assert r.warnings


def test_room_sanitises_duplicate_vertices_on_construction():
    r = Room([(0, 0), (10, 0), (10, 0), (10, 10), (0, 10)])
    assert len(r.points) == 4
    assert r.area_m2() == pytest.approx(100.0)


def test_apply_validation_marks_bowtie_invalid():
    r = Room([(0, 0), (10, 10), (10, 0), (0, 10)])
    ge.apply_validation(r, unit_scale=1.0)
    assert r.status == "invalid"


def test_detection_report_counts_and_overlaps():
    a = Room(SQUARE, name="A")
    b = Room([(0.1, 0.1), (10, 0), (10, 10), (0, 10)], name="B")
    c = Room(BIG, name="C")
    ge.apply_validation(a, 1.0)
    ge.apply_validation(b, 1.0)
    ge.apply_validation(c, 1.0)
    rep = roomtools.detection_report([a, b, c], 1.0)
    assert rep["total"] == 3
    assert rep["counts"]["valid"] == 3
    assert any("overlap" in i["issue"].lower() for i in rep["issues"])


def test_detection_report_flags_invalid_room():
    bad = Room([(0, 0), (10, 10), (10, 0), (0, 10)], name="Bowtie")
    ge.apply_validation(bad, 1.0)
    rep = roomtools.detection_report([bad], 1.0)
    assert rep["counts"]["invalid"] == 1
    assert rep["issues"]


def _drawing_with_gap():
    d = Drawing(unit_scale=1.0)
    d.layers = {"WALL": Layer("WALL")}
    d.polylines = [
        Polyline("WALL", (255, 255, 255), [(0, 0), (10, 0)]),
        Polyline("WALL", (255, 255, 255), [(11, 0), (20, 0)]),
        Polyline("WALL", (255, 255, 255), [(20, 0), (20, 10), (0, 10), (0, 0)]),
    ]
    return d


def test_suggest_gaps_reports_width_in_metres_and_units():
    d = _drawing_with_gap()
    gaps = roomtools.suggest_gaps(d, ["WALL"])
    assert gaps
    g = gaps[0]
    assert g["width_m"] == pytest.approx(1.0, abs=1e-6)
    assert g["width"] == pytest.approx(1.0, abs=1e-6)
    assert g["kind"] in ("end-end", "end-wall")


def test_suggest_gaps_never_suggests_huge_openings():
    d = Drawing(unit_scale=1.0)
    d.layers = {"WALL": Layer("WALL")}
    d.polylines = [
        Polyline("WALL", (255, 255, 255), [(0, 0), (10, 0)]),
        Polyline("WALL", (255, 255, 255), [(16, 0), (20, 0)]),
    ]
    assert roomtools.suggest_gaps(d, ["WALL"]) == []


def test_repair_preview_is_non_destructive():
    d = _drawing_with_gap()
    before = [(p.layer, list(p.points)) for p in d.polylines]
    res = roomtools.repair_preview(d, ["WALL"], 1.2, 1.0)
    after = [(p.layer, list(p.points)) for p in d.polylines]
    assert before == after
    assert set(res) >= {"rooms", "report", "gaps"}
    assert isinstance(res["rooms"], list)


def test_repair_preview_finds_room_with_generous_tolerance():
    d = _drawing_with_gap()
    res = roomtools.repair_preview(d, ["WALL"], 1.2, 1.0)
    assert len(res["rooms"]) >= 1
    r = res["rooms"][0]
    assert 100.0 < r.area_m2() < 220.0


def test_detect_rooms_assigns_confidence_and_scale():
    d = Drawing(unit_scale=1.0)
    d.layers = {"WALL": Layer("WALL")}
    d.polylines = [Polyline("WALL", (255, 255, 255), SQUARE, closed=True)]
    out = roomtools.detect_rooms(d, ["WALL"], 0.9)
    assert out
    r = out[0]
    assert r.unit_scale == 1.0
    assert r.confidence is not None and 0 < r.confidence <= 1
    assert r.status in ("valid", "warning")


def test_detect_rooms_deduplicates_identical_candidates():
    d = Drawing(unit_scale=1.0)
    d.layers = {"WALL": Layer("WALL")}
    d.polylines = [Polyline("WALL", (255, 255, 255), SQUARE, closed=True),
                   Polyline("WALL", (255, 255, 255), SQUARE, closed=True)]
    out = roomtools.detect_rooms(d, ["WALL"], 0.9)
    assert len(out) == 1
