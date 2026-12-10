import pytest

from duct_design.routing.editing import apply_manual_route_edit
from duct_design.routing.project_adapter import ProjectRoutingResult, RoutedNetwork
from duct_design.routing.spatial_router import RouteObstacle, RoutedSegment, RoutingOptions
from integration.project_cad_export import (
    DuctNetworkExportSnapshot,
    DuctNodeSnapshot,
    DuctSegmentSnapshot,
)


def _source_network(with_crossing=False):
    nodes = [
        DuctNodeSnapshot("SRC", "SOURCE"),
        DuctNodeSnapshot("TERM", "TERMINAL"),
    ]
    segments = [
        DuctSegmentSnapshot("S1", "SRC", "TERM", 10.0, 500.0, 12.0, 8.0),
    ]
    routes = [
        RoutedSegment("S1", ((0.0, 0.0), (4.0, 0.0)), 4.0, 0, 0.3048),
    ]
    if with_crossing:
        nodes.extend((
            DuctNodeSnapshot("O1", "JUNCTION"),
            DuctNodeSnapshot("O2", "JUNCTION"),
        ))
        segments.append(
            DuctSegmentSnapshot("S2", "O1", "O2", 2.0, 200.0, 12.0, 8.0)
        )
        routes.append(
            RoutedSegment("S2", ((1.0, 1.5), (3.0, 1.5)), 2.0, 0, 0.3048)
        )
    network = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="SRC",
        nodes=tuple(nodes),
        segments=tuple(segments),
        dependency_status="CURRENT",
    )
    routed = RoutedNetwork("SUP-1", "SUPPLY", tuple(routes), ())
    return network, ProjectRoutingResult((routed,))


def test_manual_edit_preserves_anchors_and_recomputes_length_and_bends():
    network, result = _source_network()
    updated = apply_manual_route_edit(
        result=result,
        networks=(network,),
        obstacles=(),
        options=RoutingOptions(clearance_m=0.05),
        network_id="SUP-1",
        segment_id="S1",
        points_m=((0.0, 0.0), (0.0, 2.0), (4.0, 2.0), (4.0, 0.0)),
    )
    route = updated.networks[0].routes[0]
    assert route.points_m[0] == (0.0, 0.0)
    assert route.points_m[-1] == (4.0, 0.0)
    assert route.centerline_length_m == 8.0
    assert route.bend_count == 2


def test_manual_edit_rejects_diagonal_or_moved_verified_anchors():
    network, result = _source_network()
    with pytest.raises(ValueError, match="orthogonal"):
        apply_manual_route_edit(
            result=result, networks=(network,), obstacles=(),
            options=RoutingOptions(), network_id="SUP-1", segment_id="S1",
            points_m=((0.0, 0.0), (2.0, 1.0), (4.0, 0.0)),
        )
    with pytest.raises(ValueError, match="preserve the verified"):
        apply_manual_route_edit(
            result=result, networks=(network,), obstacles=(),
            options=RoutingOptions(), network_id="SUP-1", segment_id="S1",
            points_m=((0.1, 0.0), (4.0, 0.0)),
        )


def test_manual_edit_rejects_inflated_obstacle_intersection():
    network, result = _source_network()
    obstacle = RouteObstacle(
        "WALL-1",
        ((1.5, 1.4), (2.0, 1.4), (2.0, 1.6), (1.5, 1.6), (1.5, 1.4)),
    )
    with pytest.raises(ValueError, match="obstacle"):
        apply_manual_route_edit(
            result=result, networks=(network,), obstacles=(obstacle,),
            options=RoutingOptions(clearance_m=0.05),
            network_id="SUP-1", segment_id="S1",
            points_m=((0.0, 0.0), (0.0, 1.5), (4.0, 1.5), (4.0, 0.0)),
        )


def test_manual_edit_rejects_collision_with_other_duct_width_envelope():
    network, result = _source_network(with_crossing=True)
    with pytest.raises(ValueError, match="width envelope"):
        apply_manual_route_edit(
            result=result, networks=(network,), obstacles=(),
            options=RoutingOptions(clearance_m=0.0),
            network_id="SUP-1", segment_id="S1",
            points_m=((0.0, 0.0), (0.0, 1.5), (4.0, 1.5), (4.0, 0.0)),
        )
