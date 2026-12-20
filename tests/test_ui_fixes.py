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
    }, return_spec_provider=lambda _layout: None)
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
        assert not dialog.btn_apply.isEnabled()
        assert "No diffuser candidate" in dialog.btn_apply.toolTip()
        assert dialog.btn_auto_dist.isEnabled()
        dialog.table.selectRow(0)
        assert dialog.btn_del_wall.isEnabled()
        assert dialog.btn_del_selected.isEnabled()
    finally:
        dialog.done(0)

def test_room_designer_shows_unresolved_return_notice_and_blocks_dxf_export(qapp):
    from room_designer import RoomDesignerDialog, Wall

    def unavailable_return_spec(_layout):
        raise ValueError("Automatic Return CCD selection is unavailable")

    dialog = RoomDesignerDialog(
        room_data={
            "name": "Return unavailable",
            "height": 2.8,
            "wall_thickness": 0.2,
            "walls": [
                {"length": 4.0, "angle": 0.0},
                {"length": 4.0, "angle": 90.0},
                {"length": 4.0, "angle": 180.0},
                {"length": 4.0, "angle": 270.0},
            ],
            "openings": [],
            "diffusers": [],
            "returns": [],
            "dampers": [],
            "indoor_units": [],
        },
        return_spec_provider=unavailable_return_spec,
    )
    try:
        assert not dialog.btn_export_dxf.isEnabled()
        assert "Automatic return diffuser selection is unavailable" in dialog.lbl_warn.text()
        result = dialog.get_result_data()
        assert result["return_layout_status"] == "UNRESOLVED"
        assert result["return_notices"]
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


def test_status_bar_message_elides_to_available_width_and_keeps_full_tooltip(qapp):
    import ui_shell

    label = ui_shell.StatusLabel()
    full_message = (
        "Optional components unavailable: PyVista/VTK 3D room view is unavailable; "
        "related features are disabled. Tesseract OCR is unavailable."
    )
    normalized_message = full_message
    label.resize(180, 24)
    label.setText(full_message)
    label.show()
    qapp.processEvents()

    assert label.text() != full_message
    assert label.text().endswith("…")
    assert label.toolTip() == full_message
    assert label.sizePolicy().horizontalPolicy().name == "Ignored"

    label.resize(1600, 24)
    qapp.processEvents()
    assert label.text() == normalized_message
    assert label.toolTip() == full_message


def test_catalog_status_indicator_uses_compact_summary_and_full_tooltip(qapp):
    from types import SimpleNamespace

    import main
    from catalog_verification import CatalogVerificationResult, VerificationStatus
    from PySide6.QtWidgets import QLabel

    indicator = QLabel()
    app = SimpleNamespace(catalog_status_indicator=indicator)
    results = (
        CatalogVerificationResult(
            catalog_id="qdmt", manufacturer="QDMT",
            status=VerificationStatus.MATCH,
            message="Source and database fingerprints match.", sources=(),
        ),
        CatalogVerificationResult(
            catalog_id="miraco", manufacturer="Miraco",
            status=VerificationStatus.SOURCE_CHANGED,
            message="Workbook differs from the recorded import.",
            sources=(), details=("Review the updated workbook.",),
        ),
        CatalogVerificationResult(
            catalog_id="rooftop", manufacturer="Carrier",
            status=VerificationStatus.DATABASE_PROVENANCE_MISSING,
            message="No historical source fingerprint is available.", sources=(),
        ),
    )

    main.App._on_catalog_verification_done(app, results)
    assert indicator.text() == "Catalogs: 1/3 OK · 2 review"
    tooltip = indicator.toolTip()
    assert "QDMT — MATCH" in tooltip
    assert "MIRACO — SOURCE_CHANGED" in tooltip
    assert "Review the updated workbook." in tooltip
    assert "ROOFTOP — DATABASE_PROVENANCE_MISSING" in tooltip
    assert "#fbbf24" in indicator.styleSheet()

    verified = tuple(
        CatalogVerificationResult(
            catalog_id=catalog_id, manufacturer=catalog_id,
            status=VerificationStatus.MATCH, message="Verified.", sources=(),
        )
        for catalog_id in ("qdmt", "miraco", "rooftop")
    )
    main.App._on_catalog_verification_done(app, verified)
    assert indicator.text() == "Catalogs: 3 verified"
    assert "#86efac" in indicator.styleSheet()


def test_catalog_status_indicator_error_keeps_details_in_tooltip(qapp):
    from types import SimpleNamespace

    import main
    from PySide6.QtWidgets import QLabel

    indicator = QLabel()
    app = SimpleNamespace(catalog_status_indicator=indicator)
    main.App._on_catalog_verification_error(app, "database is locked")
    assert indicator.text() == "Catalogs: error"
    assert "database is locked" in indicator.toolTip()
    assert "#fbbf24" in indicator.styleSheet()



def test_all_workflow_pages_remain_reachable_and_equipment_layout_is_balanced(qapp):
    import main
    import ui_shell
    from PySide6.QtWidgets import QSplitter

    window = main.App()
    try:
        window.resize(1360, 820)
        window.show()
        qapp.processEvents()

        assert window.stack.count() == len(ui_shell.PAGES) == 9
        for index in range(window.stack.count()):
            ui_shell.go_page(window, index)
            qapp.processEvents()
            assert window.stack.currentIndex() == index
            assert window.stack.currentWidget() is not None

        workflow = window.findChild(QScrollArea, "workflow")
        assert workflow is not None
        assert all(
            button.minimumWidth()
            >= button.fontMetrics().horizontalAdvance(
                ui_shell.PAGES[index]) + 54
            for index, button in enumerate(window.step_btns)
        )

        ui_shell.go_page(window, ui_shell.P_EQ)
        qapp.processEvents()
        splitters = window.stack.currentWidget().findChildren(QSplitter)
        equipment_splitter = next(
            splitter for splitter in splitters
            if splitter.orientation().name == "Horizontal"
            and splitter.count() == 2
        )
        assert not equipment_splitter.childrenCollapsible()
        assert equipment_splitter.widget(0).minimumWidth() >= 310
        assert equipment_splitter.widget(1).minimumWidth() >= 460

        assert window.p3_table.minimumHeight() >= 110
        assert window.p3_saved_table.minimumHeight() >= 90
        panel_layout = window.p3_table.parentWidget().layout()
        assert panel_layout.stretch(panel_layout.indexOf(window.p3_table)) == 3
        saved_layout = window.p3_saved_table.parentWidget().layout()
        assert saved_layout.stretch(saved_layout.indexOf(window.p3_saved_table)) == 2

        ui_shell.go_page(window, ui_shell.P_HAP)
        qapp.processEvents()
        assert window.preview.maximumHeight() <= 300
    finally:
        window.close()



def test_all_workflow_pages_and_duct_subtabs_have_vertical_scroll(qapp):
    import main
    import ui_shell
    from PySide6.QtWidgets import QScrollArea

    window = main.App()
    try:
        screen = qapp.primaryScreen().availableGeometry()
        window.resize(min(1024, screen.width()), min(768, screen.height()))
        window.show()
        qapp.processEvents()

        assert window.minimumWidth() <= min(1024, screen.width())
        assert window.minimumHeight() <= min(768, screen.height())
        if window.width() < 1200:
            assert not window._sidebar_visible
            assert window.sidebar_frame.isHidden()
        assert window.stack.count() == len(ui_shell.PAGES) == 9
        assert window.stack.widget(ui_shell.P_DUCT) is window.duct_design_page
        assert all(
            isinstance(window.stack.widget(index), QScrollArea)
            for index in range(window.stack.count())
            if index != ui_shell.P_DUCT
        )

        ui_shell.go_page(window, ui_shell.P_DIFF)
        qapp.processEvents()
        results_scroll = window.findChild(QScrollArea, "diffuserResultsScroll")
        assert results_scroll is not None
        assert results_scroll.widget() is not None
        assert results_scroll.verticalScrollBarPolicy().name == "ScrollBarAsNeeded"

        tabs = window.duct_design_page.workspace_tabs
        assert tabs.count() == 3
        assert all(
            isinstance(tabs.widget(index), QScrollArea)
            for index in range(tabs.count())
        )
        assert [tabs.tabText(index) for index in range(tabs.count())] == [
            "Project Networks", "Manual Network (Advanced)", "Independent Sizing",
        ]
    finally:
        window.close()
