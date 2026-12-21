"""Cross-layer acceptance tests for the connected automated duct-design path.

These tests intentionally exercise the real Qt page and the existing
EngineeringOrchestrator/network engine. They do not create a parallel solver.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from duct_design import (
    DuctDesignOptions,
    DuctNetwork,
    DuctNetworkSegment,
    DuctNode,
    DuctTerminal,
    DuctShape,
    NetworkType,
    NodeType,
    RoundDuctResult,
)
from duct_design.qt_page import DuctDesignTab


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _round_network() -> DuctNetwork:
    return DuctNetwork(
        network_id="UI-ROUND-001",
        network_type=NetworkType.SUPPLY,
        nodes=(
            DuctNode("SRC", NodeType.SOURCE),
            DuctNode("ROOM-1", NodeType.TERMINAL),
        ),
        segments=(
            DuctNetworkSegment(
                segment_id="ROUND-MAIN",
                start_node_id="SRC",
                end_node_id="ROOM-1",
                length_ft=35.0,
                duct_shape=DuctShape.ROUND,
            ),
        ),
        terminals=(
            DuctTerminal(
                terminal_id="DIFF-1",
                node_id="ROOM-1",
                required_airflow_cfm=750.0,
                room_id="ROOM-1",
                pressure_loss_inwg=0.08,
            ),
        ),
        source_node_id="SRC",
        source_airflow_cfm=750.0,
    )


def _payload(network: DuctNetwork) -> str:
    return json.dumps(
        {
            "network": asdict(network),
            "options": {
                "max_velocity_fpm": 1800.0,
                "max_friction_inwg_100ft": 0.5,
                "min_width_in": 8.0,
                "max_width_in": 48.0,
                "min_height_in": 8.0,
                "max_height_in": 24.0,
                "size_step_in": 1.0,
            },
            "fittings": [],
            "fan_boundary": {
                "fan_id": "FAN-ROUND-001",
                "air_density_kg_m3": 1.2,
                "boundaries_defined": False,
                "known_components_complete": False,
            },
        }
    )


def test_real_duct_design_qt_action_runs_round_network_sizing(qapp):
    """UI -> controller -> orchestrator -> network sizing must preserve ROUND."""
    page = DuctDesignTab()
    try:
        page.engineering_input.setPlainText(_payload(_round_network()))
        QTest.mouseClick(
            page.calculate_network_button,
            Qt.MouseButton.LeftButton,
        )
        qapp.processEvents()

        result = page._engineering_result
        assert result is not None, page.engineering_status.text()
        assert result.network.network_id == "UI-ROUND-001"
        assert result.network_result.calculated_airflow_cfm == pytest.approx(750.0)
        assert len(result.network_result.segments) == 1

        segment = result.network_result.segments[0]
        assert segment.segment_id == "ROUND-MAIN"
        assert segment.calculated_airflow_cfm == pytest.approx(750.0)
        assert isinstance(segment.sizing_result, RoundDuctResult)
        assert segment.sizing_result.diameter_in > 0
        assert segment.sizing_result.area_sq_in == pytest.approx(
            3.141592653589793 * segment.sizing_result.diameter_in**2 / 4
        )
        assert "ROUND" in page.engineering_output.toPlainText()
    finally:
        page.close()


def test_project_network_workspace_receives_canonical_p4_state(qapp):
    """The project-network UI must render persisted P4 data, not a private copy."""
    page = DuctDesignTab()
    try:
        page.set_project_network_state(
            {
                "networks": {
                    "SUP-UI-1": {
                        "system_id": "SYS-1",
                        "network": {
                            "network_id": "SUP-UI-1",
                            "network_type": "SUPPLY",
                            "nodes": [
                                {"node_id": "SRC", "node_type": "SOURCE"},
                                {"node_id": "ROOM-1", "node_type": "TERMINAL"},
                            ],
                            "segments": [
                                {
                                    "segment_id": "S-1",
                                    "start_node_id": "SRC",
                                    "end_node_id": "ROOM-1",
                                    "length_ft": 20.0,
                                }
                            ],
                            "terminals": [
                                {
                                    "terminal_id": "T-1",
                                    "node_id": "ROOM-1",
                                    "room_id": "ROOM-1",
                                    "required_airflow_cfm": 500.0,
                                }
                            ],
                        },
                        "result_snapshot": {
                            "dependency_status": "BLOCKED",
                            "input_fingerprint": None,
                        },
                    }
                }
            },
            {"relationships": []},
        )
        tree = page.project_network_workspace.network_tree
        assert tree.topLevelItemCount() >= 1
        rendered = " ".join(
            tree.topLevelItem(i).text(0)
            for i in range(tree.topLevelItemCount())
        )
        assert "SUP-UI-1" in rendered
    finally:
        page.close()


def test_packaged_al_andalosia_catalog_stays_out_of_automatic_selection():
    """Catalog presence/validity must not silently grant selection approval."""
    from catalog.al_andalosia_2026 import (
        load_packaged_catalog,
        selection_eligible_points,
        validate_dataset,
    )

    dataset, manifest = load_packaged_catalog()
    assert validate_dataset(dataset, manifest) == []
    assert dataset.get("automatic_selection_approved") is False
    assert selection_eligible_points(dataset) == []
