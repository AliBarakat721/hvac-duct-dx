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

def test_unmapped_return_grille_can_only_be_mapped_to_matching_return_terminal(qapp, monkeypatch):
    import duct_design.project_network_workspace as workspace_module
    from duct_design.qt_page import DuctDesignTab

    page = DuctDesignTab()
    requests = []
    page.return_mapping_requested.connect(lambda *args: requests.append(args))
    page.set_project_network_state({
        "networks": {
            "RET-1": {
                "system_id": "SYS-1",
                "network": {
                    "network_id": "RET-1",
                    "network_type": "RETURN",
                    "nodes": [{"node_id": "RN1", "node_type": "TERMINAL"}],
                    "segments": [],
                    "terminals": [{
                        "terminal_id": "TR-1",
                        "node_id": "RN1",
                        "room_id": "ROOM-1",
                        "required_airflow_cfm": 350.0,
                    }],
                },
                "result_snapshot": {
                    "dependency_status": "CURRENT",
                    "input_fingerprint": "input",
                    "result_fingerprint": "result",
                    "network_result": {
                        "calculation_status": "COMPLETE",
                        "validation": {"is_valid": True},
                    },
                },
            },
        },
        "return_terminals": [{
            "return_grille_id": "RG-1",
            "project_room_id": "ROOM-1",
            "system_id": "SYS-1",
            "return_airflow": 350.0,
            "return_airflow_unit": "CFM",
            "return_airflow_cfm": 350.0,
            "network_id": None,
            "terminal_id": None,
        }],
    }, {})
    tree = page.project_network_workspace.network_tree
    unmapped_group = next(
        tree.topLevelItem(i)
        for i in range(tree.topLevelItemCount())
        if tree.topLevelItem(i).text(0).startswith("Unmapped return records")
    )
    tree.setCurrentItem(unmapped_group.child(0))
    assert page.project_network_workspace.map_return_button.isEnabled()

    monkeypatch.setattr(
        workspace_module.QInputDialog,
        "getItem",
        lambda _parent, _title, _label, items, *_args: (items[0], True),
    )
    page.project_network_workspace.map_return_button.click()
    assert requests == [("SYS-1", "RG-1", "RET-1", "TR-1")]
    page.close()

def test_missing_cad_terminal_mapping_exposes_remove_action(qapp):
    from duct_design.qt_page import DuctDesignTab

    page = DuctDesignTab()
    requests = []
    page.relationship_removal_requested.connect(requests.append)
    page.set_project_network_state(
        {"networks": {}},
        {"relationships": [{
            "relationship_id": "REL-MISSING-1",
            "relationship_type": "ROOM_TERMINAL",
            "status": "STALE",
            "stale_reasons": ["source_entity_missing_from_revision"],
            "room_id": "ROOM-1",
            "system_id": "SYS-1",
            "terminal_id": "TERM-1",
            "air_terminal_id": "DIFF-1",
            "air_terminal_kind": "diffuser",
            "cad_handle": "A1",
        }]},
    )
    tree = page.project_network_workspace.network_tree
    review_group = tree.topLevelItem(0)
    relationship_item = review_group.child(0)
    tree.setCurrentItem(relationship_item)
    assert page.project_network_workspace.remove_mapping_button.isEnabled()
    page.project_network_workspace.remove_mapping_button.click()
    assert requests == ["REL-MISSING-1"]
    page.close()

