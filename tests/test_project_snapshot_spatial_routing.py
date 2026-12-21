from dataclasses import replace
from shapely.geometry import Point, Polygon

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
from duct_design.engine import DuctDesignOptions
from duct_design.routing import route_and_size_project, route_project_snapshot
from duct_design.routing.project_adapter import RoutedNetwork
from duct_design.routing.project_snapshot_adapter import (
    _route_intersection_diagnostics,
    _topology_diagnostics,
)
from duct_design.routing.project_snapshot_adapter import (
    _external_network_reservations,
    _main_trunk_segment_ids,
)
import duct_design.routing.project_snapshot_adapter as snapshot_adapter
from duct_design.routing.spatial_router import RouteSegment, RoutedSegment, RoutingOptions


def _placement(x, y):
    return SpatialPlacement(DataAvailability.AVAILABLE, x_m=x, y_m=y)


def _project_snapshot(*, terminal_dependency="CURRENT", include_second_terminal=True):
    network = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="SRC",
        system_id="SYS-1",
        mapped_room_ids=("ROOM-A", "ROOM-B") if include_second_terminal else ("ROOM-A",),
        nodes=(
            DuctNodeSnapshot("SRC", "SOURCE"),
            DuctNodeSnapshot("J", "JUNCTION"),
            DuctNodeSnapshot("NA", "TERMINAL"),
            *(
                (DuctNodeSnapshot("NB", "TERMINAL"),)
                if include_second_terminal else ()
            ),
        ),
        segments=(
            DuctSegmentSnapshot("MAIN", "SRC", "J", 20.0, 992.0, 18.0, 10.0),
            DuctSegmentSnapshot("BR-A", "J", "NA", 12.0, 396.0, 10.0, 8.0),
            *(
                (DuctSegmentSnapshot("BR-B", "J", "NB", 14.0, 596.0, 12.0, 8.0),)
                if include_second_terminal else ()
            ),
        ),
        dependency_status="CURRENT",
    )
    equipment = EquipmentPlacementSnapshot(
        equipment_role="indoor_unit",
        persistent_id="IDU-1",
        identity_availability=DataAvailability.AVAILABLE,
        system_id="SYS-1",
        placement=_placement(0.0, 5.0),
    )
    relationships = (
        RelationshipExportSnapshot(
            relationship_id="REL-A",
            relationship_type="room_indoor_unit",
            status="resolved",
            source="manual",
            room_id="ROOM-A",
            indoor_unit_id="IDU-1",
            system_id="SYS-1",
        ),
        *(
            (RelationshipExportSnapshot(
                relationship_id="REL-B",
                relationship_type="room_indoor_unit",
                status="resolved",
                source="manual",
                room_id="ROOM-B",
                indoor_unit_id="IDU-1",
                system_id="SYS-1",
            ),)
            if include_second_terminal else ()
        ),
    )
    terminal_relationships = (
        RelationshipExportSnapshot(
            relationship_id="ROOM-TERM-A",
            relationship_type="room_terminal",
            status="resolved",
            source="manual",
            room_id="ROOM-A",
            system_id="SYS-1",
            terminal_id="TS-A",
            air_terminal_id="DIFF-A",
            air_terminal_kind="diffuser",
        ),
        RelationshipExportSnapshot(
            relationship_id="TERM-NET-A",
            relationship_type="terminal_network",
            status="resolved",
            source="manual",
            system_id="SYS-1",
            terminal_id="TS-A",
            network_id="SUP-1",
            node_id="NA",
        ),
        *(
            (
                RelationshipExportSnapshot(
                    relationship_id="ROOM-TERM-B",
                    relationship_type="room_terminal",
                    status="resolved",
                    source="manual",
                    room_id="ROOM-B",
                    system_id="SYS-1",
                    terminal_id="TS-B",
                    air_terminal_id="DIFF-B",
                    air_terminal_kind="diffuser",
                ),
                RelationshipExportSnapshot(
                    relationship_id="TERM-NET-B",
                    relationship_type="terminal_network",
                    status="resolved",
                    source="manual",
                    system_id="SYS-1",
                    terminal_id="TS-B",
                    network_id="SUP-1",
                    node_id="NB",
                ),
            )
            if include_second_terminal else ()
        ),
    )
    relationships = (*relationships, *terminal_relationships)
    terminals = (
        TerminalPlacementSnapshot(
            air_terminal_id="DIFF-A",
            identity_availability=DataAvailability.AVAILABLE,
            air_terminal_kind="diffuser",
            project_room_id="ROOM-A",
            system_id="SYS-1",
            terminal_id="TS-A",
            network_id="SUP-1",
            node_id="NA",
            airflow_cfm=396.0,
            placement=_placement(10.0, 0.0),
            dependency_status=terminal_dependency,
        ),
        *(
            (TerminalPlacementSnapshot(
                air_terminal_id="DIFF-B",
                identity_availability=DataAvailability.AVAILABLE,
                air_terminal_kind="diffuser",
                project_room_id="ROOM-B",
                system_id="SYS-1",
                terminal_id="TS-B",
                network_id="SUP-1",
                node_id="NB",
                airflow_cfm=596.0,
                placement=_placement(10.0, 10.0),
                dependency_status=terminal_dependency,
            ),)
            if include_second_terminal else ()
        ),
    )
    return ProjectCadExportSnapshot(
        dependency_status="CURRENT",
        equipment=(equipment,),
        terminals=terminals,
        relationships=relationships,
        networks=(network,),
    )


def test_project_snapshot_routes_source_main_and_terminal_branches():
    result = route_project_snapshot(snapshot=_project_snapshot())
    assert result.is_complete
    routed = result.networks[0]
    assert routed.network_type == "SUPPLY"
    assert {item.segment_id for item in routed.routes} == {"MAIN", "BR-A", "BR-B"}
    main = next(item for item in routed.routes if item.segment_id == "MAIN")
    assert main.points_m[0] == (0.0, 5.0)
    assert main.points_m[-1] == (10.0, 5.0)
    assert main.required_width_m == 18.0 * 0.0254


def test_project_snapshot_rejects_stale_terminal_placement():
    result = route_project_snapshot(
        snapshot=_project_snapshot(terminal_dependency="STALE")
    )
    assert not result.is_complete
    assert result.networks[0].routes == ()
    assert any(item.code == "TERMINAL_NOT_CURRENT" for item in result.networks[0].diagnostics)


def test_project_snapshot_requires_unique_indoor_unit_relationship():
    snapshot = _project_snapshot()
    duplicate = RelationshipExportSnapshot(
        relationship_id="REL-C",
        relationship_type="room_indoor_unit",
        status="resolved",
        source="manual",
        room_id="ROOM-B",
        indoor_unit_id="IDU-OTHER",
        system_id="SYS-1",
    )
    snapshot = ProjectCadExportSnapshot(
        dependency_status=snapshot.dependency_status,
        equipment=snapshot.equipment,
        terminals=snapshot.terminals,
        relationships=(*snapshot.relationships, duplicate),
        networks=snapshot.networks,
    )
    result = route_project_snapshot(snapshot=snapshot)
    assert not result.is_complete
    assert any(item.code == "SOURCE_EQUIPMENT_AMBIGUOUS" for item in result.networks[0].diagnostics)


def test_conflicting_terminal_node_placements_remain_ambiguous_after_later_candidates():
    snapshot = _project_snapshot(include_second_terminal=False)
    first = snapshot.terminals[0]
    conflicting = replace(
        first,
        air_terminal_id="DIFF-C",
        terminal_id="TS-C",
        placement=_placement(11.0, 0.0),
    )
    later = replace(
        first,
        air_terminal_id="DIFF-D",
        terminal_id="TS-D",
        placement=_placement(10.0, 0.0),
    )
    relationships = (
        *snapshot.relationships,
        RelationshipExportSnapshot(
            relationship_id="ROOM-TERM-C",
            relationship_type="room_terminal",
            status="resolved",
            source="manual",
            room_id="ROOM-A",
            system_id="SYS-1",
            terminal_id="TS-C",
            air_terminal_id="DIFF-C",
            air_terminal_kind="diffuser",
        ),
        RelationshipExportSnapshot(
            relationship_id="TERM-NET-C",
            relationship_type="terminal_network",
            status="resolved",
            source="manual",
            system_id="SYS-1",
            terminal_id="TS-C",
            network_id="SUP-1",
            node_id="NA",
        ),
        RelationshipExportSnapshot(
            relationship_id="ROOM-TERM-D",
            relationship_type="room_terminal",
            status="resolved",
            source="manual",
            room_id="ROOM-A",
            system_id="SYS-1",
            terminal_id="TS-D",
            air_terminal_id="DIFF-D",
            air_terminal_kind="diffuser",
        ),
        RelationshipExportSnapshot(
            relationship_id="TERM-NET-D",
            relationship_type="terminal_network",
            status="resolved",
            source="manual",
            system_id="SYS-1",
            terminal_id="TS-D",
            network_id="SUP-1",
            node_id="NA",
        ),
    )
    snapshot = replace(
        snapshot,
        terminals=(first, conflicting, later),
        relationships=relationships,
    )

    result = route_project_snapshot(snapshot=snapshot)

    assert not result.is_complete
    assert any(
        item.code == "CONFLICTING_TERMINAL_NODE_PLACEMENTS"
        for item in result.networks[0].diagnostics
    )
    assert any(
        item.code == "NODE_PLACEMENT_UNAVAILABLE" and item.element_id == "NA"
        for item in result.networks[0].diagnostics
    )


def test_project_snapshot_does_not_guess_missing_terminal_coordinates():
    snapshot = _project_snapshot()
    first = snapshot.terminals[0]
    missing = TerminalPlacementSnapshot(
        air_terminal_id=first.air_terminal_id,
        identity_availability=first.identity_availability,
        air_terminal_kind=first.air_terminal_kind,
        project_room_id=first.project_room_id,
        system_id=first.system_id,
        terminal_id=first.terminal_id,
        network_id=first.network_id,
        node_id=first.node_id,
        placement=SpatialPlacement.unavailable(DataAvailability.COORDINATE_UNAVAILABLE),
        dependency_status="CURRENT",
    )
    snapshot = ProjectCadExportSnapshot(
        dependency_status=snapshot.dependency_status,
        equipment=snapshot.equipment,
        terminals=(missing, *snapshot.terminals[1:]),
        relationships=snapshot.relationships,
        networks=snapshot.networks,
    )
    result = route_project_snapshot(snapshot=snapshot)
    assert not result.is_complete
    assert any(
        item.code == "TERMINAL_PLACEMENT_UNAVAILABLE"
        for item in result.networks[0].diagnostics
    )



def test_unconnected_centerline_crossings_are_reported():
    network = DuctNetworkExportSnapshot(
        network_id="CROSS",
        network_type="SUPPLY",
        source_node_id="A",
        system_id="SYS-1",
        nodes=(
            DuctNodeSnapshot("A", "SOURCE"),
            DuctNodeSnapshot("B", "TERMINAL"),
            DuctNodeSnapshot("C", "JUNCTION"),
            DuctNodeSnapshot("D", "TERMINAL"),
        ),
        segments=(
            DuctSegmentSnapshot("S-1", "A", "B", 2.0, 100.0, 8.0, 8.0),
            DuctSegmentSnapshot("S-2", "C", "D", 2.0, 100.0, 8.0, 8.0),
        ),
        dependency_status="CURRENT",
    )
    routes = (
        RoutedSegment("S-1", ((0.0, 0.0), (2.0, 2.0)), 2.828, 0, 0.2),
        RoutedSegment("S-2", ((0.0, 2.0), (2.0, 0.0)), 2.828, 0, 0.2),
    )
    diagnostics = _route_intersection_diagnostics(
        network,
        routes,
        {"A": (0.0, 0.0), "B": (2.0, 2.0), "C": (0.0, 2.0), "D": (2.0, 0.0)},
    )
    assert len(diagnostics) == 1
    assert diagnostics[0].code == "ROUTE_INTERSECTION"



def test_single_terminal_junction_gets_non_degenerate_generated_waypoint():
    result = route_project_snapshot(
        snapshot=_project_snapshot(include_second_terminal=False)
    )
    assert result.is_complete
    main = next(item for item in result.networks[0].routes if item.segment_id == "MAIN")
    branch = next(item for item in result.networks[0].routes if item.segment_id == "BR-A")
    assert main.points_m[-1] == branch.points_m[0]
    assert main.points_m[-1] == (5.0, 2.5)
    assert branch.centerline_length_m > 0



def test_return_network_routes_from_verified_return_grille_to_indoor_unit_sink():
    supply_snapshot = _project_snapshot(include_second_terminal=False)
    source_network = supply_snapshot.networks[0]
    return_network = replace(
        source_network,
        network_id="RET-1",
        network_type="RETURN",
        source_node_id="SRC",
        sink_node_id="SRC",
        nodes=(
            DuctNodeSnapshot("NA", "TERMINAL"),
            DuctNodeSnapshot("SRC", "SINK"),
        ),
        segments=(
            DuctSegmentSnapshot("RET-SEG", "NA", "SRC", 12.0, 396.0, 12.0, 8.0),
        ),
    )
    terminal = replace(
        supply_snapshot.terminals[0],
        air_terminal_kind="return_grille",
        network_id="RET-1",
    )
    relationships = tuple(
        replace(
            relationship,
            air_terminal_kind=(
                "return_grille"
                if relationship.relationship_type == "room_terminal"
                else relationship.air_terminal_kind
            ),
            network_id=(
                "RET-1"
                if relationship.relationship_type == "terminal_network"
                else relationship.network_id
            ),
        )
        for relationship in supply_snapshot.relationships
    )
    snapshot = replace(
        supply_snapshot,
        terminals=(terminal,),
        relationships=relationships,
        networks=(return_network,),
    )
    result = route_project_snapshot(snapshot=snapshot)
    assert result.is_complete
    routed = result.networks[0]
    assert routed.network_type == "RETURN"
    route = routed.routes[0]
    assert route.segment_id == "RET-SEG"
    assert route.points_m[0] == (10.0, 0.0)
    assert route.points_m[-1] == (0.0, 5.0)



def test_nested_junction_waypoints_use_the_local_parent_anchor():
    snapshot = _project_snapshot(include_second_terminal=False)
    nested = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="SRC",
        system_id="SYS-1",
        mapped_room_ids=("ROOM-A",),
        nodes=(
            DuctNodeSnapshot("SRC", "SOURCE"),
            DuctNodeSnapshot("J1", "JUNCTION"),
            DuctNodeSnapshot("J2", "JUNCTION"),
            DuctNodeSnapshot("NA", "TERMINAL"),
        ),
        segments=(
            DuctSegmentSnapshot("MAIN", "SRC", "J1", 10.0, 500.0, 18.0, 10.0),
            DuctSegmentSnapshot("TRUNK-2", "J1", "J2", 5.0, 500.0, 14.0, 8.0),
            DuctSegmentSnapshot("BR-A", "J2", "NA", 8.0, 500.0, 10.0, 8.0),
        ),
        dependency_status="CURRENT",
    )
    snapshot = ProjectCadExportSnapshot(
        dependency_status=snapshot.dependency_status,
        equipment=snapshot.equipment,
        terminals=snapshot.terminals,
        relationships=snapshot.relationships,
        networks=(nested,),
    )
    result = route_project_snapshot(snapshot=snapshot)
    assert result.is_complete
    routes = {item.segment_id: item for item in result.networks[0].routes}
    assert routes["MAIN"].points_m[-1] == (5.0, 2.5)
    assert routes["TRUNK-2"].points_m[0] == (5.0, 2.5)
    assert routes["TRUNK-2"].points_m[-1] == (7.5, 1.25)
    assert routes["BR-A"].points_m[0] == (7.5, 1.25)



def test_waypoint_generation_rejects_cyclic_p4_topology():
    snapshot = _project_snapshot(include_second_terminal=False)
    cyclic = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="SRC",
        system_id="SYS-1",
        mapped_room_ids=("ROOM-A",),
        nodes=(
            DuctNodeSnapshot("SRC", "SOURCE"),
            DuctNodeSnapshot("J", "JUNCTION"),
            DuctNodeSnapshot("NA", "TERMINAL"),
        ),
        segments=(
            DuctSegmentSnapshot("MAIN", "SRC", "J", 10.0, 500.0, 18.0, 10.0),
            DuctSegmentSnapshot("CYCLE", "J", "SRC", 2.0, 500.0, 18.0, 10.0),
            DuctSegmentSnapshot("BR-A", "J", "NA", 8.0, 500.0, 10.0, 8.0),
        ),
        dependency_status="CURRENT",
    )
    snapshot = ProjectCadExportSnapshot(
        dependency_status=snapshot.dependency_status,
        equipment=snapshot.equipment,
        terminals=snapshot.terminals,
        relationships=snapshot.relationships,
        networks=(cyclic,),
    )
    result = route_project_snapshot(snapshot=snapshot)
    assert not result.is_complete
    assert any(item.code == "TOPOLOGY_CYCLE" for item in result.networks[0].diagnostics)



def test_supply_and_return_routes_share_only_a_bounded_indoor_unit_connection_zone():
    base = _project_snapshot(include_second_terminal=False)
    supply = base.networks[0]
    equipment = replace(
        base.equipment[0],
        placement=_placement(0.0, 0.0),
    )
    return_network = DuctNetworkExportSnapshot(
        network_id="RET-1",
        network_type="RETURN",
        source_node_id="RSINK",
        sink_node_id="RSINK",
        system_id="SYS-1",
        mapped_room_ids=("ROOM-B",),
        nodes=(
            DuctNodeSnapshot("RTERM", "TERMINAL"),
            DuctNodeSnapshot("RSINK", "SINK"),
        ),
        segments=(
            DuctSegmentSnapshot("RET-SEG", "RTERM", "RSINK", 12.0, 396.0, 12.0, 8.0),
        ),
        dependency_status="CURRENT",
    )
    return_terminal = TerminalPlacementSnapshot(
        air_terminal_id="RG-B",
        identity_availability=DataAvailability.AVAILABLE,
        air_terminal_kind="return_grille",
        project_room_id="ROOM-B",
        system_id="SYS-1",
        terminal_id="TS-B",
        network_id="RET-1",
        node_id="RTERM",
        airflow_cfm=396.0,
        placement=_placement(0.0, 10.0),
        dependency_status="CURRENT",
    )
    relationships = (
        *base.relationships,
        RelationshipExportSnapshot(
            relationship_id="ROOM-IDU-B",
            relationship_type="room_indoor_unit",
            status="resolved",
            source="manual",
            room_id="ROOM-B",
            indoor_unit_id="IDU-1",
            system_id="SYS-1",
        ),
        RelationshipExportSnapshot(
            relationship_id="ROOM-RET-B",
            relationship_type="room_terminal",
            status="resolved",
            source="manual",
            room_id="ROOM-B",
            system_id="SYS-1",
            terminal_id="TS-B",
            air_terminal_id="RG-B",
            air_terminal_kind="return_grille",
        ),
        RelationshipExportSnapshot(
            relationship_id="RET-NET-B",
            relationship_type="terminal_network",
            status="resolved",
            source="manual",
            system_id="SYS-1",
            terminal_id="TS-B",
            network_id="RET-1",
            node_id="RTERM",
        ),
    )
    snapshot = ProjectCadExportSnapshot(
        dependency_status="CURRENT",
        equipment=(equipment,),
        terminals=(*base.terminals, return_terminal),
        relationships=relationships,
        networks=(supply, return_network),
    )
    result = route_project_snapshot(snapshot=snapshot)
    assert result.is_complete
    assert {item.network_type for item in result.networks} == {"SUPPLY", "RETURN"}


def test_project_snapshot_rejects_disconnected_orphan_component():
    snapshot = _project_snapshot()
    network = snapshot.networks[0]
    network = replace(
        network,
        nodes=(*network.nodes, DuctNodeSnapshot("ORPHAN-A", "JUNCTION"),
               DuctNodeSnapshot("ORPHAN-B", "TERMINAL")),
        segments=(*network.segments,
                  DuctSegmentSnapshot("ORPHAN-BRANCH", "ORPHAN-A", "ORPHAN-B",
                                      4.0, 100.0, 8.0, 8.0)),
    )
    result = route_project_snapshot(snapshot=replace(snapshot, networks=(network,)))
    codes = {item.code for item in result.networks[0].diagnostics}
    assert "TERMINAL_UNREACHABLE" in codes
    assert "ORPHAN_SEGMENT" in codes
    assert result.networks[0].routes == ()


def test_project_snapshot_rejects_wrong_supply_segment_direction():
    snapshot = _project_snapshot()
    network = snapshot.networks[0]
    reversed_main = replace(network.segments[0], start_node_id="J", end_node_id="SRC")
    network = replace(network, segments=(reversed_main, *network.segments[1:]))
    result = route_project_snapshot(snapshot=replace(snapshot, networks=(network,)))
    assert any(item.code == "TERMINAL_UNREACHABLE"
               for item in result.networks[0].diagnostics)
    assert result.networks[0].routes == ()


def test_project_snapshot_rejects_zero_length_segment():
    snapshot = _project_snapshot()
    network = snapshot.networks[0]
    zero = replace(network.segments[0], length_ft=0.0)
    network = replace(network, segments=(zero, *network.segments[1:]))
    result = route_project_snapshot(snapshot=replace(snapshot, networks=(network,)))
    assert any(item.code == "ZERO_LENGTH_SEGMENT"
               for item in result.networks[0].diagnostics)
    assert result.networks[0].routes == ()


def test_project_snapshot_rejects_coincident_generated_junction_waypoint():
    snapshot = _project_snapshot(include_second_terminal=False)
    equipment = replace(snapshot.equipment[0], placement=_placement(10.0, 0.0))
    snapshot = replace(snapshot, equipment=(equipment,))
    result = route_project_snapshot(snapshot=snapshot)
    assert any(item.code == "JUNCTION_WAYPOINT_DEGENERATE"
               for item in result.networks[0].diagnostics)
    assert result.networks[0].routes == ()


def test_return_topology_reachability_follows_reverse_flow_toward_ahu():
    snapshot = _project_snapshot()
    network = snapshot.networks[0]
    return_segments = (
        replace(network.segments[0], start_node_id="J", end_node_id="SRC"),
        replace(network.segments[1], start_node_id="NA", end_node_id="J"),
        replace(network.segments[2], start_node_id="NB", end_node_id="J"),
    )
    return_network = replace(
        network, network_type="RETURN", sink_node_id="SRC",
        segments=return_segments,
    )
    diagnostics = _topology_diagnostics(return_network, "SRC")
    assert not any(item.code in {"TERMINAL_UNREACHABLE", "ORPHAN_SEGMENT"}
                   for item in diagnostics)


def test_nested_junction_chain_is_reachable_without_flattening_topology():
    snapshot = _project_snapshot()
    network = snapshot.networks[0]
    nested = replace(
        network,
        nodes=(*network.nodes, DuctNodeSnapshot("J-OUTER", "JUNCTION")),
        segments=(
            replace(network.segments[0], end_node_id="J-OUTER"),
            DuctSegmentSnapshot("INNER-MAIN", "J-OUTER", "J", 5.0, 200.0, 12.0, 8.0),
            *network.segments[1:],
        ),
    )
    diagnostics = _topology_diagnostics(nested, "SRC")
    assert not any(item.code in {"TERMINAL_UNREACHABLE", "ORPHAN_SEGMENT"}
                   for item in diagnostics)


def test_project_snapshot_rejects_explicit_junction_to_terminal_coincident_placement():
    snapshot = _project_snapshot()
    network = snapshot.networks[0]
    nodes = tuple(
        replace(node, placement=_placement(10.0, 0.0)) if node.node_id == "J" else node
        for node in network.nodes
    )
    network = replace(network, nodes=nodes)
    result = route_project_snapshot(snapshot=replace(snapshot, networks=(network,)))
    assert any(
        item.code == "COINCIDENT_EXPLICIT_NODE_PLACEMENTS"
        for item in result.networks[0].diagnostics
    )
    assert result.networks[0].routes == ()


def test_project_snapshot_rejects_explicit_junction_to_junction_coincident_placement():
    snapshot = _project_snapshot()
    network = snapshot.networks[0]
    junction_xy = _placement(5.0, 5.0)
    nodes = tuple(
        replace(node, placement=junction_xy) if node.node_id == "J" else node
        for node in network.nodes
    )
    nodes = (*nodes, DuctNodeSnapshot("J-OUTER", "JUNCTION", placement=junction_xy))
    segments = (
        replace(network.segments[0], end_node_id="J-OUTER"),
        DuctSegmentSnapshot("INNER-MAIN", "J-OUTER", "J", 5.0, 200.0, 12.0, 8.0),
        *network.segments[1:],
    )
    network = replace(network, nodes=nodes, segments=segments)
    result = route_project_snapshot(snapshot=replace(snapshot, networks=(network,)))
    assert any(
        item.code == "COINCIDENT_EXPLICIT_NODE_PLACEMENTS"
        for item in result.networks[0].diagnostics
    )
    assert result.networks[0].routes == ()


def test_nested_junction_network_routes_end_to_end():
    snapshot = _project_snapshot(include_second_terminal=False)
    network = snapshot.networks[0]
    outer_xy = _placement(3.0, 5.0)
    inner_xy = _placement(6.0, 5.0)
    nodes = tuple(
        replace(node, placement=inner_xy) if node.node_id == "J" else node
        for node in network.nodes
    )
    nodes = (*nodes, DuctNodeSnapshot("J-OUTER", "JUNCTION", placement=outer_xy))
    segments = (
        replace(network.segments[0], end_node_id="J-OUTER"),
        DuctSegmentSnapshot("OUTER-INNER", "J-OUTER", "J", 5.0, 200.0, 12.0, 8.0),
        *network.segments[1:],
    )
    network = replace(network, nodes=nodes, segments=segments)
    result = route_project_snapshot(snapshot=replace(snapshot, networks=(network,)))
    assert result.is_complete
    routed = result.networks[0]
    assert {route.segment_id for route in routed.routes} == {
        "MAIN", "OUTER-INNER", "BR-A"
    }
    route_map = {route.segment_id: route for route in routed.routes}
    assert route_map["MAIN"].points_m[-1] == route_map["OUTER-INNER"].points_m[0]
    assert route_map["OUTER-INNER"].points_m[-1] == route_map["BR-A"].points_m[0]


def test_supply_network_coordinator_is_used_by_project_snapshot_adapter(monkeypatch):
    calls = []
    original = snapshot_adapter.coordinate_duct_network

    def recording_coordinator(**kwargs):
        calls.append((kwargs["main_trunk_segment_ids"], kwargs["options"].max_backtracking_states))
        return original(**kwargs)

    monkeypatch.setattr(snapshot_adapter, "coordinate_duct_network", recording_coordinator)
    result = route_project_snapshot(snapshot=_project_snapshot())

    assert result.is_complete
    assert calls == [(("MAIN",), 1000)]


def test_main_trunk_detection_stops_at_first_supply_branch():
    network = _project_snapshot().networks[0]
    assert _main_trunk_segment_ids(network) == ("MAIN",)


def test_main_trunk_detection_traverses_return_toward_sink():
    snapshot = _project_snapshot(include_second_terminal=False)
    source = snapshot.networks[0]
    return_network = replace(
        source,
        network_type="RETURN",
        source_node_id="SRC",
        sink_node_id="SRC",
        nodes=(DuctNodeSnapshot("NA", "TERMINAL"), DuctNodeSnapshot("SRC", "SINK")),
        segments=(DuctSegmentSnapshot("RET-SEG", "NA", "SRC", 12.0, 396.0, 12.0, 8.0),),
    )
    assert _main_trunk_segment_ids(return_network) == ("RET-SEG",)


def test_cross_network_reservation_opens_only_the_shared_root_segment():
    snapshot = _project_snapshot(include_second_terminal=False)
    supply = snapshot.networks[0]
    accepted = RoutedNetwork(
        "SUP-1", "SUPPLY",
        (RoutedSegment("MAIN", ((0.0, 5.0), (5.0, 5.0)), 5.0, 0, 0.4),),
        (),
        expected_source_segment_ids=("MAIN",),
    )
    source_connections = {
        "SUP-1": ("IDU-1", (0.0, 5.0), 0.4),
        "RET-1": ("IDU-1", (0.0, 5.0), 0.3),
    }
    return_network = replace(
        supply, network_id="RET-1", network_type="RETURN",
        source_node_id="SRC", sink_node_id="SRC",
    )
    root_segment = RouteSegment("RET-MAIN", "NA", "SRC", 0.3)
    branch_segment = RouteSegment("RET-BRANCH", "J", "NA", 0.2)
    previous = ((supply, accepted),)

    root_reservations = _external_network_reservations(
        return_network, previous, source_connections, root_segment, RoutingOptions()
    )
    branch_reservations = _external_network_reservations(
        return_network, previous, source_connections, branch_segment, RoutingOptions()
    )

    assert root_reservations
    assert branch_reservations
    root_polygon = Polygon(
        root_reservations[0].exterior,
        holes=root_reservations[0].holes or None,
    )
    branch_polygon = Polygon(
        branch_reservations[0].exterior,
        holes=branch_reservations[0].holes or None,
    )
    assert not root_polygon.covers(Point(0.0, 5.0))
    assert branch_polygon.covers(Point(0.0, 5.0))


def test_project_snapshot_routes_return_around_previously_routed_supply_network():
    base = _project_snapshot(include_second_terminal=False)
    supply = base.networks[0]
    supply_terminal = replace(base.terminals[0], placement=_placement(10.0, 5.0))
    return_network = replace(
        supply,
        network_id="RET-1",
        network_type="RETURN",
        source_node_id="SRC",
        sink_node_id="SRC",
        nodes=(DuctNodeSnapshot("NA", "TERMINAL"), DuctNodeSnapshot("SRC", "SINK")),
        segments=(DuctSegmentSnapshot("RET-SEG", "NA", "SRC", 12.0, 396.0, 12.0, 8.0),),
    )
    return_terminal = replace(
        supply_terminal,
        air_terminal_id="RG-A",
        air_terminal_kind="return_grille",
        terminal_id="TS-R",
        network_id="RET-1",
        placement=_placement(10.0, 0.0),
    )
    return_relationships = (
        RelationshipExportSnapshot(
            relationship_id="ROOM-TERM-R", relationship_type="room_terminal",
            status="resolved", source="manual", room_id="ROOM-A", system_id="SYS-1",
            terminal_id="TS-R", air_terminal_id="RG-A", air_terminal_kind="return_grille",
        ),
        RelationshipExportSnapshot(
            relationship_id="TERM-NET-R", relationship_type="terminal_network",
            status="resolved", source="manual", system_id="SYS-1", terminal_id="TS-R",
            network_id="RET-1", node_id="NA",
        ),
    )
    snapshot = replace(
        base,
        terminals=(supply_terminal, return_terminal),
        relationships=(*base.relationships, *return_relationships),
        networks=(supply, return_network),
    )

    result = route_project_snapshot(snapshot=snapshot)

    assert result.is_complete
    return_route = next(
        route for route in result.networks[1].routes if route.segment_id == "RET-SEG"
    )
    assert return_route.points_m[0] == (10.0, 0.0)
    assert return_route.points_m[-1] == (0.0, 5.0)
    assert len(return_route.points_m) > 2

    # Cross-network reservation order must not depend on snapshot serialization.
    reversed_result = route_project_snapshot(
        snapshot=replace(snapshot, networks=tuple(reversed(snapshot.networks)))
    )
    assert reversed_result.is_complete
    assert {
        item.network_id: item.routes for item in result.networks
    } == {
        item.network_id: item.routes for item in reversed_result.networks
    }



def test_project_workflow_resizes_then_reroutes_until_widths_converge():
    snapshot = _project_snapshot()
    network = snapshot.networks[0]
    deliberately_undersized = replace(
        network,
        segments=tuple(
            replace(segment, width_in=8.0, height_in=8.0)
            for segment in network.segments
        ),
    )
    snapshot = replace(snapshot, networks=(deliberately_undersized,))
    result = route_and_size_project(
        snapshot=snapshot,
        routing_options=RoutingOptions(clearance_m=0.05),
        design_options=DuctDesignOptions(),
        max_iterations=4,
    )
    assert result.is_complete
    assert result.iterations >= 2
    assert len(result.assessments) == 1
    assessment = result.assessments[0][1]
    assert assessment.duct_dimensions_reselected
    assert assessment.route_clearance_revalidated
    assert not result.pressure_budget_complete
    assert not result.is_final_design
    assert "P6 cannot accept pressure from aggregate K" in result.diagnostics[0]
    assert not any(
        "routed again" in diagnostic
        for _, assessment in result.assessments
        for diagnostic in assessment.diagnostics
    )
    selected = {
        segment_id: width_in
        for segment_id, width_in, _height_in in assessment.selected_dimensions_in
    }
    routes = {route.segment_id: route for route in result.routing.networks[0].routes}
    assert set(routes) == set(selected)
    for segment_id, route in routes.items():
        assert route.required_width_m == selected[segment_id] * 0.0254
