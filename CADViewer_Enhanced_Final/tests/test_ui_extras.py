"""Tests for the nine view/interaction additions (labels, focus, heat-map,
sorting, search, hover sync, rectangle tool, extended snap, extend wall)."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import numpy as np
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from core import Drawing, Layer, Polyline, Room
import CADViewer_Enhanced_Final.main as app_main


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp, monkeypatch):
    d = Drawing(unit_scale=1.0)
    d.layers = {"WALL": Layer("WALL")}
    d.polylines = [Polyline("WALL", (255, 255, 255),
                            [(0, 0), (20, 0), (20, 10), (0, 10), (0, 0)], closed=True)]
    w = app_main.Main()
    w.show()
    qapp.processEvents()
    w.drawing = d
    w.view.load(d)
    w.view.fit_all()
    w.view.snap_arr = None
    qapp.processEvents()
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: 0)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: 0)
    yield w
    w.close()


def vp(w, x, y):
    return w.view.mapFromScene(QPointF(x, y))


def add_rect(w, x0, y0, x1, y1, name):
    w.rooms.append(Room([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], name, manual=True))
    w.refresh_rooms()


# ---------------- labels / heat-map / focus ----------------
def test_toggle_labels_hides_and_restores_after_refresh(win):
    add_rect(win, 1, 1, 4, 4, "A")
    assert all(lab.isVisible() for lab in win.view.room_labels)
    win.a_toggle_labels.trigger()                    # checkable -> off
    assert not any(lab.isVisible() for lab in win.view.room_labels)
    win.refresh_rooms()                              # labels are rebuilt
    assert not any(lab.isVisible() for lab in win.view.room_labels)
    win.a_toggle_labels.trigger()
    assert all(lab.isVisible() for lab in win.view.room_labels)


def test_heatmap_colours_by_area_without_mutating_room_colour(win):
    add_rect(win, 1, 1, 3, 3, "small")               # 4 m²
    add_rect(win, 5, 1, 15, 9, "large")              # 80 m²
    win.a_heatmap.setChecked(True)
    win.refresh_rooms()
    small = win.view.room_items[0].brush().color()
    large = win.view.room_items[1].brush().color()
    assert small.red() > small.green()               # small = warm/red
    assert large.green() > large.red()               # large = cool/green
    assert win.rooms[0].color is None and win.rooms[1].color is None


def test_focus_dims_other_rooms_and_restores(win):
    add_rect(win, 1, 1, 4, 4, "A")
    add_rect(win, 6, 1, 9, 4, "B")
    win.table.selectRow(0)
    win.a_focus.trigger()
    assert win.view.room_items[0].brush().color().alpha() == 150
    assert win.view.room_items[1].brush().color().alpha() == 10
    win.a_focus.trigger()                            # off
    assert win.view.room_items[1].brush().color().alpha() == 55


# ---------------- sorting / search ----------------
def test_sort_by_area_toggles_and_keeps_row_index_aligned(win):
    add_rect(win, 1, 1, 3, 3, "small")               # 4
    add_rect(win, 5, 1, 15, 9, "large")              # 80
    win._sort_by_column(1)                           # ascending
    assert [r.name for r in win.rooms] == ["small", "large"]
    assert win.table.item(0, 0).text() == "small"
    win._sort_by_column(1)                           # descending
    assert [r.name for r in win.rooms] == ["large", "small"]
    assert win.table.item(0, 0).text() == "large"


def test_search_filters_rows_by_name(win):
    add_rect(win, 1, 1, 3, 3, "Alpha")
    add_rect(win, 5, 1, 7, 3, "Beta")
    win.search.setText("alp")
    assert win.table.isRowHidden(1) and not win.table.isRowHidden(0)
    win.search.setText("")
    assert not win.table.isRowHidden(0) and not win.table.isRowHidden(1)


# ---------------- hover sync ----------------
def test_hover_sync_both_directions(win):
    add_rect(win, 1, 1, 4, 4, "A")
    add_rect(win, 6, 1, 9, 4, "B")
    win._on_view_hover(1)                            # plan -> table
    assert win.table.currentRow() == 1
    win._on_table_hover(win.table.item(0, 0))        # table -> plan
    assert win.view.room_items[0].pen().width() == 3


# ---------------- rectangle tool ----------------
def test_rectangle_tool_creates_room_from_two_corners(win):
    win.a_rect.setChecked(True)
    assert win.view.mode == "rect"
    vpw = win.view.viewport()
    QTest.mousePress(vpw, Qt.LeftButton, Qt.NoModifier, vp(win, 2, 2))
    QTest.mouseMove(vpw, vp(win, 8, 6))
    QTest.mouseRelease(vpw, Qt.LeftButton, Qt.NoModifier, vp(win, 8, 6))
    QApplication.processEvents()
    assert len(win.rooms) == 1
    assert len(win.rooms[0].points) == 4
    assert abs(win._metrics(win.rooms[0])[0] - 24.0) < 1.0   # pixel rounding
    assert win.view._rect_start is None and win.view._rect_item is None


# ---------------- extended intersection snap ----------------
def test_extended_snap_finds_virtual_intersection(win):
    win.view.snap_arr = np.array([[0.0, 5.0], [2.0, 5.0], [5.0, 0.0], [5.0, 2.0]])
    win.view.snap_segments = (np.array([[0.0, 5.0], [5.0, 0.0]]),
                              np.array([[2.0, 5.0], [5.0, 2.0]]))
    snapped = win.view._snap(QPointF(5.1, 5.1))
    assert abs(snapped[0] - 5.0) < 1e-6 and abs(snapped[1] - 5.0) < 1e-6


def test_extended_snap_ignores_parallel_lines(win):
    win.view.snap_arr = np.array([[0.0, 0.0], [10.0, 0.0]])
    win.view.snap_segments = (np.array([[0.0, 0.0], [0.0, 1.0]]),
                              np.array([[10.0, 0.0], [10.0, 1.0]]))
    snapped = win.view._snap(QPointF(5.0, 5.0))
    assert snapped == (5.0, 5.0)


# ---------------- extend wall ----------------
def test_extend_wall_reaches_nearest_wall(win):
    win.a_draw.setChecked(True)
    win.view._draw_pts = [(0.0, 5.0)]
    win.view._cursor_scene = QPointF(10.0, 5.0)
    win.view.snap_segments = (np.array([[5.0, 0.0]]), np.array([[5.0, 10.0]]))
    QTest.keyClick(win.view, Qt.Key_E)
    QApplication.processEvents()
    assert win.view._draw_pts[-1] == (5.0, 5.0)


def test_extend_wall_does_nothing_without_hit(win):
    win.a_draw.setChecked(True)
    win.view._draw_pts = [(0.0, 5.0)]
    win.view._cursor_scene = QPointF(10.0, 5.0)
    win.view.snap_segments = (np.array([[5.0, 0.0]]), np.array([[5.0, 1.0]]))  # behind the ray
    QTest.keyClick(win.view, Qt.Key_E)
    assert win.view._draw_pts == [(0.0, 5.0)]


# ---------------- right-click context menu signal ----------------
def test_right_click_on_room_emits_its_index(win):
    add_rect(win, 1, 1, 4, 4, "A")
    add_rect(win, 6, 1, 9, 4, "B")
    win.view.roomContextMenu.disconnect(win._room_context_menu)
    seen = []
    win.view.roomContextMenu.connect(lambda i, pos: seen.append(i))
    item = win.view.room_items[1]
    view_pos = win.view.mapFromScene(item.boundingRect().center())
    ev = QContextMenuEvent(QContextMenuEvent.Mouse, view_pos,
                           win.view.mapToGlobal(view_pos))
    win.view.contextMenuEvent(ev)
    assert seen == [1]
