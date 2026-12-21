"""P6.2-A regression tests for automated RETURN duct-design integration.

These tests exercise the existing sizing -> return critical path -> fan-budget
adapter pipeline. They intentionally do not change or expand the fan engine.
"""
from __future__ import annotations

import pytest

from duct_design import (
    DuctDesignOptions,
    DuctNetwork,
    DuctNetworkSegment,
    DuctNode,
    DuctTerminal,
    EngineeringOrchestrator,
    FanBoundaryInput,
    NetworkType,
    NodeType,
    PressureAnalysisStatus,
)


def _options() -> DuctDesignOptions:
    return DuctDesignOptions(
        max_velocity_fpm=100_000,
        max_friction_inwg_100ft=10,
        min_width_in=8,
        max_width_in=24,
        min_height_in=8,
        max_height_in=24,
    )


def _return_network(*, missing_terminal_pressure: bool = False) -> DuctNetwork:
    """Two return grilles flow through branches and one shared trunk to the fan."""
    return DuctNetwork(
        network_id="P62-RETURN",
        network_type=NetworkType.RETURN,
        nodes=(
            DuctNode("RG-A", NodeType.TERMINAL),
            DuctNode("RG-B", NodeType.TERMINAL),
            DuctNode("J-RET", NodeType.JUNCTION),
            DuctNode("FAN-RET", NodeType.END),
        ),
        segments=(
            DuctNetworkSegment(
                "RET-A", "RG-A", "J-RET", 20,
                width_in=10, height_in=10,
            ),
            DuctNetworkSegment(
                "RET-B", "RG-B", "J-RET", 30,
                width_in=10, height_in=10,
            ),
            DuctNetworkSegment(
                "RET-MAIN", "J-RET", "FAN-RET", 25,
                width_in=16, height_in=12,
            ),
        ),
        terminals=(
            DuctTerminal(
                "GRILLE-A", "RG-A", 400,
                room_id="ROOM-A", pressure_loss_inwg=0.08,
                pressure_loss_data_source="MANUFACTURER",
                pressure_loss_source_reference="Return grille catalog page 8",
                pressure_loss_source_revision="rev-1",
            ),
            DuctTerminal(
                "GRILLE-B", "RG-B", 600,
                room_id="ROOM-B",
                pressure_loss_inwg=None if missing_terminal_pressure else 0.12,
                pressure_loss_data_source=None if missing_terminal_pressure else "MANUFACTURER",
                pressure_loss_source_reference=None if missing_terminal_pressure else "Return grille catalog page 8",
                pressure_loss_source_revision=None if missing_terminal_pressure else "rev-1",
            ),
        ),
        # Return airflow direction is physically grille -> fan.
        source_node_id="FAN-RET",
        sink_node_id="FAN-RET",
    )


def _run(network: DuctNetwork):
    return EngineeringOrchestrator().calculate(
        network,
        _options(),
        fan_boundary=FanBoundaryInput(
            fan_id="RETURN-FAN",
            inlet_reference="return fan inlet plane",
            outlet_reference="return fan outlet plane",
            inlet_velocity_fpm=0,
            outlet_velocity_fpm=0,
            boundaries_defined=False,
            known_components_complete=False,
        ),
    )


def test_automated_return_design_routes_critical_path_to_fan_and_fan_budget():
    result = _run(_return_network())

    assert result.network_result.calculated_airflow_cfm == pytest.approx(1000)
    segment_flows = {
        row.segment_id: row.calculated_airflow_cfm
        for row in result.network_result.segments
    }
    assert segment_flows == {
        "RET-A": pytest.approx(400),
        "RET-B": pytest.approx(600),
        "RET-MAIN": pytest.approx(1000),
    }

    critical = result.critical_path
    assert critical is not None
    assert critical.status is PressureAnalysisStatus.COMPLETE
    assert critical.network_type is NetworkType.RETURN
    assert critical.critical_terminal_id == "GRILLE-B"

    paths = {item.terminal_id: item for item in critical.terminal_paths}
    assert paths["GRILLE-A"].segment_ids == ("RET-A", "RET-MAIN")
    assert paths["GRILLE-B"].segment_ids == ("RET-B", "RET-MAIN")
    assert paths["GRILLE-A"].total_loss_inwg == pytest.approx(
        sum(item.total_loss_inwg for item in paths["GRILLE-A"].segment_losses) + 0.08
    )
    assert paths["GRILLE-B"].total_loss_inwg == pytest.approx(
        sum(item.total_loss_inwg for item in paths["GRILLE-B"].segment_losses) + 0.12
    )
    assert critical.critical_path_segment_ids == ("RET-B", "RET-MAIN")

    # The orchestrator must hand the selected RETURN path to the existing fan
    # budget adapter. The terminal device is evaluated at grille airflow (600),
    # while the common trunk carries total return airflow (1,000).
    fan = result.fan_result
    assert fan is not None
    assert fan.system_type.value == "RETURN"
    assert fan.design_airflow_cfm == pytest.approx(1000)
    assert fan.return_pressure_loss_inwg == pytest.approx(
        critical.critical_path_pressure_loss_inwg
    )
    lines = {line.component_id: line for line in fan.lines}
    assert lines["RET-B:straight"].airflow_cfm == pytest.approx(600)
    assert lines["RET-MAIN:straight"].airflow_cfm == pytest.approx(1000)
    assert lines["GRILLE-B:terminal"].airflow_cfm == pytest.approx(600)
    assert "RET-A:straight" not in lines
    assert "GRILLE-A:terminal" not in lines


def test_automated_return_design_does_not_replace_missing_grille_loss_with_zero():
    result = _run(_return_network(missing_terminal_pressure=True))

    critical = result.critical_path
    assert critical is not None
    assert critical.status is PressureAnalysisStatus.COMPLETE
    assert critical.pressure_budget_complete is False
    paths = {item.terminal_id: item for item in critical.terminal_paths}
    assert paths["GRILLE-B"].total_loss_inwg is None
    assert paths["GRILLE-A"].total_loss_inwg is not None

    # A known branch can still be reported as a provisional path, but the
    # overall fan budget must remain incomplete because one terminal is unknown.
    assert result.fan_result is not None
    assert result.fan_result.status.value == "INCOMPLETE"
    assert result.fan_result.fan_total_pressure_inwg is None



def test_qt_automated_duct_design_calculates_return_critical_path():
    """The actual Duct Design page must run the same RETURN engineering pipeline."""
    import json
    from dataclasses import asdict

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from duct_design.qt_page import DuctDesignTab

    network = _return_network()
    payload = {
        "network": asdict(network),
        "options": {
            "max_velocity_fpm": 100_000,
            "max_friction_inwg_100ft": 10,
            "min_width_in": 8,
            "max_width_in": 24,
            "min_height_in": 8,
            "max_height_in": 24,
        },
        "fan_boundary": {
            "fan_id": "RETURN-FAN",
            "air_density_kg_m3": 1.2,
            "inlet_reference": "return fan inlet plane",
            "outlet_reference": "return fan outlet plane",
            "inlet_velocity_fpm": 0,
            "outlet_velocity_fpm": 0,
            "boundaries_defined": False,
            "known_components_complete": False,
        },
        "fittings": [],
    }
    qt_app = QApplication.instance() or QApplication([])
    page = DuctDesignTab()
    page.engineering_input.setPlainText(json.dumps(payload))
    QTest.mouseClick(page.calculate_network_button, Qt.MouseButton.LeftButton)
    qt_app.processEvents()

    result = page._engineering_result
    assert result is not None, page.engineering_status.text()
    assert result.network_result.network_type is NetworkType.RETURN
    assert result.critical_path is not None
    assert result.critical_path.critical_terminal_id == "GRILLE-B"
    assert result.fan_result is not None
    assert result.fan_result.system_type.value == "RETURN"
    assert "RETURN P62-RETURN: 1000 CFM" in page.engineering_status.text()
    assert '"critical_terminal_id": "GRILLE-B"' in page.engineering_output.toPlainText()
    page.close()
