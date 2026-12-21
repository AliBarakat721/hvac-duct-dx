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


def test_cad_page_generates_preview_and_exports_routed_dxf(tmp_path):
    app = QApplication.instance() or QApplication([])
    page = CadIntegrationPage()
    page.set_spatial_routing_snapshot_provider(_snapshot)
    page.p6_obstacle_layers.setPlainText("A-WALL")

    assert page.generate_spatial_routes()
    assert page.p6_export_button.isEnabled()
    assert page.p6_schedule_button.isEnabled()
    assert page.p6_preview.scene.items()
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
    assert len(document.modelspace().query("LWPOLYLINE")) == 2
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
