import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QScrollArea


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_workflow_navigation_scrolls_without_clipping_labels(qapp):
    import main

    window = main.App()
    try:
        workflow = window.findChild(QScrollArea, "workflow")
        assert workflow is not None
        assert workflow.horizontalScrollBarPolicy().name == "ScrollBarAsNeeded"
        assert [button.text().lstrip("●○✓⚠ ").replace("&&", "&")
                for button in window.step_btns] == [
            "HAP Input", "Systems", "Equipment Selection", "Selection Cart",
            "Energy & Cost", "Diffuser Selection", "Duct Design", "CAD Import",
            "Reports",
        ]
        assert workflow.widget().sizeHint().width() > workflow.viewport().width()
    finally:
        window.close()


def test_room_designer_action_buttons_follow_room_state(qapp):
    from room_designer import RoomDesignerDialog, Wall

    dialog = RoomDesignerDialog(room_data={
        "name": "Empty", "height": 2.8, "wall_thickness": 0.2,
        "walls": [], "openings": [], "diffusers": [], "returns": [],
        "dampers": [], "indoor_units": [],
    })
    try:
        assert not dialog.btn_del_wall.isEnabled()
        assert not dialog.btn_del_selected.isEnabled()
        assert not dialog.btn_export_dxf.isEnabled()
        assert not dialog.btn_apply.isEnabled()

        dialog.add_manual_wall()
        assert not dialog.btn_del_wall.isEnabled()
        assert not dialog.btn_export_dxf.isEnabled()
        assert dialog.btn_clear.isEnabled()

        dialog.room.walls = [
            Wall(4.0, 0.0), Wall(4.0, 90.0),
            Wall(4.0, 180.0), Wall(4.0, 270.0),
        ]
        dialog.update_ui_from_room()
        assert dialog.btn_export_dxf.isEnabled()
        assert dialog.btn_apply.isEnabled()
        assert dialog.btn_auto_dist.isEnabled()
        dialog.table.selectRow(0)
        assert dialog.btn_del_wall.isEnabled()
        assert dialog.btn_del_selected.isEnabled()
    finally:
        dialog.done(0)
