import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import ezdxf
import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication

from duct_design.cad.qt_page import CadIntegrationPage
from integration.project_cad_export import (
    DataAvailability,
    DuctNetworkExportSnapshot,
    DuctNodeSnapshot,
    DuctSegmentSnapshot,
    EquipmentPlacementSnapshot,
    ProjectCadExportSnapshot,
    RelationshipExportSnapshot,
    SpatialPlacement,
    TerminalPlacementSnapshot,
)


def _snapshot(*, round_duct=False):
    network = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="SRC",
        system_id="SYS-1",
        mapped_room_ids=("ROOM-1",),
        nodes=(
            DuctNodeSnapshot("SRC", "SOURCE"),
            DuctNodeSnapshot("TERM", "TERMINAL"),
        ),
        segments=(
            DuctSegmentSnapshot(
                "SEG-1", "SRC", "TERM", 32.8, 500.0,
                None if round_duct else 12.0,
                None if round_duct else 8.0,
                duct_shape="ROUND" if round_duct else "RECTANGULAR",
                diameter_in=12.0 if round_duct else None,
            ),
        ),
        dependency_status="CURRENT",
    )
    equipment = EquipmentPlacementSnapshot(
        equipment_role="indoor_unit",
        persistent_id="IDU-1",
        identity_availability=DataAvailability.AVAILABLE,
        system_id="SYS-1",
        placement=SpatialPlacement(DataAvailability.AVAILABLE, x_m=0.0, y_m=0.0),
    )
    terminal = TerminalPlacementSnapshot(
        air_terminal_id="DIFF-1",
        identity_availability=DataAvailability.AVAILABLE,
        air_terminal_kind="diffuser",
        project_room_id="ROOM-1",
        system_id="SYS-1",
        terminal_id="T-1",
        network_id="SUP-1",
        node_id="TERM",
        airflow_cfm=500.0,
        placement=SpatialPlacement(DataAvailability.AVAILABLE, x_m=10.0, y_m=0.0),
        dependency_status="CURRENT",
    )
    relationships = (
        RelationshipExportSnapshot(
            relationship_id="R-IDU",
            relationship_type="room_indoor_unit",
            status="resolved",
            source="manual",
            room_id="ROOM-1",
            indoor_unit_id="IDU-1",
            system_id="SYS-1",
        ),
        RelationshipExportSnapshot(
            relationship_id="R-TERM",
            relationship_type="room_terminal",
            status="resolved",
            source="manual",
            room_id="ROOM-1",
            system_id="SYS-1",
            terminal_id="T-1",
            air_terminal_id="DIFF-1",
            air_terminal_kind="diffuser",
        ),
        RelationshipExportSnapshot(
            relationship_id="T-NET",
            relationship_type="terminal_network",
            status="resolved",
            source="manual",
            system_id="SYS-1",
            terminal_id="T-1",
            network_id="SUP-1",
            node_id="TERM",
        ),
    )
    obstacle = {
        "handle": "WALL-1",
        "kind": "LWPOLYLINE",
        "layer": "A-WALL",
        "geometry": ((5.0, 5.0), (6.0, 5.0), (6.0, 6.0), (5.0, 6.0), (5.0, 5.0)),
        "bulges": (0.0, 0.0, 0.0, 0.0, 0.0),
        "closed": True,
    }
    return ProjectCadExportSnapshot(
        dependency_status="CURRENT",
        equipment=(equipment,),
        terminals=(terminal,),
        relationships=relationships,
        networks=(network,),
        metadata={
            "cad_source_entities": {
                "DRAW-1": {
                    "target_to_m_scale": 1.0,
                    "entities": (obstacle,),
                },
            },
        },
    )




def test_project_route_resize_workflow_accepts_matching_seed_on_first_pass():
    from duct_design.routing.workflow import route_and_size_project

    result = route_and_size_project(snapshot=_snapshot(round_duct=True))

    assert result.is_complete
    assert result.iterations == 1
    assert result.assessments[0][1].route_clearance_revalidated


def test_project_route_resize_workflow_converges_and_keeps_pressure_gate_separate():
    from duct_design.routing.obstacles import route_obstacles_from_snapshot
    from duct_design.routing.workflow import route_and_size_project

    from dataclasses import replace

    snapshot = _snapshot(round_duct=True)
    network = snapshot.networks[0]
    undersized_seed = replace(network.segments[0], diameter_in=4.0)
    snapshot = replace(
        snapshot,
        networks=(replace(network, segments=(undersized_seed,)),),
    )
    obstacles = route_obstacles_from_snapshot(snapshot, obstacle_layers=("A-WALL",))
    result = route_and_size_project(snapshot=snapshot, obstacles=obstacles)

    assert result.is_complete
    assert result.iterations >= 2
    assert not result.pressure_budget_complete
    assert not result.is_final_design
    route = result.routing.networks[0].routes[0]
    selected_width, _selected_height = result.assessments[0][1].selected_dimensions_in[0][1:]
    assert route.required_width_m == pytest.approx(selected_width * 0.0254)


def test_project_route_resize_workflow_fails_closed_when_dimensions_do_not_converge(monkeypatch):
    from types import SimpleNamespace

    from duct_design.routing.engineering import RoutedEngineeringAssessment
    from duct_design.routing.project_adapter import ProjectRoutingResult, RoutedNetwork
    from duct_design.routing.spatial_router import RoutedSegment
    from duct_design.routing import workflow as workflow_module

    snapshot = _snapshot()
    route = RoutedSegment("SEG-1", ((0.0, 0.0), (10.0, 0.0)), 10.0, 0, 0.1)
    routed = ProjectRoutingResult((
        RoutedNetwork(
            "SUP-1", "SUPPLY", (route,), (),
            expected_source_segment_ids=("SEG-1",),
        ),
    ))
    monkeypatch.setattr(
        workflow_module, "route_project_snapshot", lambda **_kwargs: routed
    )
    network_result = SimpleNamespace(
        validation=SimpleNamespace(is_valid=True),
        segments=(
            SimpleNamespace(
                segment_id="SEG-1",
                sizing_result=SimpleNamespace(width_in=10.0, height_in=8.0),
            ),
        ),
    )
    assessment = RoutedEngineeringAssessment(
        network_result=network_result,
        critical_path=None,
        route_lengths_ft=(("SEG-1", 32.8),),
        diagnostics=(),
        duct_dimensions_reselected=True,
    )
    monkeypatch.setattr(
        workflow_module, "assess_routed_network_engineering",
        lambda **_kwargs: assessment,
    )

    result = workflow_module.route_and_size_project(
        snapshot=snapshot, max_iterations=2,
    )

    assert result.iterations == 2
    assert not result.is_complete
    assert any("did not converge" in item for item in result.diagnostics)



def test_project_route_resize_workflow_rejects_reroute_failure(monkeypatch):
    from types import SimpleNamespace

    from duct_design.routing.engineering import RoutedEngineeringAssessment
    from duct_design.routing.project_adapter import (
        NetworkRoutingDiagnostic, ProjectRoutingResult, RoutedNetwork,
    )
    from duct_design.routing.spatial_router import RoutedSegment
    from duct_design.routing import workflow as workflow_module

    snapshot = _snapshot()
    complete = ProjectRoutingResult((
        RoutedNetwork(
            "SUP-1", "SUPPLY",
            (RoutedSegment("SEG-1", ((0.0, 0.0), (10.0, 0.0)), 10.0, 0, 0.1),),
            (), expected_source_segment_ids=("SEG-1",),
        ),
    ))
    failed = ProjectRoutingResult((
        RoutedNetwork(
            "SUP-1", "SUPPLY", (),
            (NetworkRoutingDiagnostic("ROUTE_NOT_FOUND", "No route after resize.", "SEG-1"),),
            expected_source_segment_ids=("SEG-1",),
        ),
    ))
    calls = []

    def fake_route_project_snapshot(**_kwargs):
        calls.append(True)
        return complete if len(calls) == 1 else failed

    monkeypatch.setattr(
        workflow_module, "route_project_snapshot", fake_route_project_snapshot
    )
    network_result = SimpleNamespace(
        validation=SimpleNamespace(is_valid=True),
        segments=(
            SimpleNamespace(
                segment_id="SEG-1",
                sizing_result=SimpleNamespace(width_in=10.0, height_in=8.0),
            ),
        ),
    )
    assessment = RoutedEngineeringAssessment(
        network_result=network_result,
        critical_path=None,
        route_lengths_ft=(("SEG-1", 32.8),),
        diagnostics=(),
        duct_dimensions_reselected=True,
    )
    monkeypatch.setattr(
        workflow_module, "assess_routed_network_engineering",
        lambda **_kwargs: assessment,
    )

    result = workflow_module.route_and_size_project(snapshot=snapshot, max_iterations=3)

    assert len(calls) == 2
    assert result.iterations == 2
    assert not result.is_complete
    assert not result.routing.is_complete
    assert any("Routing is incomplete" in item for item in result.diagnostics)


def test_cad_page_generates_preview_and_exports_routed_dxf(tmp_path):
    app = QApplication.instance() or QApplication([])
    page = CadIntegrationPage()
    page.set_spatial_routing_snapshot_provider(_snapshot)
    page.p6_obstacle_layers.setPlainText("A-WALL")

    assert page.generate_spatial_routes()
    assert page.p6_export_button.isEnabled()
    assert page.p6_schedule_button.isEnabled()
    assert page.p6_preview.scene.items()
    assert any(
        item.layer == "P6_CLEARANCE_OBSTACLE"
        for item in page._p6_package.geometry.entities
    )
    assert "PRELIMINARY - NOT FOR CONSTRUCTION" in page.p6_preview.status.text()
    assert "registered obstacles" in page.p6_preview.status.text()
    page.p6_waypoints.setPlainText(
        json.dumps([[0.0, 0.0], [0.0, 1.0], [10.0, 1.0], [10.0, 0.0]])
    )
    assert page.apply_selected_p6_route_edit()
    assert "regenerate the project assessment" in page.p6_status.text().lower()
    edited_route = page._p6_routing_result.networks[0].routes[0]
    assert edited_route.bend_count == 2
    assert edited_route.centerline_length_m == 12.0
    target = tmp_path / "p6-routed.dxf"
    assert page.export_spatial_routes(str(target))
    document = ezdxf.readfile(target)
    assert document.header["$INSUNITS"] == 6
    polyline_layers = sorted(
        entity.dxf.layer
        for entity in document.modelspace().query("LWPOLYLINE")
    )
    assert polyline_layers == sorted(
        [
            "HVAC_DUCT_SUPPLY",
            "HVAC_DUCT_SUPPLY_OUTLINE",
            "P6_CLEARANCE_ENVELOPE",
            "P6_CLEARANCE_OBSTACLE",
        ]
    )
    assert any(
        entity.dxf.layer == "P6_CLEARANCE_OBSTACLE"
        for entity in document.modelspace().query("LWPOLYLINE")
    )
    text_entities = document.modelspace().query("TEXT")
    assert len(text_entities) == 3
    assert sum(item.dxf.text == "PRELIMINARY - NOT FOR CONSTRUCTION" for item in text_entities) == 1
    assert sum(item.dxf.text == "ROUTE CLEARANCE: 50 mm" for item in text_entities) == 1
    selected_width, selected_height = page._p6_dimension_overrides[("SUP-1", "SEG-1")]
    expected_size_label = f"{selected_width:g} x {selected_height:g} in"
    assert sum(item.dxf.text == expected_size_label for item in text_entities) == 1
    schedule_path = tmp_path / "p6-fittings.csv"
    assert page.export_fitting_schedule(str(schedule_path))
    assert schedule_path.exists()
    page.close()
    app.processEvents()


def test_cad_page_refuses_routing_without_approved_obstacle_layer():
    app = QApplication.instance() or QApplication([])
    page = CadIntegrationPage()
    page.set_spatial_routing_snapshot_provider(_snapshot)
    assert not page.generate_spatial_routes()
    assert not page.p6_export_button.isEnabled()
    assert "obstacle layer" in page.p6_status.text().lower()
    page.close()
    app.processEvents()



def test_project_mutation_invalidates_cached_route_and_exports():
    app = QApplication.instance() or QApplication([])
    page = CadIntegrationPage()
    page.set_spatial_routing_snapshot_provider(_snapshot)
    page.p6_obstacle_layers.setPlainText("A-WALL")
    assert page.generate_spatial_routes()
    assert page.p6_export_button.isEnabled()
    page.invalidate_spatial_routes()
    assert not page.p6_export_button.isEnabled()
    assert not page.p6_schedule_button.isEnabled()
    assert not page.p6_preview.scene.items()
    assert page.p6_route_button.isEnabled()
    page.close()
    app.processEvents()



def test_cad_page_runs_round_route_resize_and_clearance_workflow():
    app = QApplication.instance() or QApplication([])
    page = CadIntegrationPage()
    page.set_spatial_routing_snapshot_provider(lambda: _snapshot(round_duct=True))
    page.p6_obstacle_layers.setPlainText("A-WALL")

    assert page.generate_spatial_routes(), page.p6_status.text()
    route = page._p6_routing_result.networks[0].routes[0]
    selected_width_in, selected_height_in = page._p6_dimension_overrides[
        ("SUP-1", "SEG-1")
    ]

    assert selected_width_in == pytest.approx(selected_height_in)
    assert route.required_width_m == pytest.approx(selected_width_in * 0.0254)
    assert selected_width_in > 0
    assert page.p6_export_button.isEnabled()
    assert page.p6_schedule_button.isEnabled()
    assert any(
        item.layer == "HVAC_DUCT_SUPPLY_OUTLINE"
        for item in page._p6_package.geometry.entities
    )

    page.close()
    app.processEvents()


def test_p6_obstacle_layer_classification_survives_project_save_restore():
    app = QApplication.instance() or QApplication([])
    source = CadIntegrationPage()
    restored = CadIntegrationPage()
    try:
        source.p6_obstacle_layers.setPlainText("A-WALL, A-COLUMN")
        payload = source.to_project_data()

        assert payload["p6_obstacle_layers"] == "A-WALL, A-COLUMN"
        assert restored.restore_project_data(payload)
        assert restored.p6_obstacle_layers.toPlainText() == "A-WALL, A-COLUMN"
        # Derived route geometry is intentionally invalidated on restore and
        # must be regenerated from the restored inputs/current project snapshot.
        assert not restored.p6_export_button.isEnabled()
        assert not restored.p6_schedule_button.isEnabled()
    finally:
        source.close()
        restored.close()
        app.processEvents()
