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
    import ui_shell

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
        assert all(not button.icon().isNull() for button in window.step_btns)
        assert ui_shell.WORKFLOW_ICONS["Equipment Selection"] == "rooftop_unit"
        assert ui_shell.WORKFLOW_ICONS["Diffuser Selection"] == "diffuser"
        assert ui_shell.WORKFLOW_ICONS["HAP Input"] == "hap_report"
        assert ui_shell.WORKFLOW_ICONS["Reports"] == "export"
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
        assert "valid closed room boundary" in dialog.btn_apply.toolTip()
        assert "select a wall" in dialog.btn_del_wall.toolTip().lower()
        assert not dialog.btn_indoor_unit.icon().isNull()
        assert not dialog.btn_auto_dist.icon().isNull()
        assert not dialog.btn_export_dxf.icon().isNull()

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

def test_sidebar_toggle_button_menu_shortcut_and_preference(qapp):
    import main
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QToolButton

    settings = QSettings("AliBarakat", "HVAC Duct DX")
    visible_key = "ui/sidebar_visible"
    width_key = "ui/sidebar_width"
    previous_visible = settings.value(visible_key, None)
    previous_width = settings.value(width_key, None)
    had_visible = settings.contains(visible_key)
    had_width = settings.contains(width_key)
    settings.setValue(visible_key, True)
    settings.setValue(width_key, 300)
    settings.sync()

    window = main.App()
    try:
        window.resize(1400, 900)
        window.show()
        qapp.processEvents()

        button = window.findChild(QToolButton, "sidebarToggle")
        action = window.sidebar_toggle_action
        original_stack = window.stack
        assert button is not None
        from PySide6.QtWidgets import QFrame
        header = window.findChild(QFrame, "header")
        assert header is not None
        assert header.layout().itemAt(0).widget() is button
        assert button.toolButtonStyle() == Qt.ToolButtonIconOnly
        assert not button.icon().isNull()
        assert button.accessibleName() == "Toggle project sidebar"
        assert action.text() == "Hide Project Sidebar"
        assert action.isCheckable()
        assert action.isChecked()
        assert window._sidebar_visible
        assert not window.sidebar_frame.isHidden()

        button.click()
        qapp.processEvents()
        assert not window._sidebar_visible
        assert window.sidebar_frame.isHidden()
        assert not action.isChecked()
        assert action.text() == "Show Project Sidebar"
        assert settings.value(visible_key, type=bool) is False

        action.trigger()
        qapp.processEvents()
        assert window._sidebar_visible
        assert not window.sidebar_frame.isHidden()
        assert action.isChecked()
        assert action.text() == "Hide Project Sidebar"

        QTest.keyClick(window, Qt.Key_B, Qt.ControlModifier)
        qapp.processEvents()
        assert not window._sidebar_visible
        assert not action.isChecked()
        assert window.stack is original_stack
    finally:
        window.close()
        if had_visible:
            settings.setValue(visible_key, previous_visible)
        else:
            settings.remove(visible_key)
        if had_width:
            settings.setValue(width_key, previous_width)
        else:
            settings.remove(width_key)
        settings.sync()
