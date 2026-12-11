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
        assert page._roughness_records, "The built test database must include roughness catalog records."
        record = page._roughness_records[0]
        page.roughness_material_combo.setCurrentText(record["material"])
        page.roughness_condition_combo.setCurrentText(record["condition"])
        text = page.roughness_provenance_label.text()
        assert str(record["roughness_mm"]) in text
        assert str(record["source_workbook"]) in text
        assert str(record["source_sha256"]) in text
    finally:
        page.close()

def test_project_network_relationship_confirmation_signal_is_forwarded(qapp):
    from duct_design.qt_page import DuctDesignTab

    page = DuctDesignTab()
    requests = []
    page.relationship_resolution_requested.connect(requests.append)
    try:
        page.set_project_network_state(
            {"networks": {}},
            {"relationships": [{
                "relationship_id": "REL-STALE-1",
                "relationship_type": "ROOM_TERMINAL",
                "status": "STALE",
                "stale_reasons": ["source_revision_changed"],
                "room_id": "ROOM-1",
                "system_id": "SYS-1",
                "network_id": "SUP-1",
                "terminal_id": "TERM-1",
                "air_terminal_id": "DIFF-1",
                "cad_handle": "A1",
            }]},
        )
        tree = page.project_network_workspace.network_tree
        review_group = tree.topLevelItem(0)
        assert "Relationship review" in review_group.text(0)
        relationship_item = review_group.child(0)
        tree.setCurrentItem(relationship_item)
        assert page.project_network_workspace.confirm_mapping_button.isEnabled()
        page.project_network_workspace.confirm_mapping_button.click()
        assert requests == ["REL-STALE-1"]
    finally:
        page.close()

