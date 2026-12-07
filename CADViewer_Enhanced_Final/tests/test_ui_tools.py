"""End-to-end checks of the drawing / room-management tools, driven with real mouse and key events."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import re
import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QColorDialog, QMessageBox

from core import Drawing, Layer, Polyline, Room
import CADViewer_Enhanced_Final.main as app_main

SHIFT, NONE = Qt.ShiftModifier, Qt.NoModifier


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp, monkeypatch):
    d = Drawing(unit_scale=1.0)
    d.layers = {"WALL": Layer("WALL")}
    d.polylines = [Polyline("WALL", (255, 255, 255), [(0, 0), (20, 0), (20, 10), (0, 10), (0, 0)], closed=True)]
    # faint grid: gives Zoom-Extents a realistic point cloud (a bare box makes it zoom to one corner)
    d.polylines += [Polyline("WALL", (80, 80, 80), [(x, 0), (x, 10)]) for x in range(1, 20)]
    d.polylines += [Polyline("WALL", (80, 80, 80), [(0, y), (20, y)]) for y in range(1, 10)]
    w = app_main.Main()
    w.show()
    qapp.processEvents()                         # real viewport size first, so fit() is meaningful
    w.drawing = d
    w.view.load(d)
    w.view.fit_all()                             # Zoom Extents ignores sparse test geometry; Zoom All does not
    w.view.snap_arr = None                       # deterministic clicks (snapping tested separately)
    qapp.processEvents()
    assert 10 < w.view.transform().m11() < 200, w.view.transform().m11()   # sane zoom
    box = {"warn": [], "info": []}
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: box["warn"].append(a[2]) or 0)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: box["info"].append(a[2]) or 0)
    w.box = box
    yield w
    w.close()


def vp(w, x, y):
    return w.view.mapFromScene(QPointF(x, y))


def click(w, x, y, mod=NONE, button=Qt.LeftButton):
    QTest.mouseClick(w.view.viewport(), button, mod, vp(w, x, y))
    QApplication.processEvents()


def add_rect(w, x0, y0, x1, y1, name=None):
    w.rooms.append(Room([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], name or f"Room {len(w.rooms)+1}", manual=True))
    w.refresh_rooms()


# ---------------- Esc ----------------
def test_escape_cancels_drawing_and_returns_to_pan(win):
    win.a_draw.setChecked(True)
    assert win.view.mode == "draw"
    click(win, 2, 2); click(win, 6, 2)
    assert len(win.view._draw_pts) == 2 and win.view._rubber is not None
    QTest.keyClick(win.view, Qt.Key_Escape)
    QApplication.processEvents()
    assert win.view._draw_pts == [] and win.view._rubber is None
    assert not win.a_draw.isChecked() and win.view.mode == "pan"


def test_escape_works_when_table_has_focus(win):
    win.a_draw.setChecked(True)
    win.table.setFocus()
    QTest.keyClick(win.table, Qt.Key_Escape)
    assert win.view.mode == "pan" and not win.a_draw.isChecked()


# ---------------- validation ----------------
def test_self_intersecting_room_is_rejected_with_message(win):
    win.a_draw.setChecked(True)
    for p in [(2, 2), (8, 8), (8, 2), (2, 8)]:       # bow-tie
        click(win, *p)
    QTest.keyClick(win.view, Qt.Key_Return)
    QApplication.processEvents()
    assert win.rooms == []
    assert win.box["warn"] and "crosses itself" in win.box["warn"][0]
    assert len(win.view._draw_pts) == 4              # corners kept so they can be fixed


def test_zero_area_room_is_rejected(win):
    win.a_draw.setChecked(True)
    for p in [(2, 2), (5, 2), (8, 2)]:
        click(win, *p)
    QTest.keyClick(win.view, Qt.Key_Return)
    QApplication.processEvents()
    assert win.rooms == [] and "zero area" in win.box["warn"][0]


def test_valid_room_with_enter_and_double_click(win):
    win.a_draw.setChecked(True)
    for p in [(2, 2), (8, 2), (8, 6)]:
        click(win, *p)
    QTest.keyClick(win.view, Qt.Key_Return)
    assert len(win.rooms) == 1 and win.rooms[0].manual
    for p in [(10, 2), (16, 2), (16, 7)]:
        click(win, *p)                           # a real double-click = a click (adds the corner) + dbl-click event
    QTest.mouseDClick(win.view.viewport(), Qt.LeftButton, NONE, vp(win, 16, 7))
    QApplication.processEvents()
    assert len(win.rooms) == 2 and not win.box["warn"]


# ---------------- draw helpers ----------------
def test_shift_locks_horizontal_and_vertical(win):
    win.a_draw.setChecked(True)
    click(win, 2, 2)
    click(win, 9, 2.6, SHIFT)                        # mostly horizontal
    x1, y1 = win.view._draw_pts[-1]
    assert y1 == win.view._draw_pts[0][1] and abs(x1 - 9) < 0.1
    click(win, 9.4, 7, SHIFT)                        # mostly vertical from (x1, y1)
    x2, y2 = win.view._draw_pts[-1]
    assert x2 == x1 and abs(y2 - 7) < 0.1


def test_click_near_start_closes_room_automatically(win):
    win.a_draw.setChecked(True)
    for p in [(2, 2), (8, 2), (8, 7), (2, 7)]:
        click(win, *p)
    assert win.rooms == []
    QTest.mouseClick(win.view.viewport(), Qt.LeftButton, NONE, vp(win, 2, 2) + QPoint(4, -3))
    QApplication.processEvents()
    assert len(win.rooms) == 1 and len(win.rooms[0].points) == 4
    assert win.view._draw_pts == []


def test_live_area_in_status_bar(win):
    win.a_draw.setChecked(True)
    for p in [(2, 2), (6, 2), (6, 6)]:
        click(win, *p)
    # Dispatch the same mouse-move event deterministically: QTest.mouseMove can
    # elide it when a shared offscreen QApplication already has that cursor.
    pos = vp(win, 2, 6)
    event = QMouseEvent(
        QEvent.Type.MouseMove, QPointF(pos),
        QPointF(win.view.viewport().mapToGlobal(pos)),
        Qt.NoButton, Qt.NoButton, Qt.NoModifier,
    )
    QApplication.sendEvent(win.view.viewport(), event)
    QApplication.processEvents()
    m = re.search(r"Current area: ([\d.]+) m²", win.statusBar().currentMessage())
    assert m and abs(float(m.group(1)) - 16.0) < 0.6, win.statusBar().currentMessage()


def test_snap_to_line_ends_still_works(win):
    win.view.snap_arr = __import__("numpy").array([[0.0, 0.0], [20.0, 0.0], [20.0, 10.0], [0.0, 10.0]])
    win.a_draw.setChecked(True)
    QTest.mouseClick(win.view.viewport(), Qt.LeftButton, NONE, vp(win, 20, 10) + QPoint(3, 3))
    assert win.view._draw_pts[0] == (20.0, 10.0)


# ---------------- edit vertices ----------------
def drag(w, a, b):
    vpw = w.view.viewport()
    QTest.mousePress(vpw, Qt.LeftButton, NONE, a)
    QTest.mouseMove(vpw, QPoint((a.x() + b.x()) // 2, (a.y() + b.y()) // 2))
    QTest.mouseMove(vpw, b)
    QTest.mouseRelease(vpw, Qt.LeftButton, NONE, b)
    QApplication.processEvents()


def start_edit(w):
    add_rect(w, 2, 2, 10, 8)
    w.table.selectRow(0)
    w.a_edit.setChecked(True)
    QApplication.processEvents()


def test_drag_corner_changes_room(win):
    start_edit(win)
    assert len(win.view._handles) == 4
    before = win.rooms[0].points[2]
    drag(win, vp(win, 10, 8), vp(win, 13, 9))
    pts = win.rooms[0].points
    assert len(pts) == 4 and pts[2] != before
    assert abs(pts[2][0] - 13) < 0.1 and abs(pts[2][1] - 9) < 0.1
    assert win.rooms[0].manual
    assert len(win.view._handles) == 4               # handles rebuilt on the new shape


def test_edit_that_self_intersects_is_discarded(win):
    start_edit(win)
    drag(win, vp(win, 10, 8), vp(win, 3, 1))         # corner dragged across the room → bow-tie
    assert win.rooms[0].points[2] == (10, 8)
    assert win.box["warn"] and "discarded" in win.box["warn"][0]


def test_double_click_edge_adds_corner_and_right_click_removes(win):
    start_edit(win)
    QTest.mouseDClick(win.view.viewport(), Qt.LeftButton, NONE, vp(win, 6, 2))
    QApplication.processEvents()
    assert len(win.rooms[0].points) == 5
    assert any(abs(x - 6) < 0.1 and abs(y - 2) < 0.1 for x, y in win.rooms[0].points)
    click(win, 6, 2, button=Qt.RightButton)
    assert len(win.rooms[0].points) == 4


def test_cannot_remove_below_three_corners(win):
    win.rooms.append(Room([(2, 2), (8, 2), (5, 7)], "tri", manual=True))
    win.refresh_rooms(); win.table.selectRow(0); win.a_edit.setChecked(True)
    click(win, 8, 2, button=Qt.RightButton)
    assert len(win.rooms[0].points) == 3


def test_edited_room_survives_redetection_flag(win):
    win.rooms.append(Room([(2, 2), (8, 2), (8, 7), (2, 7)], "auto", manual=False))
    win.refresh_rooms(); win.table.selectRow(0); win.a_edit.setChecked(True)
    drag(win, vp(win, 8, 7), vp(win, 9, 8))
    assert win.rooms[0].manual is True               # main._detect_done keeps manual rooms


# ---------------- merge ----------------
def test_merge_adjacent_rooms_across_wall_gap(win):
    add_rect(win, 2, 2, 6, 6, "Hall A"); add_rect(win, 6.2, 2, 10, 6, "Hall B")
    win.table.selectAll()
    win.a_merge.trigger()
    assert len(win.rooms) == 1
    r = win.rooms[0]
    assert r.name == "Hall A" and r.manual and r.source == "Merged"
    assert len(r.points) == 4
    assert abs(win._metrics(r)[0] - 32.0) < 0.01


def test_merge_far_rooms_is_refused(win):
    add_rect(win, 1, 1, 3, 3); add_rect(win, 12, 1, 15, 4)
    win.table.selectAll()
    win.a_merge.trigger()
    assert len(win.rooms) == 2 and win.box["warn"]


def test_merge_needs_two_rooms(win):
    add_rect(win, 1, 1, 3, 3)
    win.table.selectRow(0)
    win.a_merge.trigger()
    assert len(win.rooms) == 1 and win.box["info"]


# ---------------- colour / delete ----------------
def test_custom_color_applies_to_view_and_table(win, monkeypatch):
    add_rect(win, 1, 1, 4, 4); add_rect(win, 6, 1, 9, 4)
    win.table.selectRow(1)
    monkeypatch.setattr(QColorDialog, "getColor", staticmethod(lambda *a, **k: QColor(255, 0, 0)))
    win.a_color.trigger()
    assert win.rooms[1].color == (255, 0, 0) and win.rooms[0].color is None
    c = win.view.room_items[1].brush().color()
    assert (c.red(), c.green(), c.blue()) == (255, 0, 0)
    assert win.table.item(1, 0).data(Qt.DecorationRole) == QColor(255, 0, 0)
    win.table.selectRow(1)
    win.a_color_reset.trigger()
    assert win.rooms[1].color is None


def test_delete_key_removes_detected_and_manual_rooms(win):
    win.rooms.append(Room([(1, 1), (4, 1), (4, 4), (1, 4)], "detected", manual=False))
    add_rect(win, 6, 1, 9, 4)
    win.table.selectRow(0)
    win.activateWindow(); win.table.setFocus()
    QTest.keyClick(win.table, Qt.Key_Delete)
    assert [r.name for r in win.rooms] == ["Room 2"]
    win.table.selectRow(0)
    win.a_del.trigger()
    assert win.rooms == []


def test_tools_are_mutually_exclusive(win):
    win.a_draw.setChecked(True); win.a_edit.setChecked(True)
    assert not win.a_draw.isChecked() and win.view.mode == "edit"
    win.a_magic.setChecked(True)
    assert not win.a_edit.isChecked() and win.view.mode == "magic"
