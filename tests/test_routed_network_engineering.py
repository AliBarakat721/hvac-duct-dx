from duct_design.engine import DuctDesignOptions
from duct_design.routing.engineering import assess_routed_network_engineering
from duct_design.routing.project_adapter import RoutedNetwork
from duct_design.routing.spatial_router import RoutedSegment
from integration.project_cad_export import (
    DataAvailability,
    DuctNetworkExportSnapshot,
    DuctNodeSnapshot,
    DuctSegmentSnapshot,
    ProjectCadExportSnapshot,
    RelationshipExportSnapshot,
    TerminalPlacementSnapshot,
    SpatialPlacement,
)


def test_route_dependent_sizing_uses_generated_centerline_lengths():
    network = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="SRC",
        system_id="SYS-1",
        source_airflow_cfm=500.0,
        dependency_status="CURRENT",
        nodes=(
            DuctNodeSnapshot("SRC", "SOURCE"),
            DuctNodeSnapshot("TERM", "TERMINAL"),
        ),
        segments=(
            DuctSegmentSnapshot("SEG-1", "SRC", "TERM", 10.0, 500.0, 18.0, 10.0, 0.0),
        ),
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
    snapshot = ProjectCadExportSnapshot(
        dependency_status="CURRENT",
        terminals=(terminal,),
        relationships=(
            RelationshipExportSnapshot(
                relationship_id="ROOM-TERM",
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
                relationship_id="TERM-NET",
                relationship_type="terminal_network",
                status="resolved",
                source="manual",
                system_id="SYS-1",
                terminal_id="T-1",
                network_id="SUP-1",
                node_id="TERM",
            ),
        ),
        networks=(network,),
    )
    routed = RoutedNetwork(
        "SUP-1",
        "SUPPLY",
        (RoutedSegment("SEG-1", ((0.0, 0.0), (10.0, 0.0)), 10.0, 0, 0.4572),),
        (),
        expected_source_segment_ids=("SEG-1",),
    )
    assessment = assess_routed_network_engineering(
        snapshot=snapshot,
        network=network,
        routed=routed,
        options=DuctDesignOptions(),
    )
    assert assessment.network_result is not None
    assert assessment.route_lengths_ft == (("SEG-1", 10.0 / 0.3048),)
    segment_result = assessment.network_result.segments[0]
    assert segment_result.sizing_result.length_ft == 10.0 / 0.3048
    assert assessment.critical_path is not None
    assert not assessment.pressure_budget_complete
    assert not assessment.fitting_losses_fully_selected
    assert not assessment.duct_dimensions_reselected
    assert not assessment.is_final_design
    assert len(assessment.diagnostics) == 2


def test_route_dependent_sizing_rejects_missing_terminal_airflow():
    network = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="SRC",
        system_id="SYS-1",
        dependency_status="CURRENT",
        nodes=(DuctNodeSnapshot("SRC", "SOURCE"), DuctNodeSnapshot("TERM", "TERMINAL")),
        segments=(DuctSegmentSnapshot("SEG-1", "SRC", "TERM", 10.0, 500.0, 18.0, 10.0),),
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
        placement=SpatialPlacement(DataAvailability.AVAILABLE, x_m=1.0, y_m=0.0),
        dependency_status="CURRENT",
    )
    snapshot = ProjectCadExportSnapshot(
        dependency_status="CURRENT",
        terminals=(terminal,),
        networks=(network,),
    )
    routed = RoutedNetwork(
        "SUP-1", "SUPPLY",
        (RoutedSegment("SEG-1", ((0.0, 0.0), (1.0, 0.0)), 1.0, 0, 0.4572),),
        (),
        expected_source_segment_ids=("SEG-1",),
    )
    assessment = assess_routed_network_engineering(
        snapshot=snapshot, network=network, routed=routed, options=DuctDesignOptions()
    )
    assert assessment.network_result is None
    assert any("no CFM airflow" in item for item in assessment.diagnostics)


def test_route_engineering_rejects_missing_independent_source_manifest():
    network = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="SRC",
        system_id="SYS-1",
        dependency_status="CURRENT",
        nodes=(DuctNodeSnapshot("SRC", "SOURCE"), DuctNodeSnapshot("TERM", "TERMINAL")),
        segments=(DuctSegmentSnapshot("SEG-1", "SRC", "TERM", 10.0, 500.0, 18.0, 10.0),),
    )
    snapshot = ProjectCadExportSnapshot(dependency_status="CURRENT", networks=(network,))
    routed = RoutedNetwork(
        "SUP-1", "SUPPLY",
        (RoutedSegment("SEG-1", ((0.0, 0.0), (1.0, 0.0)), 1.0, 0, 0.4572),),
        (),
    )
    assessment = assess_routed_network_engineering(
        snapshot=snapshot, network=network, routed=routed, options=DuctDesignOptions()
    )
    assert assessment.network_result is None
    assert any("Independent P4 source-segment manifest" in item for item in assessment.diagnostics)
