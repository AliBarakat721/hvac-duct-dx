import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_project_network_workspace_shows_canonical_topology_and_missing_pressure(qapp):
    from duct_design.project_network_workspace import ProjectNetworkWorkspace

    widget = ProjectNetworkWorkspace()
    try:
        widget.set_project_state({
            "networks": {
                "SUP-1": {
                    "system_id": "SYS-1",
                    "network": {
                        "network_id": "SUP-1",
                        "network_type": "SUPPLY",
                        "source_node_id": "N0",
                        "nodes": [
                            {"node_id": "N0", "node_type": "SOURCE"},
                            {"node_id": "N1", "node_type": "TERMINAL"},
                        ],
                        "segments": [{
                            "segment_id": "S1",
                            "start_node_id": "N0",
                            "end_node_id": "N1",
                            "length_ft": 20.0,
                            "airflow_cfm": None,
                            "width_in": None,
                            "height_in": None,
                            "fitting_k": 0.0,
                        }],
                        "terminals": [{
                            "terminal_id": "T1",
                            "node_id": "N1",
                            "room_id": "ROOM-1",
                            "required_airflow_cfm": 500.0,
                            "pressure_loss_inwg": None,
                        }],
                    },
                    "result_snapshot": {
                        "dependency_status": "CURRENT",
                        "input_fingerprint": "input-123",
                        "result_fingerprint": "result-123",
                        "mapped_room_ids": ["ROOM-1"],
                        "network_result": {
                            "calculation_status": "COMPLETE",
                            "network_pressure_status": "NOT_CALCULATED",
                            "validation": {"is_valid": True},
                        },
                    },
                },
            },
        })
        assert widget.network_tree.topLevelItemCount() == 1
        network = widget.network_tree.topLevelItem(0)
        assert "SUPPLY" in network.text(0)
        assert network.text(1) == "CURRENT"
        assert network.childCount() == 7
        branch_group = network.child(2)
        assert "Terminal branches" in branch_group.text(0)
        assert "Branch to T1" in branch_group.child(0).text(0)
        assert branch_group.child(0).child(0).text(0).endswith("S1")
        assert "NOT CALCULATED" in widget.details.toPlainText()
        assert "not be interpreted as zero loss" in widget.details.toPlainText()
        assert "CURRENT: 1" in widget.summary_label.text()
    finally:
        widget.close()


def test_project_network_workspace_empty_state_is_explicit(qapp):
    from duct_design.project_network_workspace import ProjectNetworkWorkspace

    widget = ProjectNetworkWorkspace()
    try:
        widget.set_project_state({"networks": {}})
        assert widget.network_tree.topLevelItemCount() == 0
        assert "No canonical P4 networks" in widget.summary_label.text()
        assert "not promoted to canonical project networks" in widget.details.toPlainText()
    finally:
        widget.close()


def test_unmapped_return_terminal_is_visible_and_blocked(qapp):
    from duct_design.project_network_workspace import ProjectNetworkWorkspace

    widget = ProjectNetworkWorkspace()
    try:
        widget.set_project_state({
            "networks": {},
            "return_terminals": [{
                "return_grille_id": "RG-UNMAPPED",
                "project_room_id": "ROOM-1",
                "system_id": "SYS-1",
                "return_airflow": 400.0,
                "return_airflow_unit": "CFM",
                "network_id": None,
                "terminal_id": None,
            }],
        })
        assert widget.network_tree.topLevelItemCount() == 1
        group = widget.network_tree.topLevelItem(0)
        assert "Unmapped return records" in group.text(0)
        assert group.text(1) == "BLOCKED"
        assert group.childCount() == 1
        assert "cannot participate in a verified return pressure calculation" in (
            widget.details.toPlainText()
        )
    finally:
        widget.close()



def test_mapped_return_terminal_edit_emits_explicit_grille_update(monkeypatch, qapp):
    from PySide6.QtWidgets import QInputDialog
    from duct_design.project_network_workspace import ProjectNetworkWorkspace

    monkeypatch.setattr(
        QInputDialog,
        "getDouble",
        staticmethod(lambda *_args, **_kwargs: (420.0, True)),
    )
    widget = ProjectNetworkWorkspace()
    requests = []
    widget.return_airflow_edit_requested.connect(
        lambda system_id, grille_id, airflow: requests.append(
            (system_id, grille_id, airflow)
        )
    )
    try:
        widget.set_project_state({
            "networks": {
                "RET-1": {
                    "system_id": "SYS-1",
                    "network": {
                        "network_id": "RET-1",
                        "network_type": "RETURN",
                        "nodes": [{"node_id": "N1", "node_type": "TERMINAL"}],
                        "segments": [],
                        "terminals": [{
                            "terminal_id": "TR-1",
                            "node_id": "N1",
                            "room_id": "ROOM-1",
                            "required_airflow_cfm": 350.0,
                        }],
                    },
                    "result_snapshot": {"dependency_status": "CURRENT"},
                },
            },
            "return_terminals": [{
                "return_grille_id": "RG-1",
                "project_room_id": "ROOM-1",
                "system_id": "SYS-1",
                "return_airflow": 350.0,
                "return_airflow_cfm": 350.0,
                "return_airflow_unit": "CFM",
                "network_id": "RET-1",
                "terminal_id": "TR-1",
            }],
        })
        network = widget.network_tree.topLevelItem(0)
        return_item = network.child(5).child(0)
        widget.network_tree.setCurrentItem(return_item)
        assert widget.edit_return_button.isEnabled()
        widget.edit_return_button.click()
        assert requests == [("SYS-1", "RG-1", 420.0)]
    finally:
        widget.close()





def test_stale_cad_relationship_can_be_explicitly_reviewed(qapp):
    from duct_design.project_network_workspace import ProjectNetworkWorkspace

    widget = ProjectNetworkWorkspace()
    requests = []
    widget.relationship_resolution_requested.connect(requests.append)
    try:
        widget.set_project_state(
            {"networks": {}},
            {"relationships": [{
                "relationship_id": "REL-1",
                "relationship_type": "ROOM_TERMINAL",
                "status": "STALE",
                "room_id": "ROOM-1",
                "system_id": "SYS-1",
                "cad_handle": "H-1",
                "stale_reasons": ["source_entity_geometry_changed"],
            }]},
        )
        group = widget.network_tree.topLevelItem(0)
        relationship_item = group.child(0)
        widget.network_tree.setCurrentItem(relationship_item)
        assert widget.confirm_mapping_button.isEnabled()
        widget.confirm_mapping_button.click()
        assert requests == ["REL-1"]
    finally:
        widget.close()


def test_missing_cad_source_relationship_cannot_be_confirmed(qapp):
    from duct_design.project_network_workspace import ProjectNetworkWorkspace

    widget = ProjectNetworkWorkspace()
    requests = []
    widget.relationship_removal_requested.connect(requests.append)
    try:
        widget.set_project_state(
            {"networks": {}},
            {"relationships": [{
                "relationship_id": "REL-MISSING",
                "relationship_type": "room_terminal",
                "status": "STALE",
                "room_id": "ROOM-1",
                "terminal_id": "TERM-MISSING",
                "cad_handle": "H-MISSING",
                "stale_reasons": ["source_entity_missing_from_revision"],
            }]},
        )
        group = widget.network_tree.topLevelItem(0)
        widget.network_tree.setCurrentItem(group.child(0))
        assert not widget.confirm_mapping_button.isEnabled()
        assert widget.remove_mapping_button.isEnabled()
        widget.remove_mapping_button.click()
        assert requests == ["REL-MISSING"]
    finally:
        widget.close()


def test_stale_network_exposes_recalculation_action(qapp):
    from duct_design.project_network_workspace import ProjectNetworkWorkspace

    widget = ProjectNetworkWorkspace()
    requests = []
    widget.network_recalculation_requested.connect(requests.append)
    try:
        widget.set_project_state({
            "networks": {
                "SUP-STALE": {
                    "network": {
                        "network_id": "SUP-STALE",
                        "network_type": "SUPPLY",
                        "nodes": [],
                        "segments": [],
                        "terminals": [],
                    },
                    "result_snapshot": {
                        "dependency_status": "STALE",
                        "stale_reason": "Room geometry changed.",
                    },
                },
            },
        })
        network = widget.network_tree.topLevelItem(0)
        widget.network_tree.setCurrentItem(network)
        assert widget.recalculate_network_button.isEnabled()
        widget.recalculate_network_button.click()
        assert requests == ["SUP-STALE"]
    finally:
        widget.close()


def test_fitting_evidence_displays_catalog_validity_and_source(monkeypatch, qapp):
    from duct_design.catalog import DuctCatalogRepository
    from duct_design.project_network_workspace import ProjectNetworkWorkspace

    monkeypatch.setattr(
        DuctCatalogRepository,
        "list_fitting_coefficients",
        lambda _self: ({
            "fitting_id": "COEF-1",
            "validity": "PROVISIONAL",
            "k_raw": "0.5",
            "k_value": 0.5,
            "notes": "Catalog-only screening value",
            "source_workbook": "fittings.xlsx",
            "source_sheet": "Elbows",
            "source_row": 12,
            "source_sha256": "catalog-sha",
        },),
    )
    widget = ProjectNetworkWorkspace()
    try:
        widget.set_project_state({
            "networks": {
                "SUP-1": {
                    "network": {
                        "network_id": "SUP-1",
                        "network_type": "SUPPLY",
                        "nodes": [],
                        "segments": [],
                        "terminals": [],
                    },
                    "result_snapshot": {
                        "dependency_status": "CURRENT",
                        "fitting_results": [{
                            "segment_id": "S1",
                            "fitting_results": [{
                                "fitting_id": "F1",
                                "coefficient_id": "COEF-1",
                                "fitting_type": "ELBOW",
                                "k": 0.5,
                                "status": "COMPLETE",
                                "reference_velocity": "UPSTREAM",
                                "reference_velocity_fpm": 900.0,
                                "pressure_loss_inwg": 0.03,
                                "coefficient_source": "CATALOG_REFERENCE",
                                "source_reference": "fittings.xlsx:Elbows row 12",
                                "source_document": "fittings.xlsx",
                                "source_page": "12",
                                "applicability_status": "UNVERIFIED",
                                "applicability_reasons": ["Provisional coefficient"],
                                "uncertainty_status": "UNAVAILABLE",
                                "close_coupling_status": "NOT_EVALUATED",
                            }],
                        }],
                    },
                },
            },
        })
        network = widget.network_tree.topLevelItem(0)
        fitting_group = network.child(6)
        fitting_item = fitting_group.child(0)
        widget.network_tree.setCurrentItem(fitting_item)
        details = widget.details.toPlainText()
        assert "Catalog validity: PROVISIONAL" in details
        assert "Catalog workbook: fittings.xlsx" in details
        assert "Catalog SHA-256: catalog-sha" in details
        assert "Applicability: UNVERIFIED" in details
    finally:
        widget.close()


def test_failed_network_validation_is_blocked_even_when_dependencies_are_current(qapp):
    from duct_design.project_network_workspace import ProjectNetworkWorkspace

    widget = ProjectNetworkWorkspace()
    try:
        widget.set_project_state({
            "networks": {
                "SUP-INVALID": {
                    "network": {
                        "network_id": "SUP-INVALID",
                        "network_type": "SUPPLY",
                        "nodes": [],
                        "segments": [],
                        "terminals": [],
                    },
                    "result_snapshot": {
                        "dependency_status": "CURRENT",
                        "network_result": {
                            "calculation_status": "COMPLETE",
                            "validation": {"is_valid": False},
                        },
                    },
                },
            },
        })
        network = widget.network_tree.topLevelItem(0)
        assert network.text(1) == "BLOCKED"
        assert "failed engineering validation" in widget.details.toPlainText()
    finally:
        widget.close()

def test_current_dependency_without_result_or_fingerprints_is_blocked(qapp):
    from duct_design.project_network_workspace import ProjectNetworkWorkspace

    status, reason = ProjectNetworkWorkspace._status({
        "result_snapshot": {
            "dependency_status": "CURRENT",
            "network_result": {
                "calculation_status": "COMPLETE",
                "validation": {"is_valid": True},
            },
        }
    })
    assert status == "BLOCKED"
    assert "fingerprints" in reason



def test_project_network_workspace_opens_fitting_editor_and_emits_saved_inputs(monkeypatch, qapp):
    import duct_design.fitting.qt_dialog as fitting_dialog
    from duct_design.project_network_workspace import ProjectNetworkWorkspace

    class FakeFittingEditor:
        Accepted = 1

        def __init__(self, _network, _fittings, *, parent=None):
            self.fittings = ()

        def exec(self):
            return self.Accepted

    monkeypatch.setattr(fitting_dialog, "FittingInputEditorDialog", FakeFittingEditor)
    widget = ProjectNetworkWorkspace()
    requests = []
    widget.fitting_inputs_edit_requested.connect(
        lambda network_id, fittings: requests.append((network_id, fittings))
    )
    try:
        widget.set_project_state({
            "networks": {
                "SUP-1": {
                    "system_id": "SYS-1",
                    "network": {
                        "network_id": "SUP-1",
                        "network_type": "SUPPLY",
                        "source_node_id": "SOURCE",
                        "nodes": [],
                        "segments": [{
                            "segment_id": "S1",
                            "start_node_id": "SOURCE",
                            "end_node_id": "TERM",
                            "length_ft": 20.0,
                            "fitting_k": 0.0,
                        }],
                        "terminals": [],
                    },
                    "result_snapshot": {
                        "dependency_status": "CURRENT",
                        "input_fingerprint": "input",
                        "result_fingerprint": "result",
                        "network_result": {
                            "calculation_status": "COMPLETE",
                            "validation": {"is_valid": True},
                            "segments": [],
                        },
                        "provenance": {
                            "calculation_inputs": {"fittings": []},
                        },
                    },
                },
            },
        })
        network_item = widget.network_tree.topLevelItem(0)
        widget.network_tree.setCurrentItem(network_item)
        assert widget.edit_fittings_button.isEnabled()
        widget.edit_fittings_button.click()
        assert requests == [("SUP-1", ())]
    finally:
        widget.close()


def test_flat_p4_fitting_results_render_saved_ashrae_provenance(monkeypatch, qapp):
    from duct_design.catalog import DuctCatalogRepository
    from duct_design.project_network_workspace import ProjectNetworkWorkspace

    monkeypatch.setattr(
        DuctCatalogRepository,
        "list_fitting_coefficients",
        lambda _self: (),
    )
    widget = ProjectNetworkWorkspace()
    try:
        widget.set_project_state({
            "networks": {
                "SUP-1": {
                    "system_id": "SYS-1",
                    "network": {
                        "network_id": "SUP-1",
                        "network_type": "SUPPLY",
                        "source_node_id": "SOURCE",
                        "nodes": [],
                        "segments": [{
                            "segment_id": "S1",
                            "start_node_id": "SOURCE",
                            "end_node_id": "TERM",
                            "length_ft": 20.0,
                            "fitting_k": 0.0,
                        }],
                        "terminals": [],
                    },
                    "result_snapshot": {
                        "dependency_status": "CURRENT",
                        "input_fingerprint": "input",
                        "result_fingerprint": "result",
                        "network_result": {
                            "calculation_status": "COMPLETE",
                            "validation": {"is_valid": True},
                            "segments": [],
                        },
                        "fitting_results": [{
                            "fitting_id": "FIT-ASHRAE-01",
                            "network_id": "SUP-1",
                            "segment_id": "S1",
                            "fitting_type": "ELBOW_90_RECTANGULAR",
                            "coefficient_id": "ASHRAE-CR3-1-Co",
                            "k": 0.42,
                            "pressure_loss_pa": 8.5,
                            "pressure_loss_inwg": 0.034,
                            "status": "COMPLETE",
                            "reference_velocity": "INLET",
                            "reference_velocity_fpm": 900.0,
                            "coefficient_source": "CATALOG_REFERENCE",
                            "source_reference": "ASHRAE Duct Fitting Database v4.0.0, CR3-1, output Co",
                            "source_document": "ASHRAE Duct Fitting Database",
                            "applicability_status": "UNVERIFIED",
                            "applicability_reasons": ["Provisional coefficient"],
                            "uncertainty_status": "UNAVAILABLE",
                            "close_coupling_status": "NOT_EVALUATED",
                        }],
                        "provenance": {
                            "calculation_inputs": {
                                "fittings": [{
                                    "fitting_id": "FIT-ASHRAE-01",
                                    "air_density_kg_m3": 1.204,
                                    "air_density_unit": "kg/m3",
                                    "geometry": {"inlet_width_in": 12.0, "inlet_height_in": 12.0, "radius_in": 18.0},
                                    "coefficient": {
                                        "coefficient_id": "ASHRAE-CR3-1-Co",
                                        "k": 0.42,
                                        "validity": "PROVISIONAL",
                                        "source": "CATALOG_REFERENCE",
                                        "source_reference": "ASHRAE Duct Fitting Database v4.0.0, CR3-1, output Co",
                                        "source_document": "ASHRAE Duct Fitting Database",
                                        "coefficient_definition": "Co",
                                        "source_version": "v4.0.0",
                                        "source_database_sha256": "b27461a5757f9a8ef72dbf6c69ccb6399fa7e7bddb6fdd810d77080c9ad3879d",
                                        "evaluation_unit_system": "IP",
                                        "evaluation_inputs": [["W", 12.0]],
                                        "evaluation_input_units": [["W", "in"]],
                                        "evaluation_outputs": [["Co", 0.42]],
                                        "evaluation_output_units": [["Co", "(Co)"]],
                                    },
                                }],
                            },
                        },
                    },
                },
            },
        })
        network = widget.network_tree.topLevelItem(0)
        fitting_group = network.child(6)
        assert "Fitting evidence (1)" in fitting_group.text(0)
        fitting_item = fitting_group.child(0)
        widget.network_tree.setCurrentItem(fitting_item)
        details = widget.details.toPlainText()
        assert "Coefficient validity: PROVISIONAL" in details
        assert "Coefficient source: CATALOG_REFERENCE" in details
        assert "Coefficient definition: Co" in details
        assert "ASHRAE source version: v4.0.0" in details
        assert "ASHRAE source database SHA-256: b27461a5757f9a8ef72dbf6c69ccb6399fa7e7bddb6fdd810d77080c9ad3879d" in details
        assert "Local pressure loss: 8.5 Pa / 0.034 in.w.g." in details
        assert "Measured fitting geometry:" in details
        assert "Air density: 1.204 kg/m3" in details
        assert "Evaluation unit system: IP" in details
        assert "ASHRAE evaluation inputs: [['W', 12.0]]" in details
        assert "ASHRAE Duct Fitting Database" in details
    finally:
        widget.close()


def test_mapped_return_terminal_pressure_edit_emits_source_reference_and_revision(monkeypatch, qapp):
    from PySide6.QtWidgets import QInputDialog
    from duct_design.project_network_workspace import ProjectNetworkWorkspace

    monkeypatch.setattr(QInputDialog, "getDouble", staticmethod(lambda *_a, **_k: (0.15, True)))
    monkeypatch.setattr(QInputDialog, "getItem", staticmethod(lambda *_a, **_k: ("MANUFACTURER", True)))
    text_values = iter([("Return grille catalog page 14", True), ("rev-2", True)])
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *_a, **_k: next(text_values)))
    widget = ProjectNetworkWorkspace()
    requests = []
    widget.return_pressure_edit_requested.connect(
        lambda *args: requests.append(args)
    )
    try:
        widget.set_project_state({
            "networks": {
                "RET-1": {
                    "system_id": "SYS-1",
                    "network": {
                        "network_id": "RET-1",
                        "network_type": "RETURN",
                        "nodes": [{"node_id": "N1", "node_type": "TERMINAL"}],
                        "segments": [],
                        "terminals": [{
                            "terminal_id": "TR-1",
                            "node_id": "N1",
                            "room_id": "ROOM-1",
                            "required_airflow_cfm": 350.0,
                        }],
                    },
                    "result_snapshot": {"dependency_status": "CURRENT"},
                },
            },
            "return_terminals": [{
                "return_grille_id": "RG-1",
                "project_room_id": "ROOM-1",
                "system_id": "SYS-1",
                "return_airflow": 350.0,
                "return_airflow_cfm": 350.0,
                "return_airflow_unit": "CFM",
                "network_id": "RET-1",
                "terminal_id": "TR-1",
            }],
        })
        return_item = widget.network_tree.topLevelItem(0).child(5).child(0)
        widget.network_tree.setCurrentItem(return_item)
        assert widget.edit_return_pressure_button.isEnabled()
        widget.edit_return_pressure_button.click()
        assert requests == [(
            "SYS-1", "RG-1", 0.15, "MANUFACTURER",
            "Return grille catalog page 14", "rev-2",
        )]
    finally:
        widget.close()
