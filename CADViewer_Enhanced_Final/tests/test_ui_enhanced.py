"""UI-level tests for the enhanced room workflow: undo/redo, split, merge,
labels, focus, colour-by-area legend and temporary preview cleanup."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QTableWidgetItem

from core import Drawing, Layer, Polyline, Room
import CADViewer_Enhanced_Final.main as app_main

SQUARE = [(0, 0), (20, 0), (20, 10), (0, 10)]


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp, monkeypatch):
    d = Drawing(unit_scale=1.0)
    d.layers = {"WALL": Layer("WALL")}
    d.polylines = [Polyline("WALL", (255, 255, 255), SQUARE, closed=True)]
    w = app_main.Main()
    w.show()
    qapp.processEvents()
    w.drawing = d
    w.view.load(d)
    w.view.fit_all()
    qapp.processEvents()
    box = {"warn": [], "info": []}
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: box["warn"].append(a[2]) or 0)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: box["info"].append(a[2]) or 0)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    w.box = box
    yield w
    w.close()


def _add(win, pts=SQUARE, name="Room 1"):
    win.rooms.append(Room(pts, name=name, manual=True, source="manual",
                          unit_scale=1.0, confidence=1.0))
    win.refresh_rooms()
    return win.rooms[-1]


# ---------------------------------------------------------------- undo / redo
def test_undo_redo_add(win):
    win._push_undo()
    _add(win)
    assert len(win.rooms) == 1
    win.undo()
    assert len(win.rooms) == 0
    win.redo()
    assert len(win.rooms) == 1


def test_undo_preserves_room_identity(win):
    win._push_undo()
    r = _add(win)
    uid = r.uid
    win.undo()
    win.redo()
    assert win.rooms[0].uid == uid


def test_undo_redo_delete(win):
    _add(win)
    win.table.selectRow(0)
    win.delete_room(confirm=False)
    assert win.rooms == []
    win.undo()
    assert len(win.rooms) == 1


def test_rename_room_updates_model(win):
    _add(win)
    win.table.selectRow(0)
    item = win.table.item(0, 0)
    win.table.blockSignals(True)
    item.setText("Kitchen")
    win.table.blockSignals(False)
    win.rename_room(item)
    assert win.rooms[0].name == "Kitchen"


def test_undo_stack_is_bounded(win):
    for i in range(70):
        win._push_undo()
    assert len(win._undo_stack) <= 60


def test_undo_actions_enable_state(win):
    assert not win.a_undo.isEnabled()
    _add(win)
    win._push_undo()
    assert win.a_undo.isEnabled()
    win.undo()
    assert win.a_redo.isEnabled()


# --------------------------------------------------------------------- split
def test_split_room_creates_two_pieces(win):
    _add(win)
    win.table.selectRow(0)
    win.split_room()
    assert len(win.rooms) == 2
    total = sum(win._metrics(r)[0] for r in win.rooms)
    assert total == pytest.approx(200.0, rel=0.02)
    assert all(r.source == "Split" for r in win.rooms)


def test_split_failure_leaves_room_unchanged(win, monkeypatch):
    _add(win)
    win.table.selectRow(0)
    monkeypatch.setattr(app_main, "split_polygon", lambda *a, **k: (None, "too small"))
    win.split_room()
    assert len(win.rooms) == 1
    assert win.box["warn"]


def test_split_then_undo(win):
    _add(win)
    win.table.selectRow(0)
    win.split_room()
    win.undo()
    assert len(win.rooms) == 1


# --------------------------------------------------------------------- merge
def test_merge_adjacent_rooms(win):
    _add(win, SQUARE, "A")
    _add(win, [(20, 0), (40, 0), (40, 10), (20, 10)], "B")
    win.table.selectRow(0)
    win.table.selectionModel().select(
        win.table.model().index(1, 0),
        QItemSelectionModel.Select | QItemSelectionModel.Rows)
    win.merge_rooms()
    assert len(win.rooms) == 1
    assert win.rooms[0].source == "Merged"
    assert win._metrics(win.rooms[0])[0] == pytest.approx(400.0, rel=0.02)


def test_merge_failure_keeps_both_rooms(win):
    _add(win, SQUARE, "A")
    _add(win, [(100, 100), (120, 100), (120, 110), (100, 110)], "B")
    win.table.selectRow(0)
    win.table.selectionModel().select(
        win.table.model().index(1, 0),
        QItemSelectionModel.Select | QItemSelectionModel.Rows)
    win.merge_rooms()
    assert len(win.rooms) == 2
    assert win.box["warn"]


# -------------------------------------------------------------------- labels
def test_label_toggle_hides_and_shows(win):
    _add(win)
    win.toggle_labels(False)
    assert all(not lab.isVisible() for lab in win.view.room_labels)
    win.toggle_labels(True)
    assert all(lab.isVisible() for lab in win.view.room_labels)


def test_new_room_respects_hidden_labels(win):
    win.toggle_labels(False)
    _add(win)
    assert all(not lab.isVisible() for lab in win.view.room_labels)


# --------------------------------------------------------------------- focus
def test_focus_restores_original_styles(win):
    _add(win)
    _add(win, [(40, 0), (60, 0), (60, 10), (40, 10)], "B")
    before = [(it.brush().color().alpha(), it.pen().color().name())
              for it in win.view.room_items]
    win.table.selectRow(0)
    win.toggle_focus(True)
    assert win.view.room_items[1].brush().color().alpha() < before[1][0]
    win.toggle_focus(False)
    after = [(it.brush().color().alpha(), it.pen().color().name())
             for it in win.view.room_items]
    assert after == before


# ----------------------------------------------------------- colour by area
def test_colour_by_area_shows_legend(win):
    _add(win, SQUARE, "small")
    _add(win, [(40, 0), (80, 0), (80, 40), (40, 40)], "big")
    win.a_heatmap.setChecked(True)
    win.refresh_rooms()
    assert win.legend_dock.isVisible()
    assert win.legend.lo == pytest.approx(200.0)
    assert win.legend.hi == pytest.approx(1600.0)
    win.a_heatmap.setChecked(False)
    win.refresh_rooms()
    assert not win.legend_dock.isVisible()


def test_colour_by_area_is_deterministic(win):
    _add(win, SQUARE, "small")
    _add(win, [(40, 0), (80, 0), (80, 40), (40, 40)], "big")
    win.a_heatmap.setChecked(True)
    win.refresh_rooms()
    first = [it.brush().color().name() for it in win.view.room_items]
    win.refresh_rooms()
    second = [it.brush().color().name() for it in win.view.room_items]
    assert first == second


def test_colour_by_area_does_not_overwrite_room_colour(win):
    r = _add(win, SQUARE, "small")
    r.color = (10, 20, 30)
    win.a_heatmap.setChecked(True)
    win.refresh_rooms()
    assert r.color == (10, 20, 30)


# ----------------------------------------------------------- preview cleanup
def test_magic_preview_cleanup(win):
    win.view.show_magic_preview(SQUARE, seed=(10, 5))
    assert win.view._magic_preview
    win.view.clear_magic_preview()
    assert win.view._magic_preview == []
    assert win.view._seed_item is None


def test_reload_clears_magic_preview(win):
    win.view.show_magic_preview(SQUARE, seed=(10, 5))
    win.view.load(win.drawing)
    assert win.view._magic_preview == []


# ------------------------------------------------------------------- toggles
def test_snap_and_ortho_toggles(win):
    win.a_snap.setChecked(False)
    win.toggle_snap(False)
    assert win.view.snap_enabled is False
    win.a_snap.setChecked(True)
    win.toggle_snap(True)
    assert win.view.snap_enabled is True
    win.a_ortho.setChecked(True)
    win.toggle_ortho(True)
    assert win.view.ortho is True


def test_validation_report_runs(win, monkeypatch):
    _add(win)
    seen = {}
    monkeypatch.setattr(QMessageBox, "exec", lambda self: seen.setdefault("text", self.text()) or 0)
    win.show_validation_report()
    assert "Rooms: 1" in seen["text"]
