import os

import pytest


@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _room_dict(w=6.0, l=4.0):
    return {
        "name": "R", "height": 2.8, "wall_thickness": 0.2, "openings": [],
        "diffusers": [
            {"id": "a", "tag": "D1", "x_m": 1.5, "y_m": 1.0},
            {"id": "b", "tag": "D2", "x_m": 4.5, "y_m": 1.0},
            {"id": "c", "tag": "D3", "x_m": 1.5, "y_m": 3.0},
            {"id": "d", "tag": "D4", "x_m": 4.5, "y_m": 3.0},
        ],
        "walls": [{"length": w, "angle": 0.0}, {"length": l, "angle": 90.0},
                  {"length": w, "angle": 180.0}, {"length": l, "angle": 270.0}],
    }


def _move_to(plan, world):
    """Deliver a real mouse-move event (QTest.mouseMove needs a shown widget)."""
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    point = plan.to_screen(world)
    plan.mouseMoveEvent(QMouseEvent(
        QEvent.MouseMove, QPointF(point), QPointF(point),
        Qt.NoButton, Qt.NoButton, Qt.NoModifier))


def _click(plan, world):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    point = plan.to_screen(world)
    _move_to(plan, world)
    for kind, method in ((QEvent.MouseButtonPress, plan.mousePressEvent),
                         (QEvent.MouseButtonRelease, plan.mouseReleaseEvent)):
        method(QMouseEvent(kind, QPointF(point), QPointF(point), Qt.LeftButton,
                           Qt.LeftButton, Qt.NoModifier))


def _dialog(qapp, dims="890 x 210 x 635"):
    from room_designer import RoomDesignerDialog
    return RoomDesignerDialog(
        room_data=_room_dict(), indoor_unit_dims=dims, indoor_unit_model="FXSQ")


def test_dialog_uses_catalog_dims_for_unit_footprint(qapp):
    dlg = _dialog(qapp)
    try:
        assert (dlg.indoor_unit_footprint.width_m, dlg.indoor_unit_footprint.depth_m) == (
            0.89, 0.635)
        assert dlg.plan.unit_footprint == dlg.indoor_unit_footprint
    finally:
        dlg.done(0)


def test_auto_button_places_unit_and_it_survives_save(qapp):
    from room_designer import Room
    dlg = _dialog(qapp)
    try:
        dlg.btn_unit_auto.click()
        assert len(dlg.room.indoor_units) == 1
        assert dlg.room.indoor_units[0].mode == "auto"
        assert dlg.room.indoor_units[0].model == "FXSQ"
        saved = dlg.get_result_data()["room_dict"]
        restored = Room.from_dict(saved)
        assert restored.indoor_units[0].x_m == dlg.room.indoor_units[0].x_m
        assert restored.validate_indoor_units() == []
    finally:
        dlg.done(0)


def test_auto_button_twice_moves_instead_of_duplicating(qapp):
    dlg = _dialog(qapp)
    try:
        dlg.btn_unit_auto.click()
        dlg.btn_unit_auto.click()
        assert len(dlg.room.indoor_units) == 1
    finally:
        dlg.done(0)


def test_manual_click_places_unit_at_cursor(qapp):
    dlg = _dialog(qapp)
    try:
        dlg.btn_unit_manual.click()
        assert dlg.plan.mode == "PLACE_UNIT"
        _click(dlg.plan, (3.0, 2.0))
        assert len(dlg.room.indoor_units) == 1
        unit = dlg.room.indoor_units[0]
        assert unit.mode == "manual"
        assert abs(unit.x_m - 3.0) <= 0.15 and abs(unit.y_m - 2.0) <= 0.15
        assert dlg.plan.mode == "SELECT"
    finally:
        dlg.done(0)


def test_manual_click_on_invalid_spot_is_rejected_and_mode_kept(qapp):
    dlg = _dialog(qapp)
    try:
        dlg.btn_unit_manual.click()
        _click(dlg.plan, (1.5, 1.0))  # exactly on diffuser D1
        assert dlg.room.indoor_units == []
        assert dlg.plan.mode == "PLACE_UNIT"
        assert "diffuser" in dlg.lbl_cmd_info.text()
    finally:
        dlg.done(0)


def test_rotate_key_toggles_preview_rotation(qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    dlg = _dialog(qapp)
    try:
        dlg.btn_unit_manual.click()
        assert dlg.plan.unit_rotation == 0
        QTest.keyClick(dlg.plan, Qt.Key_R)
        assert dlg.plan.unit_rotation == 90
    finally:
        dlg.done(0)


def test_auto_failure_reports_without_changing_room(qapp, monkeypatch):
    import room_designer
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    dlg = _dialog(qapp, dims="5000 x 300 x 5000")  # far larger than the room
    try:
        dlg.btn_unit_auto.click()
        assert dlg.room.indoor_units == []
        assert room_designer.UnitPlacementStatus.NO_FEASIBLE_LOCATION
    finally:
        dlg.done(0)


def test_drag_moves_unit_and_invalid_drag_keeps_last_valid(qapp):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    dlg = _dialog(qapp)
    try:
        dlg.btn_unit_auto.click()
        plan = dlg.plan
        unit = dlg.room.indoor_units[0]
        start = (unit.x_m, unit.y_m)
        _move_to(plan, start)
        point = plan.to_screen(start)
        plan.mousePressEvent(QMouseEvent(
            QEvent.MouseButtonPress, QPointF(point), QPointF(point),
            Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        assert plan._drag_unit_idx == 0
        target = plan.to_screen((3.0, 2.0))
        plan.mouseMoveEvent(QMouseEvent(
            QEvent.MouseMove, QPointF(target), QPointF(target),
            Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
        valid_pos = (unit.x_m, unit.y_m)
        outside = plan.to_screen((20.0, 20.0))
        plan.mouseMoveEvent(QMouseEvent(
            QEvent.MouseMove, QPointF(outside), QPointF(outside),
            Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
        assert (unit.x_m, unit.y_m) == valid_pos
        plan.mouseReleaseEvent(QMouseEvent(
            QEvent.MouseButtonRelease, QPointF(target), QPointF(target),
            Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
        assert plan._drag_unit_idx is None
        assert dlg.room.validate_indoor_units() == []
    finally:
        dlg.done(0)
