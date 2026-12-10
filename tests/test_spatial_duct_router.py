from duct_design.routing import (
    RouteNode, RouteObstacle, RouteSegment, RoutingOptions, route_duct_network,
)


def _wall():
    return RouteObstacle(
        "wall",
        ((4.0, -1.0), (6.0, -1.0), (6.0, 3.0), (4.0, 3.0), (4.0, -1.0)),
    )


def test_routes_orthogonally_around_obstacle_with_width_clearance():
    result = route_duct_network(
        nodes=(RouteNode("a", 0.0, 1.0), RouteNode("b", 10.0, 1.0)),
        segments=(RouteSegment("s1", "a", "b", 0.4),),
        obstacles=(_wall(),),
        options=RoutingOptions(clearance_m=0.1),
    )
    assert result.is_complete
    route = result.routes[0]
    assert route.points_m[0] == (0.0, 1.0)
    assert route.points_m[-1] == (10.0, 1.0)
    assert route.bend_count >= 2
    assert route.centerline_length_m > 10.0


def test_reports_unroutable_endpoint_inside_obstacle_clearance():
    result = route_duct_network(
        nodes=(RouteNode("a", 4.5, 1.0), RouteNode("b", 10.0, 1.0)),
        segments=(RouteSegment("s1", "a", "b", 0.2),),
        obstacles=(_wall(),),
    )
    assert not result.is_complete
    assert result.routes == ()
    assert result.diagnostics[0].code == "ROUTE_NOT_FOUND"


def test_routes_without_obstacles_as_single_straight_segment():
    result = route_duct_network(
        nodes=(RouteNode("a", 0.0, 0.0), RouteNode("b", 3.0, 4.0)),
        segments=(RouteSegment("s1", "a", "b", 0.25),),
    )
    assert result.is_complete
    assert result.routes[0].points_m == ((0.0, 0.0), (3.0, 0.0), (3.0, 4.0))
    assert result.routes[0].centerline_length_m == 7.0


def test_preserves_successful_routes_and_reports_failed_segment_independently():
    result = route_duct_network(
        nodes=(
            RouteNode("a", 0.0, 0.0),
            RouteNode("b", 2.0, 0.0),
            RouteNode("c", 4.5, 1.0),
            RouteNode("d", 10.0, 1.0),
        ),
        segments=(
            RouteSegment("ok", "a", "b", 0.2),
            RouteSegment("blocked", "c", "d", 0.2),
        ),
        obstacles=(_wall(),),
    )
    assert [route.segment_id for route in result.routes] == ["ok"]
    assert [item.element_id for item in result.diagnostics] == ["blocked"]


def test_rejects_intersection_of_independent_duct_width_envelopes():
    result = route_duct_network(
        nodes=(
            RouteNode("a", 0.0, 0.0),
            RouteNode("b", 4.0, 4.0),
            RouteNode("c", 0.0, 4.0),
            RouteNode("d", 4.0, 0.0),
        ),
        segments=(
            RouteSegment("east-north", "a", "b", 0.4),
            RouteSegment("west-south", "c", "d", 0.4),
        ),
    )
    assert len(result.routes) == 2
    assert any(item.code == "ROUTE_ENVELOPE_COLLISION" for item in result.diagnostics)


def test_shared_junction_clearance_is_not_reported_as_interduct_collision():
    result = route_duct_network(
        nodes=(
            RouteNode("source", 0.0, 0.0),
            RouteNode("junction", 4.0, 0.0),
            RouteNode("branch-a", 4.0, 4.0),
            RouteNode("branch-b", 4.0, -4.0),
        ),
        segments=(
            RouteSegment("main", "source", "junction", 0.4),
            RouteSegment("branch-a", "junction", "branch-a", 0.2),
            RouteSegment("branch-b", "junction", "branch-b", 0.2),
        ),
    )
    assert len(result.routes) == 3
    assert not any(item.code == "ROUTE_ENVELOPE_COLLISION" for item in result.diagnostics)



def test_coordinated_routing_reserves_previously_routed_duct_envelopes():
    result = route_duct_network(
        nodes=(
            RouteNode("a", 0.0, 0.0),
            RouteNode("b", 4.0, 4.0),
            RouteNode("c", 0.0, 4.0),
            RouteNode("d", 4.0, 0.0),
        ),
        segments=(
            RouteSegment("east-north", "a", "b", 0.4),
            RouteSegment("west-south", "c", "d", 0.2),
        ),
        options=RoutingOptions(clearance_m=0.05),
        coordinate_routes=True,
    )
    assert len(result.routes) == 2
    assert result.is_complete
    routes = {item.segment_id: item for item in result.routes}
    assert routes["west-south"].centerline_length_m > 4.0
    assert routes["east-north"].points_m == ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0)) or (
        routes["east-north"].points_m == ((0.0, 0.0), (0.0, 4.0), (4.0, 4.0))
    )
