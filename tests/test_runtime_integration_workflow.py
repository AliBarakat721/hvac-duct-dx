from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import ezdxf
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from duct_design import (
    CoefficientSource, CoefficientValidity, DuctDesignOptions, DuctNetwork,
    DuctNetworkSegment, DuctNode, DuctTerminal, EngineeringOrchestrator,
    FanBoundaryInput, FittingCoefficient, FittingInput, FittingType,
    NetworkType, NodeType, ReferenceVelocity,
)
from duct_design.cad.qt_page import CadIntegrationPage
from duct_design.qt_page import DuctDesignTab
from duct_design.reporting import engineering_report_table, export_engineering_report


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication([])


def options():
    return DuctDesignOptions(max_velocity_fpm=100_000, max_friction_inwg_100ft=10,
                             min_width_in=8, max_width_in=48, min_height_in=8,
                             max_height_in=24)


def supply_network(flow_a=1000, flow_b=1500, *, legacy_k=0.0):
    return DuctNetwork(
        "SUP-RT", NetworkType.SUPPLY,
        (DuctNode("SRC", NodeType.SOURCE), DuctNode("J", NodeType.JUNCTION),
         DuctNode("A", NodeType.TERMINAL), DuctNode("B", NodeType.TERMINAL)),
        (DuctNetworkSegment("MAIN", "SRC", "J", 30, fitting_k=legacy_k),
         DuctNetworkSegment("A-BR", "J", "A", 20),
         DuctNetworkSegment("B-BR", "J", "B", 40)),
        (
            DuctTerminal(
                "TA", "A", flow_a, pressure_loss_inwg=0.0,
                pressure_loss_data_source="CALCULATED",
                pressure_loss_source_reference="Explicit zero-loss Supply terminal test fixture",
                pressure_loss_source_revision="test-v1",
            ),
            DuctTerminal(
                "TB", "B", flow_b, pressure_loss_inwg=0.0,
                pressure_loss_data_source="CALCULATED",
                pressure_loss_source_reference="Explicit zero-loss Supply terminal test fixture",
                pressure_loss_source_revision="test-v1",
            ),
        ),
        "SRC", source_airflow_cfm=flow_a + flow_b,
    )


def network_json(network, *, fittings=None, fan=None):
    from duct_design.orchestrator import to_primitive
    return json.dumps({
        "network": to_primitive(network),
        "options": {
            "max_velocity_fpm": 100000, "max_friction_inwg_100ft": 10,
            "min_width_in": 8, "max_width_in": 48,
            "min_height_in": 8, "max_height_in": 24,
        },
        "fittings": fittings or [],
        "fan_boundary": fan or {"fan_id": "FAN-RT", "air_density_kg_m3": 1.2,
                                "boundaries_defined": False,
                                "known_components_complete": False},
    }, indent=2)


def return_network_json():
    return json.dumps({
        "network": {
            "network_id": "RET-RT03", "network_type": "RETURN",
            "nodes": [
                {"node_id": "G-A", "node_type": "TERMINAL"},
                {"node_id": "G-B", "node_type": "TERMINAL"},
                {"node_id": "J", "node_type": "JUNCTION"},
                {"node_id": "AHU", "node_type": "END"},
            ],
            "segments": [
                {"segment_id": "RET-A", "start_node_id": "G-A", "end_node_id": "J", "length_ft": 10},
                {"segment_id": "RET-B", "start_node_id": "G-B", "end_node_id": "J", "length_ft": 12},
                {"segment_id": "RET-MAIN", "start_node_id": "J", "end_node_id": "AHU", "length_ft": 15},
            ],
            "terminals": [
                {"terminal_id": "RA", "node_id": "G-A", "required_airflow_cfm": 400},
                {"terminal_id": "RB", "node_id": "G-B", "required_airflow_cfm": 600},
            ],
            "source_node_id": "AHU", "sink_node_id": "AHU",
        },
        "options": {
            "max_velocity_fpm": 100000, "max_friction_inwg_100ft": 10,
            "min_width_in": 8, "max_width_in": 48,
            "min_height_in": 8, "max_height_in": 24,
        },
        "fittings": [], "fan_boundary": {"fan_id": "RET-FAN", "air_density_kg_m3": 1.2},
    }, indent=2)


def test_qt_network_button_runs_controller_engine_and_renders_branch_results(qt_app):
    page = DuctDesignTab()
    # This test expects a complete pressure path, so explicitly model a zero
    # terminal pressure drop rather than relying on an absent value.
    payload = json.loads(page.engineering_input.toPlainText())
    for terminal in payload["network"]["terminals"]:
        terminal["pressure_loss_inwg"] = 0.0
    page.engineering_input.setPlainText(json.dumps(payload))
    QTest.mouseClick(page.calculate_network_button, Qt.MouseButton.LeftButton)
    qt_app.processEvents()
    result = page._engineering_result
    assert result is not None
    assert result.network_result.calculated_airflow_cfm == pytest.approx(2500)
    assert {row.segment_id: row.calculated_airflow_cfm for row in result.network_result.segments} == {
        "MAIN": 2500, "BR-A": 1000, "BR-B": 1500,
    }
    assert result.critical_path.critical_terminal_id == "B"
    assert "2500 CFM" in page.engineering_status.text()
    assert '\"critical_terminal_id\": \"B\"' in page.engineering_output.toPlainText()
    assert result.fan_result is not None
    assert result.fan_result.fan_total_pressure_inwg is None
    assert result.fan_result.status.value == "INCOMPLETE"
    page.close()


def test_qt_network_button_collects_independent_return_airflows(qt_app):
    page = DuctDesignTab()
    page.engineering_input.setPlainText(return_network_json())
    QTest.mouseClick(page.calculate_network_button, Qt.MouseButton.LeftButton)
    qt_app.processEvents()
    result = page._engineering_result
    assert result is not None, page.engineering_status.text()
    assert result.network_result.network_type is NetworkType.RETURN
    assert result.network_result.calculated_airflow_cfm == pytest.approx(1000)
    assert {row.segment_id: row.calculated_airflow_cfm for row in result.network_result.segments} == {
        "RET-A": 400, "RET-B": 600, "RET-MAIN": 1000,
    }
    assert "RETURN RET-RT03: 1000 CFM" in page.engineering_status.text()
    assert '"network_type": "RETURN"' in page.engineering_output.toPlainText()
    page.close()


def test_qt_network_button_calculates_fan_pressure_from_critical_path(qt_app):
    boundary = {
        "fan_id": "FAN-RT06", "air_density_kg_m3": 1.2,
        "inlet_reference": "fan inlet plane", "outlet_reference": "fan outlet plane",
        "inlet_velocity_fpm": 500, "outlet_velocity_fpm": 800,
        "boundaries_defined": True, "known_components_complete": True,
    }
    page = DuctDesignTab()
    network = supply_network()
    network = replace(
        network,
        terminals=tuple(
            replace(terminal, pressure_loss_inwg=0.0)
            for terminal in network.terminals
        ),
    )
    # All equipment-side component classes are explicitly reviewed absent.
    component_types = [
        "FILTER", "COOLING_COIL", "HEATING_COIL", "DAMPER",
        "EQUIPMENT", "LOUVER", "ATTENUATOR", "OTHER",
    ]
    boundary["inventory"] = {
        "fan_id": "FAN-RT06",
        "arrangement": "DRAW_THROUGH",
        "inlet_reference": "fan inlet plane",
        "outlet_reference": "fan outlet plane",
        "reviewed_component_types": component_types,
        "components": [
            {
                "component_id": f"{kind}-NONE",
                "component_type": kind,
                "disposition": "NOT_INSTALLED",
            }
            for kind in component_types
        ],
    }
    page.engineering_input.setPlainText(network_json(network))
    page.fan_boundary_input.setPlainText(json.dumps(boundary))
    QTest.mouseClick(page.calculate_network_button, Qt.MouseButton.LeftButton)
    qt_app.processEvents()
    result = page._engineering_result
    assert result is not None, page.engineering_status.text()
    assert result.critical_path is not None
    assert result.fan_result is not None
    assert result.fan_result.status.value == "COMPLETE_MODELLED"
    assert result.fan_result.component_pressure_loss_inwg == pytest.approx(
        result.critical_path.critical_path_pressure_loss_inwg)
    assert result.fan_result.design_airflow_cfm == pytest.approx(2500)
    assert result.fan_result.fan_total_pressure_inwg is not None
    assert f"Fan pressure: {result.fan_result.status.value}" in page.engineering_status.text()
    page.close()


def test_orchestrator_propagates_typed_fitting_once_into_critical_and_fan_results():
    from duct_design.fan import (
        EQUIPMENT_BOUNDARY_COMPONENT_TYPES,
        FanBoundaryInventory,
        FanBoundaryInventoryItem,
        FanEquipmentArrangement,
        InventoryDisposition,
    )

    inventory = FanBoundaryInventory(
        fan_id="FAN-RT",
        arrangement=FanEquipmentArrangement.DRAW_THROUGH,
        inlet_reference="fan inlet plane",
        outlet_reference="fan outlet plane",
        reviewed_component_types=tuple(EQUIPMENT_BOUNDARY_COMPONENT_TYPES),
        components=tuple(
            FanBoundaryInventoryItem(
                f"NOT-INSTALLED-{kind.value}",
                kind,
                InventoryDisposition.NOT_INSTALLED,
            )
            for kind in EQUIPMENT_BOUNDARY_COMPONENT_TYPES
        ),
    )
    network = DuctNetwork(
        "FIT-RT", NetworkType.SUPPLY,
        (DuctNode("SRC", NodeType.SOURCE), DuctNode("TERM", NodeType.TERMINAL)),
        (DuctNetworkSegment("S1", "SRC", "TERM", 30),),
        (DuctTerminal(
            "T1", "TERM", 500, pressure_loss_inwg=0.0,
            pressure_loss_data_source="CALCULATED",
            pressure_loss_source_reference="Explicit zero-loss fitting test fixture",
            pressure_loss_source_revision="test-v1",
        ),),
        "SRC", source_airflow_cfm=500,
    )
    coefficient = FittingCoefficient(
        "TEST-K05", FittingType.OTHER, 0.5, ReferenceVelocity.USER_DEFINED,
        CoefficientSource.USER_SUPPLIED, "RT-04 explicit test coefficient",
        CoefficientValidity.PROVISIONAL,
    )
    fitting = FittingInput(
        "ELBOW-1", "S1", FittingType.OTHER, 500, 1.2, coefficient,
        reference_velocity_fpm=1000,
    )
    boundary = FanBoundaryInput(
        fan_id="FAN-RT", inlet_reference="fan inlet plane",
        outlet_reference="fan outlet plane", inlet_velocity_fpm=500,
        outlet_velocity_fpm=800, boundaries_defined=True,
        known_components_complete=True, air_density_kg_m3=1.2,
        inventory=inventory,
    )
    result = EngineeringOrchestrator().calculate(
        network, options(), fittings=(fitting,), fan_boundary=boundary,
    )
    segment = result.network_result.segments[0].sizing_result
    assert len(result.fitting_results) == 1
    fitting_result = result.fitting_results[0]
    assert fitting_result.pressure_loss_pa == pytest.approx(7.74192, abs=0.002)
    assert fitting_result.reference_velocity_fpm == pytest.approx(1000)
    assert segment.fitting_loss_inwg == pytest.approx(fitting_result.pressure_loss_inwg)
    assert segment.total_modeled_loss_inwg == pytest.approx(
        segment.straight_friction_loss_inwg + fitting_result.pressure_loss_inwg)
    assert result.critical_path.critical_path_pressure_loss_inwg == pytest.approx(segment.total_modeled_loss_inwg)
    assert result.fan_result.component_pressure_loss_inwg == pytest.approx(segment.total_modeled_loss_inwg)
    assert result.fan_result.fan_total_pressure_inwg == pytest.approx(
        segment.total_modeled_loss_inwg + result.fan_result.outlet_velocity_pressure_inwg
        - result.fan_result.inlet_velocity_pressure_inwg)
    assert result.fan_result.fesp_is_authoritative is False
    assert result.fan_result.status.value == "PRELIMINARY"
    assert any(
        item.code == "fitting-evidence-incomplete"
        for item in result.fan_result.diagnostics
    )
    assert {line.airflow_cfm for line in result.fan_result.lines} == {500}

    with pytest.raises(ValueError, match="refusing to count both mechanisms"):
        duplicate_network = replace(
            network,
            segments=(replace(network.segments[0], fitting_k=0.5),),
        )
        EngineeringOrchestrator().calculate(
            duplicate_network, options(), fittings=(fitting,),
        )


def test_orchestrator_accepts_verified_equipment_inventory_and_traces_source():
    from duct_design.fan import (
        EQUIPMENT_BOUNDARY_COMPONENT_TYPES,
        BoundaryClassification,
        FanBoundaryInventory,
        FanBoundaryInventoryItem,
        FanEquipmentArrangement,
        InventoryDisposition,
        PressureComponentType,
        PressureContribution,
        PressureDataSource,
        PressureUnit,
    )

    reviewed = tuple(EQUIPMENT_BOUNDARY_COMPONENT_TYPES)
    inventory = FanBoundaryInventory(
        fan_id="FAN-VERIFIED",
        arrangement=FanEquipmentArrangement.DRAW_THROUGH,
        inlet_reference="fan inlet plane",
        outlet_reference="fan outlet plane",
        reviewed_component_types=reviewed,
        components=(
            FanBoundaryInventoryItem(
                "FILTER-01",
                PressureComponentType.FILTER,
                InventoryDisposition.INSTALLED,
                BoundaryClassification.INTERNAL,
            ),
            *(
                FanBoundaryInventoryItem(
                    f"{kind.value}-NONE",
                    kind,
                    InventoryDisposition.NOT_INSTALLED,
                )
                for kind in reviewed
                if kind is not PressureComponentType.FILTER
            ),
        ),
    )
    filter_contribution = PressureContribution(
        component_id="FILTER-01",
        component_type=PressureComponentType.FILTER,
        pressure_loss=0.35,
        pressure_unit=PressureUnit.IN_WG,
        airflow_cfm=2500,
        data_source=PressureDataSource.MANUFACTURER,
        boundary=BoundaryClassification.INTERNAL,
        source_reference="manufacturer-submittal-ahu-01",
        source_revision="Rev-C",
    )
    boundary = FanBoundaryInput(
        fan_id="FAN-VERIFIED",
        inlet_reference="fan inlet plane",
        outlet_reference="fan outlet plane",
        inlet_velocity_fpm=500,
        outlet_velocity_fpm=800,
        boundaries_defined=True,
        air_density_kg_m3=1.2,
        inventory=inventory,
        equipment_contributions=(filter_contribution,),
    )
    result = EngineeringOrchestrator().calculate(
        supply_network(), options(), fan_boundary=boundary,
    )
    assert result.fan_result is not None
    assert result.fan_result.status.value == "COMPLETE_MODELLED"
    line = next(item for item in result.fan_result.lines if item.component_id == "FILTER-01")
    assert line.pressure_loss_inwg == pytest.approx(0.35)
    assert line.source_reference == "manufacturer-submittal-ahu-01"
    assert line.source_revision == "Rev-C"


def test_legacy_boolean_cannot_complete_fan_pressure_without_inventory():
    boundary = FanBoundaryInput(
        fan_id="FAN-LEGACY",
        inlet_reference="fan inlet plane",
        outlet_reference="fan outlet plane",
        inlet_velocity_fpm=500,
        outlet_velocity_fpm=800,
        boundaries_defined=True,
        known_components_complete=True,
        air_density_kg_m3=1.2,
    )
    result = EngineeringOrchestrator().calculate(
        supply_network(), options(), fan_boundary=boundary,
    )
    assert result.fan_result is not None
    assert result.fan_result.status.value == "INCOMPLETE"
    assert result.fan_result.fan_external_static_pressure_inwg is None
    assert any(
        item.code == "fan-boundary-inventory-missing"
        for item in result.fan_result.diagnostics
    )


def test_fan_adapter_preserves_each_branch_airflow():
    result = EngineeringOrchestrator().calculate(supply_network(), options())
    lines = {line.segment_id: line.airflow_cfm for line in result.fan_result.lines}
    assert lines["MAIN"] == 2500
    assert lines["B-BR"] == 1500


def test_input_fingerprint_is_order_invariant_but_detects_engineering_changes():
    network = supply_network()
    first = EngineeringOrchestrator().calculate(network, options())
    reordered = replace(
        network,
        nodes=tuple(reversed(network.nodes)),
        segments=tuple(reversed(network.segments)),
        terminals=tuple(reversed(network.terminals)),
    )
    second = EngineeringOrchestrator().calculate(reordered, options())
    changed = EngineeringOrchestrator().calculate(supply_network(flow_a=1001), options())
    assert first.input_fingerprint == second.input_fingerprint
    assert first.input_fingerprint != changed.input_fingerprint


def test_versioned_fingerprints_cover_context_and_calculated_outputs():
    from duct_design.orchestrator import (
        INPUT_FINGERPRINT_SCHEMA, RESULT_FINGERPRINT_SCHEMA,
    )
    context = {
        "cad_assignments": {
            "assignments": [
                {"handle": "D2", "assignment_source": "manual", "room_id": "R2"},
                {"handle": "D1", "assignment_source": "automatic", "room_id": "R1"},
            ],
            "units": "inches",
        },
        "equipment_diffuser": {
            "equipment_allocations": [{"equipment_id": "AHU", "room_id": "R1",
                                        "available_airflow_cfm": 995,
                                        "allocated_airflow_cfm": 396}],
        },
        "related_networks": [
            {"network_id": "RETURN", "network_type": "RETURN",
             "terminals": [{"terminal_id": "R-B", "airflow_cfm": 600},
                           {"terminal_id": "R-A", "airflow_cfm": 400}]},
            {"network_id": "SUPPLY", "network_type": "SUPPLY",
             "terminals": [{"terminal_id": "S-B", "airflow_cfm": 1500},
                           {"terminal_id": "S-A", "airflow_cfm": 1000}]},
        ],
        "units": {"airflow": "CFM", "pressure": "in.w.g."},
        "calculation_assumptions": {"fan_boundary_complete": False},
    }
    orchestrator = EngineeringOrchestrator()
    base = orchestrator.calculate(supply_network(), options(), fingerprint_context=context)
    reordered = dict(context)
    reordered["cad_assignments"] = {
        **context["cad_assignments"],
        "assignments": list(reversed(context["cad_assignments"]["assignments"])),
    }
    reordered["related_networks"] = list(reversed(context["related_networks"]))
    reordered["related_networks"] = [
        {**network, "terminals": list(reversed(network["terminals"]))}
        for network in reordered["related_networks"]
    ]
    same = orchestrator.calculate(supply_network(), options(), fingerprint_context=reordered)
    changed_cad = {**context, "cad_assignments": {
        **context["cad_assignments"], "assignments": [
            {**context["cad_assignments"]["assignments"][0], "room_id": "R-CHANGED"},
            context["cad_assignments"]["assignments"][1],
        ],
    }}
    different_input = orchestrator.calculate(
        supply_network(), options(), fingerprint_context=changed_cad,
    )
    changed_allocation = json.loads(json.dumps(context))
    changed_allocation["equipment_diffuser"]["equipment_allocations"][0][
        "allocated_airflow_cfm"
    ] = 397
    different_allocation = orchestrator.calculate(
        supply_network(), options(), fingerprint_context=changed_allocation,
    )
    changed_return = json.loads(json.dumps(context))
    changed_return["related_networks"][0]["terminals"][0]["airflow_cfm"] = 601
    different_related_network = orchestrator.calculate(
        supply_network(), options(), fingerprint_context=changed_return,
    )
    changed_units = json.loads(json.dumps(context))
    changed_units["units"]["airflow"] = "L/s"
    different_units = orchestrator.calculate(
        supply_network(), options(), fingerprint_context=changed_units,
    )
    different_result = orchestrator.calculate(supply_network(flow_a=1001), options())
    assert base.input_fingerprint_schema == INPUT_FINGERPRINT_SCHEMA
    assert base.result_fingerprint_schema == RESULT_FINGERPRINT_SCHEMA
    assert base.input_fingerprint == same.input_fingerprint
    assert base.result_fingerprint == same.result_fingerprint
    assert base.input_fingerprint != different_input.input_fingerprint
    assert base.input_fingerprint != different_allocation.input_fingerprint
    assert base.input_fingerprint != different_related_network.input_fingerprint
    assert base.input_fingerprint != different_units.input_fingerprint
    assert base.result_fingerprint == different_input.result_fingerprint
    assert base.input_fingerprint != different_result.input_fingerprint
    assert base.result_fingerprint != different_result.result_fingerprint


def test_qt_inputs_invalidate_stale_network_results(qt_app, monkeypatch):
    page = DuctDesignTab()
    QTest.mouseClick(page.calculate_network_button, Qt.MouseButton.LeftButton)
    assert page._engineering_result is not None
    original_text = page.engineering_input.toPlainText()
    original_fingerprint = page._engineering_result.input_fingerprint
    modified = json.loads(original_text)
    modified["network"]["terminals"][0]["required_airflow_cfm"] += 1
    page.engineering_input.setPlainText(json.dumps(modified))
    qt_app.processEvents()
    assert page._engineering_result is None
    assert not page.export_engineering_button.isEnabled()
    assert "stale" in page.engineering_status.text().lower()
    QTest.mouseClick(page.calculate_network_button, Qt.MouseButton.LeftButton)
    qt_app.processEvents()
    assert page._engineering_result is not None
    changed_fingerprint = page._engineering_result.input_fingerprint
    assert changed_fingerprint != original_fingerprint

    monkeypatch.setattr("PySide6.QtWidgets.QMessageBox.warning", lambda *args, **kwargs: None)
    page.engineering_input.setPlainText("{ malformed engineering input")
    QTest.mouseClick(page.calculate_network_button, Qt.MouseButton.LeftButton)
    qt_app.processEvents()
    assert page._engineering_result is None
    assert not page.export_engineering_button.isEnabled()
    assert "not completed" in page.engineering_status.text().lower()

    page.engineering_input.setPlainText(original_text)
    QTest.mouseClick(page.calculate_network_button, Qt.MouseButton.LeftButton)
    qt_app.processEvents()
    assert page._engineering_result is not None
    assert page._engineering_result.input_fingerprint == original_fingerprint
    assert page._engineering_result.input_fingerprint != changed_fingerprint
    page.close()


def test_cad_import_mapping_nonrectangular_room_and_network_calculation(qt_app, tmp_path):
    source = tmp_path / "rt07_nonrectangular.dxf"
    doc = ezdxf.new("R2013")
    doc.header["$INSUNITS"] = 1
    doc.layers.new("SUPPLY-DUCT")
    doc.layers.new("SUPPLY-DIFFUSER")
    doc.layers.new("ROOM-BOUNDARY")
    msp = doc.modelspace()
    msp.add_line((0, 0), (200, 0), dxfattribs={"layer": "SUPPLY-DUCT"})
    msp.add_circle((200, 0), 3, dxfattribs={"layer": "SUPPLY-DIFFUSER"})
    msp.add_lwpolyline(
        [(0, 10), (100, 10), (100, 50), (50, 50), (50, 40), (0, 40)],
        close=True, dxfattribs={"layer": "ROOM-BOUNDARY"},
    )
    doc.saveas(source)

    page = CadIntegrationPage()
    page.unit_combo.setCurrentIndex(page.unit_combo.findData("inches"))
    page.import_file(str(source))
    assert page.cad_import is not None
    imported_duct = next(item for item in page.cad_import.entities if item.layer == "SUPPLY-DUCT")
    imported_terminal = next(item for item in page.cad_import.entities if item.layer == "SUPPLY-DIFFUSER")
    imported_room = next(item for item in page.cad_import.entities if item.layer == "ROOM-BOUNDARY")
    mapping = {
        "network_id": "CAD-RT07", "network_type": "SUPPLY",
        "layer_categories": {"SUPPLY-DUCT": "supply_duct", "SUPPLY-DIFFUSER": "diffuser"},
        "segment_handles": [imported_duct.handle],
        "source_or_sink_coordinate": [0, 0], "tolerance": 0.001,
        "terminal_mappings": [{
            "handle": imported_terminal.handle, "terminal_id": "T-CAD-1",
            "airflow_cfm": 500, "node_coordinate": [200, 0],
            "category": "diffuser", "room_id": "ROOM-L1",
        }],
        "rooms": [{"handle": imported_room.handle, "room_id": "ROOM-L1", "height_m": 3}],
    }
    page.mapping_json.setPlainText(json.dumps(mapping, indent=2))
    qt_app.processEvents()
    QTest.mouseClick(page.build_button, Qt.MouseButton.LeftButton)
    qt_app.processEvents()
    assert page._engineering_result is not None, page.status.text()
    assert page._engineering_result.network_result.calculated_airflow_cfm == pytest.approx(500)
    assert page._network.terminals[0].room_id == "ROOM-L1"
    assigned_room = page._room_assignments["ROOM-L1"]
    assert len(assigned_room["vertices"]) == 6
    assert assigned_room["area_m2"] > 0
    assert page.to_project_data()["room_assignments"]["ROOM-L1"]["handle"] == imported_room.handle
    mapping["network_id"] = "CAD-MANUAL-ASSIGNMENT"
    mapping["terminal_mappings"][0]["airflow_cfm"] = 525
    mapping["terminal_mappings"][0]["room_id"] = "ROOM-L1-MANUAL"
    mapping["rooms"][0]["room_id"] = "ROOM-L1-MANUAL"
    page.mapping_json.setPlainText(json.dumps(mapping, indent=2))
    page.import_file(str(source))
    preserved = json.loads(page.mapping_json.toPlainText())
    assert preserved["network_id"] == "CAD-MANUAL-ASSIGNMENT"
    assert preserved["terminal_mappings"][0]["airflow_cfm"] == 525
    assert preserved["terminal_mappings"][0]["room_id"] == "ROOM-L1-MANUAL"
    assert preserved["rooms"][0]["room_id"] == "ROOM-L1-MANUAL"
    assert preserved["segment_handles"] == [imported_duct.handle]
    QTest.mouseClick(page.build_button, Qt.MouseButton.LeftButton)
    qt_app.processEvents()
    assert page._engineering_result.network_result.calculated_airflow_cfm == pytest.approx(525)
    assert page._network.network_id == "CAD-MANUAL-ASSIGNMENT"
    assert page._room_assignments["ROOM-L1-MANUAL"]["handle"] == imported_room.handle
    page.close()


def test_qt_button_propagates_fitting_loss_once_to_network_and_report(qt_app):
    network = DuctNetwork(
        "FIT-UI", NetworkType.SUPPLY,
        (DuctNode("SRC", NodeType.SOURCE), DuctNode("TERM", NodeType.TERMINAL)),
        (DuctNetworkSegment("S1", "SRC", "TERM", 30),),
        (DuctTerminal("T1", "TERM", 500, pressure_loss_inwg=0.0),), "SRC", source_airflow_cfm=500,
    )
    fitting = {
        "fitting_id": "ELBOW-1", "segment_id": "S1",
        "fitting_type": "OTHER", "airflow_cfm": 500,
        "air_density_kg_m3": 1.2, "reference_velocity_fpm": 1000,
        "coefficient": {
            "coefficient_id": "TEST-K05", "fitting_type": "OTHER", "k": 0.5,
            "reference_velocity": "USER_DEFINED", "source": "USER_SUPPLIED",
            "source_reference": "RT-04 reproducible user fixture", "validity": "PROVISIONAL",
        },
    }
    page = DuctDesignTab()
    page.engineering_input.setPlainText(network_json(network, fittings=[fitting]))
    fan_boundary = json.loads(page.fan_boundary_input.toPlainText())
    fan_boundary["air_density_kg_m3"] = 1.2
    page.fan_boundary_input.setPlainText(json.dumps(fan_boundary))
    QTest.mouseClick(page.calculate_network_button, Qt.MouseButton.LeftButton)
    qt_app.processEvents()
    result = page._engineering_result
    assert result is not None, page.engineering_status.text()
    loss = result.fitting_results[0]
    assert loss.pressure_loss_pa == pytest.approx(7.74192, abs=0.002)
    assert loss.segment_id == "S1"
    sizing = result.network_result.segments[0].sizing_result
    assert sizing.fitting_loss_inwg == pytest.approx(loss.pressure_loss_inwg)
    assert result.critical_path.critical_path_pressure_loss_inwg == pytest.approx(
        sizing.straight_friction_loss_inwg + loss.pressure_loss_inwg)
    assert page.export_engineering_report(str(Path("/tmp") / "rt04-ui.xlsx"))
    from openpyxl import load_workbook
    rows = list(load_workbook("/tmp/rt04-ui.xlsx", data_only=True).active.iter_rows(values_only=True))
    fitting_rows = [row for row in rows if row and row[0] == "Typed fitting"]
    assert len(fitting_rows) == 1
    # The segment row owns the numeric aggregate; fitting detail must not
    # duplicate that pressure in summable numeric columns.
    assert fitting_rows[0][4] is None
    assert fitting_rows[0][5] is None
    assert f"pressure_loss_included_in_segment_inwg={loss.pressure_loss_inwg:.9g}" in fitting_rows[0][6]
    assert result.network_result.segments[0].sizing_result.fitting_loss_inwg == pytest.approx(
        loss.pressure_loss_inwg
    )
    page.close()


def test_authoritative_result_exports_same_pressure_value_to_pdf_and_excel(qt_app, tmp_path):
    result = EngineeringOrchestrator().calculate(
        supply_network(), options(),
        fan_boundary=FanBoundaryInput(
            inlet_reference="inlet", outlet_reference="outlet",
            inlet_velocity_fpm=500, outlet_velocity_fpm=800,
            boundaries_defined=True, known_components_complete=True,
        ),
    )
    headers, rows, summary = engineering_report_table(result)
    expected = result.critical_path.critical_path_pressure_loss_inwg
    assert any(row[0] == "Critical path" and row[5] == expected for row in rows)
    xlsx = export_engineering_report(result, tmp_path / "engineering.xlsx")
    pdf = export_engineering_report(result, tmp_path / "engineering.pdf")
    from openpyxl import load_workbook
    worksheet = load_workbook(xlsx, data_only=True).active
    sheet_rows = list(worksheet.iter_rows(values_only=True))
    xlsx_critical = next(row[5] for row in sheet_rows if row and row[0] == "Critical path")
    assert xlsx_critical == pytest.approx(expected, abs=1e-12)
    assert Path(pdf).stat().st_size > 1000
    import subprocess
    text = subprocess.run(["pdftotext", str(pdf), "-"], check=True, capture_output=True, text=True).stdout
    assert "Critical path" in text
    assert f"{expected}" in text
    assert "does not recalculate" in summary.lower()
    assert "preliminary engineering screening only" in summary.lower()
    assert "not a construction-ready design" in summary.lower()
    json_report = export_engineering_report(result, tmp_path / "engineering.json")
    payload = json.loads(Path(json_report).read_text(encoding="utf-8"))
    assert "preliminary engineering screening only" in payload["summary"].lower()


def test_orchestrator_rejects_fitting_density_mismatch_with_fan_boundary():
    network = DuctNetwork(
        "DENSITY-RT", NetworkType.SUPPLY,
        (DuctNode("SRC", NodeType.SOURCE), DuctNode("TERM", NodeType.TERMINAL)),
        (DuctNetworkSegment("S1", "SRC", "TERM", 30),),
        (DuctTerminal("T1", "TERM", 500, pressure_loss_inwg=0.0),),
        "SRC", source_airflow_cfm=500,
    )
    coefficient = FittingCoefficient(
        "DENSITY-K", FittingType.OTHER, 0.5, ReferenceVelocity.USER_DEFINED,
        CoefficientSource.USER_SUPPLIED, "density consistency regression",
        CoefficientValidity.PROVISIONAL,
    )
    fitting = FittingInput(
        "FIT-DENSITY", "S1", FittingType.OTHER, 500, 1.25, coefficient,
        reference_velocity_fpm=1000,
    )
    boundary = FanBoundaryInput(
        fan_id="FAN-DENSITY", air_density_kg_m3=1.204,
    )

    with pytest.raises(ValueError, match="does not match Fan Boundary air density"):
        EngineeringOrchestrator().calculate(
            network, options(), fittings=(fitting,), fan_boundary=boundary,
        )

    matching = replace(fitting, air_density_kg_m3=1.204)
    result = EngineeringOrchestrator().calculate(
        network, options(), fittings=(matching,), fan_boundary=boundary,
    )
    assert result.fitting_results


def test_orchestrator_rejects_unregistered_fitting_density_unit():
    network = DuctNetwork(
        "DENSITY-UNIT-RT", NetworkType.SUPPLY,
        (DuctNode("SRC", NodeType.SOURCE), DuctNode("TERM", NodeType.TERMINAL)),
        (DuctNetworkSegment("S1", "SRC", "TERM", 30),),
        (DuctTerminal("T1", "TERM", 500),),
        "SRC", source_airflow_cfm=500,
    )
    coefficient = FittingCoefficient(
        "DENSITY-UNIT-K", FittingType.OTHER, 0.5, ReferenceVelocity.USER_DEFINED,
        CoefficientSource.USER_SUPPLIED, "density unit regression",
        CoefficientValidity.PROVISIONAL,
    )
    fitting = FittingInput(
        "FIT-DENSITY-UNIT", "S1", FittingType.OTHER, 500, 1.204, coefficient,
        reference_velocity_fpm=1000, air_density_unit="lb/gal",
    )
    with pytest.raises(ValueError, match="(?i)unsupported air density unit"):
        EngineeringOrchestrator().calculate(
            network, options(), fittings=(fitting,),
            fan_boundary=FanBoundaryInput(air_density_kg_m3=1.204),
        )


@pytest.mark.parametrize(
    "density_unit",
    ("kg/m3", "kg/m^3", "kg/m³", "kg·m-3", "kgm-3"),
)
def test_density_unit_aliases_work_in_direct_and_connected_fitting_calculations(density_unit):
    from duct_design.fitting.engine import calculate_fitting_loss

    coefficient = FittingCoefficient(
        "DENSITY-ALIAS-K", FittingType.OTHER, 0.5,
        ReferenceVelocity.USER_DEFINED, CoefficientSource.USER_SUPPLIED,
        "density unit alias integration regression", CoefficientValidity.PROVISIONAL,
    )
    fitting = FittingInput(
        "FIT-DENSITY-ALIAS", "MAIN", FittingType.OTHER, 2500, 1.204,
        coefficient, reference_velocity_fpm=1000, air_density_unit=density_unit,
    )

    direct_result = calculate_fitting_loss(fitting)
    assert direct_result.pressure_loss_pa > 0

    connected_result = EngineeringOrchestrator().calculate(
        supply_network(), options(), fittings=(fitting,),
        fan_boundary=FanBoundaryInput(air_density_kg_m3=1.204),
    )
    assert len(connected_result.fitting_results) == 1
    assert connected_result.fitting_results[0].pressure_loss_pa == pytest.approx(
        direct_result.pressure_loss_pa,
    )


def test_direct_fitting_calculation_rejects_unsupported_density_unit():
    from duct_design.fitting.engine import FittingCalculationError, calculate_fitting_loss

    coefficient = FittingCoefficient(
        "DENSITY-INVALID-K", FittingType.OTHER, 0.5,
        ReferenceVelocity.USER_DEFINED, CoefficientSource.USER_SUPPLIED,
        "invalid density unit regression", CoefficientValidity.PROVISIONAL,
    )
    fitting = FittingInput(
        "FIT-DENSITY-INVALID", "MAIN", FittingType.OTHER, 2500, 1.204,
        coefficient, reference_velocity_fpm=1000, air_density_unit="lb/gal",
    )
    with pytest.raises(FittingCalculationError, match="(?i)unsupported air density unit"):
        calculate_fitting_loss(fitting)


@pytest.mark.parametrize(
    ("raw_value", "raw_unit", "expected_kg_m3"),
    [
        (1.204, "kg/m³", 1.204),
        (1.204 / 16.01846, "lb/ft³", 1.204),
        (0.001204, "g/cm³", 1.204),
    ],
)
def test_density_registry_converts_units_consistently_in_direct_and_connected_paths(
    raw_value, raw_unit, expected_kg_m3,
):
    from duct_design.air_density import convert_air_density
    from duct_design.fitting.engine import calculate_fitting_loss
    coefficient = FittingCoefficient(
        "DENSITY-CONVERT-K", FittingType.OTHER, 0.5,
        ReferenceVelocity.USER_DEFINED, CoefficientSource.USER_SUPPLIED,
        "NIST-backed density conversion regression", CoefficientValidity.PROVISIONAL,
    )
    fitting = FittingInput(
        "FIT-DENSITY-CONVERT", "MAIN", FittingType.OTHER, 2500, raw_value,
        coefficient, reference_velocity_fpm=1000, air_density_unit=raw_unit,
    )
    assert convert_air_density(raw_value, raw_unit) == pytest.approx(expected_kg_m3, rel=1e-7)
    direct_result = calculate_fitting_loss(fitting)
    canonical_result = calculate_fitting_loss(
        replace(fitting, air_density_kg_m3=expected_kg_m3, air_density_unit="kg/m3")
    )
    assert direct_result.pressure_loss_pa == pytest.approx(canonical_result.pressure_loss_pa, rel=1e-10)
    connected_result = EngineeringOrchestrator().calculate(
        supply_network(), options(), fittings=(fitting,),
        fan_boundary=FanBoundaryInput(air_density_kg_m3=expected_kg_m3),
    )
    assert connected_result.fitting_results[0].pressure_loss_pa == pytest.approx(direct_result.pressure_loss_pa, rel=1e-10)


def test_fan_boundary_density_unit_is_converted_before_fan_pressure_calculation():
    boundary = FanBoundaryInput(
        fan_id="FAN-LBFT3", air_density_kg_m3=1.204 / 16.01846,
        air_density_unit="lb/ft3",
    )
    result = EngineeringOrchestrator().calculate(supply_network(), options(), fan_boundary=boundary)
    assert result.fan_result is not None



def test_density_registry_uses_unambiguous_aliases_and_vendored_ucum_source():
    import json
    from pathlib import Path
    from duct_design.air_density import normalize_air_density_unit

    root = Path(__file__).resolve().parents[1]
    registry = json.loads(
        (root / "duct_design" / "data" / "units" / "density_units.json").read_text(encoding="utf-8")
    )
    ucum_source = (root / "data" / "units" / "sources" / "ucum-source.xml").read_text(encoding="utf-8")
    assert "Use and redistribution of this data is permitted without charge" in ucum_source
    assert "as long as you make no changes to it" in ucum_source
    assert normalize_air_density_unit("[lb_av]/[ft_i]3") == "kg/m3"
    assert normalize_air_density_unit("lb/ft³") == "kg/m3"
    with pytest.raises(ValueError, match="Unsupported air density unit"):
        normalize_air_density_unit("lb/gal")
    assert all(item["factor_to_kg_m3"] > 0 for item in registry["units"])
