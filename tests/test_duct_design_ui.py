import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_network_export_has_icon_and_explains_disabled_state(qapp):
    from duct_design.qt_page import DuctDesignTab

    page = DuctDesignTab()
    try:
        assert not page.export_engineering_button.isEnabled()
        assert not page.export_engineering_button.icon().isNull()
        assert "calculate a current connected network" in page.export_engineering_button.toolTip().lower()
        assert not page.calculate_network_button.icon().isNull()
        assert not page.load_cart_network_button.icon().isNull()
    finally:
        page.close()


def test_duct_design_tab_calculates_and_renders_default_segment(qapp):
    from duct_design.qt_page import DuctDesignTab

    page = DuctDesignTab()
    assert page.segment_table.rowCount() == 1
    assert page.calculate() is True
    assert page.results_table.rowCount() == 1
    assert page.results_table.item(0, 0).text() == "S1"
    assert "independent segment" in page.status_label.text()
    page.max_velocity.setValue(page.max_velocity.value() - 100)
    assert page.results_table.rowCount() == 0
    assert "Inputs changed" in page.status_label.text()


def test_unexpected_engine_failure_is_reported_without_crashing(qapp, monkeypatch):
    import duct_design.qt_page as qt_page

    page = qt_page.DuctDesignTab()

    def fail_calculation(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(qt_page, "run_design", fail_calculation)
    monkeypatch.setattr(
        QMessageBox, "critical", staticmethod(lambda *args: QMessageBox.Ok)
    )
    assert page.calculate() is False
    assert "failed unexpectedly" in page.status_label.text()
    assert page.results_table.rowCount() == 0


def test_target_friction_mode_is_opt_in_and_exposes_only_target_controls(qapp):
    from duct_design.qt_page import DuctDesignTab

    page = DuctDesignTab()
    assert page.sizing_mode.currentText() == "Size by Constraints"
    assert page.target_friction_rate.isHidden()
    assert not page.target_friction_rate.isEnabled()
    assert page.max_friction.isEnabled()

    page.sizing_mode.setCurrentText("Target Friction")
    assert not page.target_friction_rate.isHidden()
    assert page.target_friction_rate.isEnabled()
    assert not page.target_friction_label.isHidden()
    assert not page.max_friction.isEnabled()
    assert page.target_friction_rate.minimum() > 0
    assert "optimization objective" in page.target_friction_rate.toolTip().lower()

    page.sizing_mode.setCurrentText("Size by Constraints")
    assert page.target_friction_rate.isHidden()
    assert page.max_friction.isEnabled()


def test_target_friction_calculates_each_segment_and_separates_actual_from_target(
    qapp, monkeypatch
):
    import duct_design.qt_page as qt_page

    page = qt_page.DuctDesignTab()
    page._add_segment_row(tag="S2", airflow=500, length=25, fitting_k=2)
    page.sizing_mode.setCurrentText("Target Friction")
    calls = []
    original = qt_page.search_target_friction

    def observe(request):
        result = original(request)
        calls.append((request, result))
        return result

    monkeypatch.setattr(qt_page, "search_target_friction", observe)
    assert page.calculate() is True
    assert len(calls) == 2
    assert page.results_table.rowCount() == 2
    assert page.results_table.columnCount() == 13
    assert page.results_table.horizontalHeaderItem(6).text().startswith("Actual friction")
    assert page.results_table.horizontalHeaderItem(7).text().startswith("Target friction")
    assert page.results_table.horizontalHeaderItem(8).text().startswith("Deviation")
    request, result = calls[0]
    assert page.results_table.item(0, 6).text() == f"{result.actual_friction_inwg_100ft:.4f}"
    assert page.results_table.item(0, 7).text() == f"{request.target_friction_inwg_100ft:.4f}"
    assert "closest target-friction candidate" in page.status_label.text()


def test_target_friction_error_clears_stale_results(qapp, monkeypatch):
    import duct_design.qt_page as qt_page

    page = qt_page.DuctDesignTab()
    assert page.calculate() is True
    page.sizing_mode.setCurrentText("Target Friction")

    def fail_search(_request):
        raise qt_page.DuctDesignCalculationError("no candidate")

    monkeypatch.setattr(qt_page, "search_target_friction", fail_search)
    monkeypatch.setattr(
        QMessageBox, "warning", staticmethod(lambda *args: QMessageBox.Ok)
    )
    assert page.calculate() is False
    assert page.results_table.rowCount() == 0
    assert "no candidate" in page.status_label.text()


def test_main_window_registers_duct_design_page(qapp):
    import main
    import ui_shell

    window = main.App()
    assert ui_shell.P_DUCT == 6
    assert window.stack.count() == len(ui_shell.PAGES) == 9
    assert window.stack.widget(ui_shell.P_DUCT) is window.duct_design_page
    assert ui_shell.PAGES[ui_shell.P_DUCT] == "Duct Design"



def test_cart_integrated_network_snapshot_survives_project_roundtrip(qapp):
    from duct_design.qt_page import DuctDesignTab

    page = DuctDesignTab()
    page.set_selection_cart({
        "SYS-1": {
            "indoor_model": "AHU-1",
            "equipment_airflow_cfm": 1000,
            "airflow_esp_inwg": 0.5,
            "duct_length_ft": 30,
            "room_id": "ROOM-1",
            "duct_width_in": 12,
            "duct_height_in": 12,
            "diffuser_selection": {
                "status": "selected",
                "airflow_per_diffuser_cfm": 1000,
                "quantity": 1,
            },
        }
    })
    assert page.calculate_cart_network(show_dialog=False) is True
    saved = page.to_project_data()
    assert saved["result_snapshot"] is None
    assert saved["cart_result_snapshot"]["status"] == "CURRENT"
    assert saved["cart_result_snapshot"]["result"]["allocated_airflow_cfm"] == 1000

    reopened = DuctDesignTab()
    assert reopened.restore_project_data(saved) is True
    restored = reopened.to_project_data()["cart_result_snapshot"]
    assert restored["status"] == "HISTORICAL_UNVERIFIED"
    assert restored["result"]["allocated_airflow_cfm"] == 1000
    assert reopened._engineering_result is None
    assert not reopened.export_engineering_button.isEnabled()



def test_roughness_material_and_condition_controls_select_exact_catalog_value(
    qapp, monkeypatch
):
    from duct_design.catalog import DuctCatalogRepository
    from duct_design.qt_page import DuctDesignTab

    monkeypatch.setattr(
        DuctCatalogRepository,
        "list_duct_roughness",
        lambda self: (
            {"material": "Galvanized steel", "condition": "Smooth, new", "roughness_mm": 0.15},
            {"material": "Galvanized steel", "condition": "Poor / aged", "roughness_mm": 0.30},
        ),
    )
    page = DuctDesignTab()
    try:
        assert page.roughness_material_combo.currentText() == "Custom roughness (mm)"
        assert page.roughness.isEnabled()

        page.roughness_material_combo.setCurrentText("Galvanized steel")
        assert not page.roughness.isEnabled()
        assert page.roughness_condition_combo.isEnabled()
        assert page.roughness_condition_combo.count() == 3
        assert page.roughness_condition_combo.currentIndex() == 0

        page.roughness_condition_combo.setCurrentText("Poor / aged")
        options = page._options()
        assert options.roughness_material == "Galvanized steel"
        assert options.roughness_condition == "Poor / aged"
        saved = page.to_project_data()
        reopened = DuctDesignTab()
        try:
            assert reopened.restore_project_data(saved) is True
            assert reopened.roughness_material_combo.currentText() == "Galvanized steel"
            assert reopened.roughness_condition_combo.currentText() == "Poor / aged"
        finally:
            reopened.close()

        page.roughness_material_combo.setCurrentIndex(0)
        assert page.roughness.isEnabled()
        assert page._options().roughness_material is None
        assert page._options().roughness_condition is None
        assert page._options().roughness_mm == pytest.approx(0.09)
    finally:
        page.close()
