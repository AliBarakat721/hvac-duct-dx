"""Regression tests for the independent-review P1 findings.

Each test reproduces the exact scenario from the review so the defect cannot
silently return.
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from shapely.geometry import LineString
from shapely.ops import unary_union

from core import Drawing, Layer, Polyline, Room
import rooms as roomtools
from room_detection.engine import RoomDetectionEngine
from graph_room_detector import GraphRoomDetector


def _square_drawing(unit_scale, side, layer="A-ROOM", source="HATCH"):
    d = Drawing(unit_scale=unit_scale)
    d.polylines = [Polyline(layer, (255, 255, 255),
                            [(0, 0), (side, 0), (side, side), (0, side), (0, 0)],
                            closed=True, source=source)]
    return d


# --- 1. engine unit scaling -------------------------------------------------
def test_engine_reports_metres_for_mm_drawing():
    # 4x4 m room drawn in millimetres: coordinates 0..4000, unit_scale 0.001.
    d = _square_drawing(0.001, 4000)
    result = RoomDetectionEngine(d).run()
    assert len(result.rooms) == 1
    room = result.rooms[0]
    assert abs(room.area_m2 - 16.0) < 1e-6, room.area_m2
    assert abs(room.perimeter_m - 16.0) < 1e-6, room.perimeter_m


def test_engine_does_not_fabricate_confidence():
    d = _square_drawing(1.0, 4)
    room = RoomDetectionEngine(d).run().rooms[0]
    # HATCH boundaries have a documented score; it must not be the old 1.0 default.
    assert room.confidence is not None
    assert room.confidence < 1.0


# --- 2. graph detector keeps the outer room around a column ------------------
def test_graph_keeps_outer_room_with_column_as_hole():
    d = Drawing(unit_scale=1.0)
    W = lambda pts: Polyline("WALL", (255, 255, 255), pts)
    d.polylines = [
        W([(0, 0), (10, 0)]), W([(10, 0), (10, 10)]),
        W([(10, 10), (0, 10)]), W([(0, 10), (0, 0)]),
        # 1x1 m column fully inside the room
        W([(4, 4), (5, 4), (5, 5), (4, 5), (4, 4)]),
    ]
    found = GraphRoomDetector(d, min_area=1.0).detect(gap_m=0.0)
    assert found, "outer room was deleted"
    outer = max(found, key=lambda r: r.area_m2())
    assert outer.area_m2() > 90.0, outer.area_m2()
    assert len(outer.holes) == 1
    assert abs(roomtools.area_perimeter(outer.holes[0])[0] - 1.0) < 1e-6


# --- 3. Magic Fill closes a closed polyline without a repeated point ---------
def test_magic_fill_closes_closed_polyline_without_duplicate_point():
    d = Drawing(unit_scale=1.0)
    d.polylines = [Polyline("WALL", (255, 255, 255),
                            [(0, 0), (10, 0), (10, 10), (0, 10)],
                            closed=True)]
    room = roomtools.room_at_point(d, 5, 5, gap=0.0, visible_layers={"WALL"})
    assert room is not None, "Magic Fill returned None for a closed square"
    assert abs(room.area_m2() - 100.0) < 1e-6


# --- 4. gap bridging is one-to-one ------------------------------------------
def test_bridge_gaps_never_reuses_a_loose_end():
    merged = unary_union([
        LineString([(0, 0), (1, 0)]),          # loose end at (1, 0)
        LineString([(1.10, 0.10), (2, 0.10)]),
        LineString([(1.10, -0.10), (2, -0.10)]),
        LineString([(1.05, 0.05), (2, 0.05)]),
    ])
    bridges = roomtools._bridge_gaps(merged, 0.30)
    assert bridges
    ends = []
    for b in bridges:
        c = list(b.coords)
        ends.append((round(c[0][0], 4), round(c[0][1], 4)))
        ends.append((round(c[-1][0], 4), round(c[-1][1], 4)))
    # Every loose end may appear in at most one bridge.
    for point in set(ends):
        assert ends.count(point) <= 1, f"{point} was bridged more than once"


# --- 5. ensemble accepts a lone Raster result when Vector/Graph are empty ----
def test_ensemble_fallback_accepts_raster_only(monkeypatch):
    import ensemble_detector as ens

    d = Drawing(unit_scale=1.0)
    d.polylines = [Polyline("WALL", (255, 255, 255),
                            [(0, 0), (5, 0), (5, 4), (0, 4), (0, 0)], closed=True)]

    monkeypatch.setattr(ens, "detect_rooms_auto", lambda *a, **k: [])

    class _NoGraph:
        def __init__(self, *a, **k):
            self.last_reason = "stub: no graph"

        def detect(self, *a, **k):
            return []

    monkeypatch.setattr(ens, "GraphRoomDetector", _NoGraph)

    detector = ens.EnsembleDetector(d, min_area=2.0)
    found = detector.detect()
    assert detector.last_report["mode"] == "fallback"
    assert found, "lone Raster result was discarded in fallback mode"
    assert found[0].source.startswith("Ensemble: Raster")
    assert found[0].confidence is not None


def test_ensemble_records_detector_failure_reason(monkeypatch):
    import ensemble_detector as ens

    d = Drawing(unit_scale=1.0)
    d.polylines = [Polyline("WALL", (255, 255, 255),
                            [(0, 0), (4, 0), (4, 4), (0, 4), (0, 0)], closed=True)]

    def _boom(*a, **k):
        raise RuntimeError("synthetic detector failure")

    monkeypatch.setattr(ens, "detect_rooms_auto", _boom)
    detector = ens.EnsembleDetector(d, min_area=1.0)
    detector.detect()
    errors = detector.last_report["detector_errors"]
    assert "Vector" in errors
    assert "synthetic detector failure" in errors["Vector"]


# --- 6. unit change propagates to existing rooms ----------------------------
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_change_units_updates_existing_rooms(qapp):
    import CADViewer_Enhanced_Final.main as app_main
    from PySide6.QtGui import QCloseEvent

    w = app_main.Main()
    d = Drawing(unit_scale=0.001)
    d.layers = {"WALL": Layer("WALL")}
    w.drawing = d
    w.rooms = [Room([(0, 0), (4000, 0), (4000, 4000), (0, 4000)],
                    unit_scale=0.001)]
    w.refresh_rooms()

    m_index = next(i for i, (name, _s) in enumerate(app_main.UNITS) if name == "m")
    w.change_units(m_index)

    assert w.rooms[0].unit_scale == 1.0
    # Room.area_m2() and the table must agree after the switch.
    assert abs(w.rooms[0].area_m2() - w._metrics(w.rooms[0])[0]) < 1e-6

    # closeEvent must request interruption without blocking on an unbounded wait.
    class FakeWorker:
        def __init__(self):
            self.interrupted = False
            self.wait_args = "unset"

        def isRunning(self):
            return True

        def requestInterruption(self):
            self.interrupted = True

    fake = FakeWorker()
    w._worker = fake
    event = QCloseEvent()
    w.closeEvent(event)
    assert fake.interrupted
    assert fake.wait_args == "unset"
    assert w._close_after_worker
    assert not event.isAccepted()
