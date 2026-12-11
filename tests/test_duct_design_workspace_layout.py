import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_duct_design_workspaces_are_separated_and_scope_is_explicit(qapp):
    from duct_design.qt_page import DuctDesignTab

    page = DuctDesignTab()
    try:
        assert page.workspace_tabs.count() == 3
        assert page.workspace_tabs.tabText(0) == "Project Networks"
        assert page.workspace_tabs.tabText(1) == "Manual Network (Advanced)"
        assert page.workspace_tabs.tabText(2) == "Independent Sizing"
        assert page.load_cart_network_button.text() == "Preview Selection Cart"
        assert page.calculate_network_button.text() == "Calculate Manual Network"
        assert page.project_network_workspace.objectName() == "projectDuctNetworkWorkspace"
        assert page.roughness_provenance_label.objectName() == "ductRoughnessProvenance"
        assert "user-supplied value" in page.roughness_provenance_label.text()
        assert "review-only preview" in page.network_workspace.findChildren(QLabel)[0].text()
        assert "Independent sizing only" in page.sizing_workspace.findChildren(QLabel)[0].text()
    finally:
        page.close()


def test_roughness_catalog_selection_displays_exact_source_provenance(qapp):
    from duct_design.qt_page import DuctDesignTab

    page = DuctDesignTab()
    try:
        if not page._roughness_records:
            pytest.skip("The test database has no imported roughness records.")
        record = page._roughness_records[0]
        page.roughness_material_combo.setCurrentText(record["material"])
        page.roughness_condition_combo.setCurrentText(record["condition"])
        text = page.roughness_provenance_label.text()
        assert str(record["roughness_mm"]) in text
        assert str(record["source_workbook"]) in text
        assert str(record["source_sha256"]) in text
    finally:
        page.close()
