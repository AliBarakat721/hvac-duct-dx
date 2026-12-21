from dataclasses import replace

from integration.project_cad_export import (
    DataAvailability,
    DuctNetworkExportSnapshot,
    DuctNodeSnapshot,
    DuctSegmentSnapshot,
    SpatialPlacement,
)
from duct_design.routing import route_export_networks
from duct_design.routing.clearance import find_inter_network_collisions
from duct_design.routing.project_adapter import RoutedNetwork
from duct_design.routing.spatial_router import RoutedSegment


def _node(node_id, x=None, y=None):
    placement = (
        SpatialPlacement(DataAvailability.AVAILABLE, x_m=x, y_m=y)
        if x is not None and y is not None
        else SpatialPlacement.unavailable(DataAvailability.COORDINATE_UNAVAILABLE)
    )
    return DuctNodeSnapshot(node_id=node_id, node_type="JUNCTION", placement=placement)


def _network(*, dependency="CURRENT", width_in=12.0, second_placement=True):
    return DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="n1",
        system_id="SYS-1",
        dependency_status=dependency,
        nodes=(
            _node("n1", 0.0, 0.0),
            _node("n2", 5.0, 0.0) if second_placement else _node("n2"),
        ),
        segments=(
            DuctSegmentSnapshot(
                segment_id="seg-1",
                start_node_id="n1",
                end_node_id="n2",
                length_ft=16.4,
                airflow_cfm=500.0,
                width_in=width_in,
                height_in=8.0,
            ),
        ),
    )


def test_routes_current_p4_network_using_explicit_node_placements():
    result = route_export_networks(networks=(_network(),))
    assert result.is_complete
    route = result.networks[0].routes[0]
    assert route.segment_id == "seg-1"
    assert route.points_m == ((0.0, 0.0), (5.0, 0.0))
    assert route.required_width_m == 12.0 * 0.0254


def test_missing_node_placement_is_reported_without_guessing():
    result = route_export_networks(networks=(_network(second_placement=False),))
    assert not result.is_complete
    assert result.networks[0].routes == ()
    assert result.networks[0].diagnostics[0].code == "NODE_PLACEMENT_UNAVAILABLE"


def test_stale_p4_network_is_never_routed():
    result = route_export_networks(networks=(_network(dependency="STALE"),))
    assert not result.is_complete
    assert result.networks[0].routes == ()
    assert result.networks[0].diagnostics[0].code == "NETWORK_NOT_CURRENT"


def test_missing_duct_width_is_reported_without_assuming_a_size():
    result = route_export_networks(networks=(_network(width_in=None),))
    assert not result.is_complete
    assert result.networks[0].routes == ()
    assert result.networks[0].diagnostics[0].code == "DUCT_WIDTH_UNAVAILABLE"



def test_overlapping_supply_and_return_networks_are_both_blocked():
    supply = _network()
    return_network = replace(
        _network(),
        network_id="RET-1",
        network_type="RETURN",
    )
    result = route_export_networks(networks=(supply, return_network))
    assert not result.is_complete
    assert len(result.networks) == 2
    for network in result.networks:
        assert any(
            item.code == "INTER_NETWORK_DUCT_ENVELOPE_COLLISION"
            for item in network.diagnostics
        )



def test_shared_equipment_anchor_allows_only_local_supply_return_overlap():
    supply = RoutedNetwork(
        "SUP-1", "SUPPLY",
        (RoutedSegment("S1", ((0.0, 0.0), (5.0, 0.0)), 5.0, 0, 0.4),),
        (),
    )
    return_network = RoutedNetwork(
        "RET-1", "RETURN",
        (RoutedSegment("R1", ((0.0, 0.0), (0.0, 5.0)), 5.0, 0, 0.4),),
        (),
    )
    zone = (("SUP-1", "RET-1", 0.0, 0.0, 0.5),)
    assert not find_inter_network_collisions(
        (supply, return_network), clearance_m=0.05,
        shared_anchor_zones=zone,
    )
    overlapping_return = RoutedNetwork(
        "RET-1", "RETURN",
        (RoutedSegment("R1", ((0.0, 0.0), (5.0, 0.0)), 5.0, 0, 0.4),),
        (),
    )
    assert find_inter_network_collisions(
        (supply, overlapping_return), clearance_m=0.05,
        shared_anchor_zones=zone,
    )



def test_duplicate_p4_node_and_segment_identities_fail_closed():
    network = _network()
    duplicate_node = replace(network, nodes=(*network.nodes, network.nodes[0]))
    node_result = route_export_networks(networks=(duplicate_node,))
    assert not node_result.is_complete
    assert any(item.code == "DUPLICATE_NODE_ID" for item in node_result.networks[0].diagnostics)

    duplicate_segment = replace(network, segments=(*network.segments, network.segments[0]))
    segment_result = route_export_networks(networks=(duplicate_segment,))
    assert not segment_result.is_complete
    assert any(
        item.code == "DUPLICATE_SEGMENT_ID"
        for item in segment_result.networks[0].diagnostics
    )
