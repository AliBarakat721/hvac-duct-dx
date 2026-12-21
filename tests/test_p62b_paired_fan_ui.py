"""End-to-end Qt acceptance for paired Supply + Return fan circuits."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from duct_design.engine import DuctDesignOptions
from duct_design.network.models import (
    DuctNetwork,
    DuctNetworkSegment,
    DuctNode,
    DuctTerminal,
    NetworkType,
    NodeType,
)
from duct_design.orchestrator import EngineeringOrchestrator, FanBoundaryInput, to_primitive
from duct_design.qt_page import DuctDesignTab
from integration.project_relationships import (
    AirTerminalKind,
    ProjectRelationship,
    ProjectRelationshipRegistry,
    RelationshipSource,
    RelationshipType,
)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _network(network_id: str, side: NetworkType, terminal_id: str, node_id: str) -> DuctNetwork:
    if side is NetworkType.SUPPLY:
        nodes = (
            DuctNode("SUP-SOURCE", NodeType.SOURCE),
            DuctNode(node_id, NodeType.TERMINAL),
        )
        segments = (DuctNetworkSegment(f"{network_id}-SEG", "SUP-SOURCE", node_id, 20.0),)
        source_node_id = "SUP-SOURCE"
        sink_node_id = None
    else:
        nodes = (
            DuctNode(node_id, NodeType.TERMINAL),
            DuctNode("RETURN-FAN", NodeType.END),
        )
        segments = (DuctNetworkSegment(f"{network_id}-SEG", node_id, "RETURN-FAN", 20.0),)
        source_node_id = "RETURN-FAN"
        sink_node_id = "RETURN-FAN"
    return DuctNetwork(
        network_id=network_id,
        network_type=side,
        nodes=nodes,
        segments=segments,
        terminals=(DuctTerminal(terminal_id, node_id, 500.0, "ROOM-1", 0.1),),
        source_node_id=source_node_id,
        source_airflow_cfm=500.0,
        sink_node_id=sink_node_id,
    )


def _registry() -> ProjectRelationshipRegistry:
    records = []
    for terminal_id, network_id, node_id, terminal_device_id, kind in (
        ("SUP-T", "SUP-NET", "SUP-NODE", "DIFF-1", AirTerminalKind.DIFFUSER),
        ("RET-T", "RET-NET", "RET-NODE", "GRILLE-1", AirTerminalKind.RETURN_GRILLE),
    ):
        records.extend((
            ProjectRelationship.create(
                RelationshipType.ROOM_TERMINAL,
                source=RelationshipSource.AUTOMATIC,
                room_id="ROOM-1",
                system_id="SYS-1",
                terminal_id=terminal_id,
                air_terminal_id=terminal_device_id,
                air_terminal_kind=kind,
            ),
            ProjectRelationship.create(
                RelationshipType.TERMINAL_NETWORK,
                source=RelationshipSource.AUTOMATIC,
                terminal_id=terminal_id,
                network_id=network_id,
                node_id=node_id,
                system_id="SYS-1",
            ),
            ProjectRelationship.create(
                RelationshipType.ROOM_NETWORK,
                source=RelationshipSource.AUTOMATIC,
                room_id="ROOM-1",
                network_id=network_id,
                system_id="SYS-1",
            ),
        ))
    return ProjectRelationshipRegistry(records, project_key="PROJECT-1")


def _p4_entry(network: DuctNetwork, boundary: FanBoundaryInput) -> dict:
    options = DuctDesignOptions()
    result = EngineeringOrchestrator().calculate(network, options, fan_boundary=boundary)
    assert result.critical_path is not None
    assert result.critical_path.status.value == "COMPLETE"
    return {
        "system_id": "SYS-1",
        "network": to_primitive(network),
        "result_snapshot": {
            "network_id": network.network_id,
            "network_type": network.network_type.value,
            "system_id": "SYS-1",
            "dependency_status": "CURRENT",
            "input_fingerprint": f"P4-{network.network_id}-INPUT",
            "result_fingerprint": f"P4-{network.network_id}-RESULT",
            "network_result": to_primitive(result.network_result),
            "critical_path": to_primitive(result.critical_path),
            "fitting_results": to_primitive(result.fitting_results),
            "provenance": {
                "calculation_inputs": {
                    "options": to_primitive(options),
                    "fittings": [],
                    "fan_boundary": to_primitive(boundary),
                }
            },
        },
    }


def test_project_network_ui_calculates_and_persists_paired_fan_circuit(qapp, monkeypatch):
    from duct_design import qt_page as qt_page_module

    monkeypatch.setattr(
        qt_page_module.QMessageBox, "warning",
        staticmethod(lambda *_args, **_kwargs: None),
    )
    monkeypatch.setattr(
        qt_page_module.QMessageBox, "critical",
        staticmethod(lambda *_args, **_kwargs: None),
    )
    boundary = FanBoundaryInput(
        fan_id="FAN-1",
        inlet_reference="Fan inlet plane",
        outlet_reference="Fan outlet plane",
        inlet_velocity_fpm=0.0,
        outlet_velocity_fpm=0.0,
        boundaries_defined=True,
        known_components_complete=True,
    )
    p4_state = {
        "networks": {
            "SUP-NET": _p4_entry(
                _network("SUP-NET", NetworkType.SUPPLY, "SUP-T", "SUP-NODE"), boundary,
            ),
            "RET-NET": _p4_entry(
                _network("RET-NET", NetworkType.RETURN, "RET-T", "RET-NODE"), boundary,
            ),
        }
    }
    page = DuctDesignTab()
    try:
        page.set_project_network_state(p4_state, _registry())
        workspace = page.project_network_workspace
        assert workspace.complete_fan_system_combo.count() == 1
        assert workspace.complete_fan_system_combo.currentData() == "SYS-1"
        assert workspace.calculate_complete_fan_button.isEnabled()

        QTest.mouseClick(workspace.calculate_complete_fan_button, Qt.MouseButton.LeftButton)
        qapp.processEvents()
        snapshot = page.to_project_data()["complete_fan_result_snapshot"]
        assert snapshot is not None, page.complete_fan_status.text()
        assert snapshot["status"] == "CURRENT"
        assert snapshot["supply_network_id"] == "SUP-NET"
        assert snapshot["return_network_id"] == "RET-NET"
        assert snapshot["supply_design_airflow_cfm"] == pytest.approx(500.0)
        assert snapshot["return_design_airflow_cfm"] == pytest.approx(500.0)
        assert snapshot["fan_pressure_result"]["component_pressure_loss_inwg"] is not None

        restored = DuctDesignTab()
        try:
            assert restored.restore_project_data(page.to_project_data())
            historical = restored.to_project_data()["complete_fan_result_snapshot"]
            assert historical["status"] == "HISTORICAL_UNVERIFIED"
        finally:
            restored.close()
    finally:
        page.close()
