"""Advanced object-snap (OSNAP) tests.

Covers the four snap modes at the geometry level (endpoint, intersection,
nearest, midpoint), the priority resolver, screen-pixel tolerance and the
live yellow marker in the real :class:`main.CadView`.
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import math

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import geometry_engine as ge
import CADViewer_Enhanced_Final.main as app_main
from core import Drawing, Layer, Polyline


# ---------------------------------------------------------------------------
# geometry-level helpers
# ---------------------------------------------------------------------------
def snap_at(x, y, tol=0.5, **kw):
    return ge.compute_snap(x, y, tol, **kw)


# ------------------------------ endpoint -----------------------------------
@pytest.mark.parametrize("a,b,probe", [
    ((0, 0), (10, 0), (0.1, 0.05)),          # horizontal
    ((0, 0), (0, 10), (0.05, 9.9)),          # vertical
    ((0, 0), (10, 10), (9.9, 10.1)),         # diagonal
])
def test_endpoint_modes(a, b, probe):
    res = snap_at(*probe, vertices=[a, b])
    assert res.kind == "endpoint"
    target = min((a, b), key=lambda p: math.dist(p, probe))
    assert (res.x, res.y) == pytest.approx(target)


def test_endpoint_ignores_far_vertices():
    res = snap_at(50, 50, tol=0.5, vertices=[(0, 0), (10, 0)])
    assert res.kind == "none"


# ---------------------------- intersection ---------------------------------
def test_intersection_horizontal_vertical_non_endpoint():
    # The crossing (10, 0) is an interior point of BOTH segments.
    segs = [((0, 0), (20, 0)), ((10, -5), (10, 5))]
    res = snap_at(10.1, 0.1, tol=0.5, segments=segs)
    assert res.kind == "intersection"
    assert (res.x, res.y) == pytest.approx((10.0, 0.0))


def test_intersection_diagonal_segments():
    segs = [((0, 0), (10, 10)), ((0, 10), (10, 0))]
    res = snap_at(5.05, 4.95, tol=0.5, segments=segs)
    assert res.kind == "intersection"
    assert (res.x, res.y) == pytest.approx((5.0, 5.0))


def test_intersection_parallel_has_no_false_positive():
    segs = [((0, 0), (10, 0)), ((0, 1), (10, 1))]
    res = snap_at(5.0, 0.5, tol=1.0, segments=segs)
    assert res.kind != "intersection"


def test_intersection_extensions_are_excluded():
    # The infinite lines cross at (5, 5) but neither segment reaches it.
    segs = [((0, 0), (1, 0)), ((5, 5), (5, 6))]
    assert ge.segment_intersection_point(*segs[0], *segs[1]) is None
    res = snap_at(5.0, 5.0, tol=0.5, segments=segs, use_extended=False)
    assert res.kind != "intersection"


# ------------------------------- nearest -----------------------------------
@pytest.mark.parametrize("a,b,probe,expected", [
    ((0, 0), (10, 0), (4, 0.3), (4.0, 0.0)),          # horizontal
    ((0, 0), (0, 10), (0.4, 3), (0.0, 3.0)),          # vertical
    ((0, 0), (10, 10), (2, 0), (1.0, 1.0)),           # diagonal
])
def test_nearest_projection(a, b, probe, expected):
    assert ge.nearest_point_on_segment(probe, a, b) == pytest.approx(expected)


@pytest.mark.parametrize("a,b,probe", [
    ((0, 0), (10, 0), (12, 0.2)),       # beyond the end
    ((0, 0), (10, 0), (-1, 0.2)),       # before the start
    ((0, 0), (0, 10), (0.3, 11)),
])
def test_nearest_clamped_outside_bounds(a, b, probe):
    assert ge.nearest_point_on_segment(probe, a, b) is None


def test_nearest_mode_never_leaves_the_segment():
    segs = [((0, 0), (10, 0))]
    res = snap_at(12, 0.1, tol=5.0, segments=segs, use_nearest=True,
                  use_vertices=False, use_midpoints=False,
                  use_intersections=False)
    assert res.kind == "none"          # would be (12, 0) on the extension


# ------------------------------- midpoint ----------------------------------
@pytest.mark.parametrize("a,b,expected", [
    ((0, 0), (10, 0), (5.0, 0.0)),
    ((0, 0), (0, 10), (0.0, 5.0)),
    ((0, 0), (10, 10), (5.0, 5.0)),
])
def test_midpoint_modes(a, b, expected):
    res = snap_at(expected[0] + 0.1, expected[1] + 0.1, tol=0.5,
                  segments=[(a, b)])
    assert res.kind == "midpoint"
    assert (res.x, res.y) == pytest.approx(expected)


# ------------------------------- priority ----------------------------------
def test_priority_endpoint_beats_intersection_and_midpoint():
    # All three candidates sit within tolerance of (5, 0).
    segs = [((0, 0), (10, 0)), ((5, -5), (5, 5))]
    verts = [(5, 0)]
    res = snap_at(5.0, 0.05, tol=0.5, segments=segs, vertices=verts)
    assert res.kind == "endpoint"


def test_priority_intersection_beats_midpoint():
    segs = [((0, 0), (10, 0)), ((5, -5), (5, 5))]
    res = snap_at(5.0, 0.05, tol=0.5, segments=segs)
    assert res.kind == "intersection"


def test_priority_midpoint_beats_nearest():
    segs = [((0, 0), (10, 0))]
    res = snap_at(5.0, 0.2, tol=0.5, segments=segs, use_nearest=True)
    assert res.kind == "midpoint"


def test_priority_is_configurable():
    segs = [((0, 0), (10, 0)), ((5, -5), (5, 5))]
    res = snap_at(5.0, 0.05, tol=0.5, segments=segs, vertices=[(5, 0)],
                  priority={"intersection": 0, "endpoint": 1})
    assert res.kind == "intersection"


def test_nearest_is_opt_in():
    segs = [((0, 0), (10, 0))]
    assert snap_at(3, 0.2, tol=0.5, segments=segs).kind == "none"
    assert snap_at(3, 0.2, tol=0.5, segments=segs,
                   use_nearest=True).kind == "nearest"


# ------------------------------ SnapIndex ----------------------------------
def test_snap_index_matches_bruteforce():
    segs = [((0, 0), (10, 0)), ((5, -5), (5, 5)), ((0, 10), (10, 10)),
            ((0, 0), (0, 10)), ((2, 2), (8, 8))]
    idx = ge.SnapIndex(segs, cell_size=2.0)
    verts, mids, hits = idx.query(5.0, 0.0, 0.5)
    brute = [ge.segment_intersection_point(*segs[i], *segs[j])
             for i in range(len(segs)) for j in range(i + 1, len(segs))]
    brute = [h for h in brute if h and math.dist(h, (5, 0)) <= 0.5]
    assert any(math.dist(h, (5.0, 0.0)) < 1e-6 for h in hits)
    assert len(brute) == len([h for h in hits if math.dist(h, (5, 0)) <= 0.5])


def test_snap_index_dedupes_candidates():
    segs = [((0, 0), (10, 0)), ((0, 0), (0, 10))]
    idx = ge.SnapIndex(segs, cell_size=2.0)
    keys = [(round(v[0], 9), round(v[1], 9)) for v in idx.vertices]
    assert len(keys) == len(set(keys))


def test_snap_index_scales_to_thousands_of_segments():
    import time
    segs = [((i, 0), (i, 100)) for i in range(2000)]
    t0 = time.perf_counter()
    idx = ge.SnapIndex(segs, cell_size=5.0)
    build = time.perf_counter() - t0
    t0 = time.perf_counter()
    for _ in range(200):
        idx.query(1000.5, 50.0, 1.0)
    query = time.perf_counter() - t0
    assert build < 5.0
    assert query < 0.5          # 200 mouse moves well under half a second


# ---------------------------------------------------------------------------
# UI / integration
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp, monkeypatch):
    d = Drawing(unit_scale=1.0)
    d.layers = {"WALL": Layer("WALL")}
    d.polylines = [
        Polyline("WALL", (255, 255, 255), [(0, 0), (20, 0)]),        # horizontal
        Polyline("WALL", (255, 255, 255), [(10, -5), (10, 5)]),      # vertical
        Polyline("WALL", (255, 255, 255), [(0, 0), (10, 10)]),       # diagonal
        Polyline("WALL", (255, 255, 255), [(0, 20), (20, 20)]),      # nearest wall
    ]
    w = app_main.Main()
    w.show()
    qapp.processEvents()
    w.drawing = d
    w.view.load(d)
    w.view.fit_all()
    qapp.processEvents()
    yield w
    w.close()


def to_view(w, x, y):
    return w.view.mapFromScene(QPointF(x, y))


def _mouse(w, typ, x, y, mod=Qt.NoModifier, button=Qt.LeftButton):
    pos = to_view(w, x, y)
    ev = QMouseEvent(typ, QPointF(pos), QPointF(w.view.mapToGlobal(pos)),
                     button, button, mod)
    return ev


def move(w, x, y):
    if w.view.mode != "draw":
        w.a_draw.setChecked(True)
    w.view.mouseMoveEvent(_mouse(w, QEvent.Type.MouseMove, x, y,
                                 button=Qt.NoButton))
    QApplication.processEvents()


def click(w, x, y, mod=Qt.NoModifier):
    w.view.mousePressEvent(_mouse(w, QEvent.Type.MouseButtonPress, x, y, mod))
    w.view.mouseReleaseEvent(_mouse(w, QEvent.Type.MouseButtonRelease, x, y, mod))
    QApplication.processEvents()


def test_ui_marker_appears_at_endpoint(win):
    win.view.snap_enabled = True
    move(win, 0.1, 0.1)
    m = win.view._snap_marker
    assert m is not None
    assert (m.pos().x(), m.pos().y()) == pytest.approx((0.0, 0.0))
    assert win.view._snap_label.text() == "Endpoint"


def test_ui_marker_follows_candidate(win):
    win.view.snap_enabled = True
    move(win, 0.1, 0.1)
    p1 = win.view._snap_marker.pos()
    move(win, 9.9, 9.9)
    p2 = win.view._snap_marker.pos()
    assert (p1.x(), p1.y()) == pytest.approx((0.0, 0.0))
    assert (p2.x(), p2.y()) == pytest.approx((10.0, 10.0))


def test_ui_marker_hides_when_no_candidate(win):
    win.view.snap_enabled = True
    move(win, 5.0, 15.0)          # far from every segment
    assert win.view._snap_marker is None
    assert win.view._snap_label is None


def test_ui_marker_constant_screen_size(win):
    win.view.snap_enabled = True
    move(win, 0.1, 0.1)
    marker = win.view._snap_marker
    assert marker.flags() & marker.GraphicsItemFlag.ItemIgnoresTransformations
    rect0 = marker.boundingRect()
    win.view.scale(4, 4)
    move(win, 0.1, 0.1)
    rect1 = win.view._snap_marker.boundingRect()
    assert rect0.width() == pytest.approx(rect1.width())   # device pixels
    assert rect0.height() == pytest.approx(rect1.height())
    # The item's own geometry is zoom-independent (it ignores the transform).
    assert win.view._snap_marker.boundingRect().width() == pytest.approx(
        2 * win.view.SNAP_MARKER_PX + 2)      # + 2 px pen


def test_ui_tolerance_is_screen_pixels_across_zoom(win):
    win.view.snap_enabled = True
    win.view.snap_modes["nearest"] = False
    probe = QPointF(0.5, 0.5)          # 0.707 world units from the endpoint
    # High zoom: 0.707 world units is ~71 px away -> outside the 12 px tolerance.
    win.view.resetTransform()
    win.view.scale(1, -1)
    win.view.scale(100, 100)
    win.view._snap(probe)
    assert win.view._last_snap.kind == "none"
    # Low zoom: the same world offset is only ~3.5 px -> inside tolerance.
    win.view.resetTransform()
    win.view.scale(1, -1)
    win.view.scale(5, 5)
    res = win.view._snap(probe)
    assert win.view._last_snap.kind == "endpoint"
    assert res == pytest.approx((0.0, 0.0))


def test_ui_draw_room_uses_exact_snapped_coordinates(win):
    win.view.snap_enabled = True
    win.a_draw.setChecked(True)
    click(win, 0.15, 0.1)          # near endpoint (0,0)
    click(win, 9.9, 9.85)          # near endpoint (10,10)
    click(win, 19.9, 0.1)          # near endpoint (20,0)
    pts = win.view._draw_pts
    assert pts[0] == pytest.approx((0.0, 0.0))
    assert pts[1] == pytest.approx((10.0, 10.0))
    assert pts[2] == pytest.approx((20.0, 0.0))


def test_ui_intersection_snap_before_click(win):
    win.view.snap_enabled = True
    move(win, 10.1, 0.1)           # crossing of the two walls, not an endpoint
    m = win.view._snap_marker
    assert m is not None
    assert (m.pos().x(), m.pos().y()) == pytest.approx((10.0, 0.0))
    assert win.view._snap_label.text() == "Intersection"


def test_ui_nearest_snap_when_enabled(win):
    win.view.snap_enabled = True
    win.set_snap_mode("nearest", True)
    move(win, 3.0, 20.3)
    m = win.view._snap_marker
    assert m is not None
    # Qt mouse events use integer viewport pixels; assert the exact projection
    # of the sampled cursor location rather than the ideal sub-pixel input.
    cursor = win.view._cursor_scene
    assert cursor is not None
    assert (m.pos().x(), m.pos().y()) == pytest.approx((cursor.x(), 20.0))
    assert win.view._last_snap.kind == "nearest"
    assert win.view._snap_label.text() == "Nearest"
    win.set_snap_mode("nearest", False)


def test_ui_midpoint_snap(win):
    win.view.snap_enabled = True
    move(win, 5.1, 5.1)            # midpoint of the diagonal (0,0)-(10,10)
    m = win.view._snap_marker
    assert m is not None
    assert (m.pos().x(), m.pos().y()) == pytest.approx((5.0, 5.0))
    assert win.view._snap_label.text() == "Midpoint"


def test_ui_ortho_and_snap_together(win):
    win.view.snap_enabled = True
    win.view.ortho = True
    win.a_draw.setChecked(True)
    click(win, 2.0, 2.0)                 # free point, no candidate
    click(win, 19.9, 0.1)                # endpoint wins over ortho
    assert win.view._draw_pts[-1] == pytest.approx((20.0, 0.0))
    # Now a point with no candidate must be ortho-locked to the previous one.
    click(win, 15.0, 6.0)
    x, y = win.view._draw_pts[-1]
    assert x == pytest.approx(20.0) or y == pytest.approx(0.0)
    win.view.ortho = False


def test_ui_snap_off_means_no_marker(win):
    win.view.snap_enabled = False
    move(win, 0.1, 0.1)
    assert win.view._snap_marker is None
    win.view.snap_enabled = True


def test_ui_draw_rectangle_still_works(win):
    win.view.snap_enabled = True
    win.a_rect.setChecked(True)
    v0 = to_view(win, 2.0, 2.0)
    v1 = to_view(win, 8.0, 7.0)
    QTest.mousePress(win.view.viewport(), Qt.LeftButton, Qt.NoModifier, v0)
    QTest.mouseMove(win.view.viewport(), v1)
    QTest.mouseRelease(win.view.viewport(), Qt.LeftButton, Qt.NoModifier, v1)
    QApplication.processEvents()
    assert len(win.rooms) == 1
    win.a_rect.setChecked(False)


def test_ui_marker_does_not_block_clicks(win):
    win.view.snap_enabled = True
    move(win, 0.1, 0.1)
    assert win.view._snap_marker is not None
    # A click at the marker location must still register as a draw point.
    win.a_draw.setChecked(True)
    click(win, 0.1, 0.1)
    assert win.view._draw_pts[0] == pytest.approx((0.0, 0.0))
