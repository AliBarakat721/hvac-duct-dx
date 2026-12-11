"""Regression tests for trunk-first, shared-junction-aware network routing."""
from duct_design.routing.network_coordinator import (
    NetworkCoordinatorOptions,
    _validate_accepted_routes,
    coordinate_duct_network,
)
from duct_design.routing.spatial_router import (
    RouteNode,
    RouteObstacle,
    RouteSegment,
    RoutedSegment,
    RoutingOptions,
)


def _nodes(*items):
    return tuple(RouteNode(node_id, x, y) for node_id, x, y in items)


def _route(segment_id, *points, width=0.2):
    from math import hypot

    length = sum(
        hypot(b[0] - a[0], b[1] - a[1])
        for a, b in zip(points, points[1:])
    )
    return RoutedSegment(
        segment_id,
        tuple(points),
        length,
        max(0, len(points) - 2),
        width,
    )


def test_secondary_crossing_after_valid_shared_junction_is_rejected():
    nodes = _nodes(
        ("source", 0.0, 0.0),
        ("junction", 5.0, 0.0),
        ("branch-end", 2.0, -2.0),
    )
    segments = {
        "trunk": RouteSegment("trunk", "source", "junction", 0.2),
        "branch": RouteSegment("branch", "junction", "branch-end", 0.2),
    }
    routes = (
        _route("trunk", (0.0, 0.0), (5.0, 0.0)),
        # The first contact is the legitimate junction. The later vertical
        # leg crosses the trunk again at x=2, well outside the fitting region.
        _route(
            "branch",
            (5.0, 0.0),
            (5.0, 2.0),
            (2.0, 2.0),
            (2.0, -2.0),
        ),
    )

    diagnostics = _validate_accepted_routes(
        routes,
        segments,
        {node.node_id: node for node in nodes},
        options=NetworkCoordinatorOptions(routing=RoutingOptions(clearance_m=0.05)),
    )

    assert any(item.code == "NETWORK_ENVELOPE_CONFLICT" for item in diagnostics)
    assert any(item.element_id == "branch" for item in diagnostics)


def test_parallel_connected_ducts_must_keep_clearance_outside_junction():
    nodes = _nodes(
        ("source", 0.0, 0.0),
        ("junction", 5.0, 0.0),
        ("branch-end", 4.0, 0.1),
    )
    segments = {
        "trunk": RouteSegment("trunk", "source", "junction", 0.3),
        "branch": RouteSegment("branch", "junction", "branch-end", 0.2),
    }
    routes = (
        _route("trunk", (0.0, 0.0), (5.0, 0.0), width=0.3),
        _route(
            "branch",
            (5.0, 0.0),
            (5.0, 2.0),
            (4.0, 2.0),
            (4.0, 0.1),
            width=0.2,
        ),
    )

    diagnostics = _validate_accepted_routes(
        routes,
        segments,
        {node.node_id: node for node in nodes},
        options=NetworkCoordinatorOptions(routing=RoutingOptions(clearance_m=0.1)),
    )

    assert any(item.code == "NETWORK_ENVELOPE_CONFLICT" for item in diagnostics)


def test_valid_shared_endpoint_connection_is_allowed():
    nodes = _nodes(
        ("a", 0.0, 0.0),
        ("junction", 5.0, 0.0),
        ("b", 5.0, 5.0),
    )
    segments = (
        RouteSegment("trunk", "a", "junction", 0.2),
        RouteSegment("branch", "junction", "b", 0.2),
    )

    result = coordinate_duct_network(
        nodes=nodes,
        segments=segments,
        main_trunk_segment_ids=("trunk",),
    )

    assert len(result.routes) == 2
    assert not result.diagnostics
    assert result.routes[0].points_m[-1] == (5.0, 0.0)
    assert result.routes[1].points_m[0] == (5.0, 0.0)


def test_connected_branch_is_rerouted_deterministically_around_obstacle():
    nodes = _nodes(
        ("trunk-start", 0.0, 0.0),
        ("junction", 5.0, 0.0),
        ("branch-end", 5.0, 5.0),
    )
    segments = (
        RouteSegment("trunk", "trunk-start", "junction", 0.25),
        RouteSegment("branch", "junction", "branch-end", 0.2),
    )
    wall = RouteObstacle(
        "branch-wall",
        (
            (4.5, 1.0),
            (5.5, 1.0),
            (5.5, 3.0),
            (4.5, 3.0),
            (4.5, 1.0),
        ),
    )
    kwargs = {
        "nodes": nodes,
        "main_trunk_segment_ids": ("trunk",),
        "obstacles": (wall,),
        "options": NetworkCoordinatorOptions(
            routing=RoutingOptions(clearance_m=0.05)
        ),
    }

    first = coordinate_duct_network(segments=segments, **kwargs)
    second = coordinate_duct_network(segments=tuple(reversed(segments)), **kwargs)

    assert first == second
    assert not first.diagnostics
    branch = next(route for route in first.routes if route.segment_id == "branch")
    assert branch.points_m[0] == (5.0, 0.0)
    assert branch.points_m[-1] == (5.0, 5.0)
    assert len(branch.points_m) > 2


def test_unroutable_segment_has_explicit_diagnostic():
    nodes = _nodes(("a", 0.0, 0.0), ("b", 4.0, 0.0))
    enclosing = RouteObstacle(
        "closed-zone",
        (
            (-1.0, -1.0),
            (5.0, -1.0),
            (5.0, 1.0),
            (-1.0, 1.0),
            (-1.0, -1.0),
        ),
    )

    result = coordinate_duct_network(
        nodes=nodes,
        segments=(RouteSegment("main", "a", "b", 0.2),),
        main_trunk_segment_ids=("main",),
        obstacles=(enclosing,),
    )

    assert not result.routes
    assert len(result.diagnostics) == 1
    assert result.diagnostics[0].code == "ROUTE_NOT_FOUND"
    assert result.diagnostics[0].element_id == "main"


def test_unknown_trunk_id_is_rejected_before_routing():
    nodes = _nodes(("a", 0.0, 0.0), ("b", 1.0, 0.0))
    segment = RouteSegment("s1", "a", "b", 0.1)

    try:
        coordinate_duct_network(
            nodes=nodes,
            segments=(segment,),
            main_trunk_segment_ids=("missing",),
        )
    except ValueError as exc:
        assert "Unknown main-trunk" in str(exc)
    else:
        raise AssertionError("Unknown trunk IDs must be rejected.")


def test_connected_branch_is_rerouted_after_a_secondary_trunk_crossing():
    """A valid junction must not permit a later crossing of the same trunk."""
    nodes = _nodes(
        ("trunk-start", 0.0, 0.0),
        ("junction", 5.0, 0.0),
        ("branch-end", 2.0, -2.0),
    )
    segments = (
        RouteSegment("trunk", "trunk-start", "junction", 0.2),
        RouteSegment("branch", "junction", "branch-end", 0.2),
    )

    result = coordinate_duct_network(
        nodes=nodes,
        segments=segments,
        main_trunk_segment_ids=("trunk",),
        options=NetworkCoordinatorOptions(
            routing=RoutingOptions(clearance_m=0.05)
        ),
    )

    assert not result.diagnostics
    branch = next(route for route in result.routes if route.segment_id == "branch")
    assert branch.points_m[0] == (5.0, 0.0)
    assert branch.points_m[-1] == (2.0, -2.0)
    assert len(branch.points_m) > 2


def test_connected_parallel_branch_is_rerouted_to_preserve_clearance():
    """A branch endpoint parallel to the trunk is reached without a close run."""
    nodes = _nodes(
        ("trunk-start", 0.0, 0.0),
        ("junction", 5.0, 0.0),
        ("branch-end", 2.0, -0.4),
    )
    segments = (
        RouteSegment("trunk", "trunk-start", "junction", 0.3),
        RouteSegment("branch", "junction", "branch-end", 0.2),
    )

    result = coordinate_duct_network(
        nodes=nodes,
        segments=segments,
        main_trunk_segment_ids=("trunk",),
        options=NetworkCoordinatorOptions(
            routing=RoutingOptions(clearance_m=0.05)
        ),
    )

    assert not result.diagnostics
    branch = next(route for route in result.routes if route.segment_id == "branch")
    assert branch.points_m[0] == (5.0, 0.0)
    assert branch.points_m[-1] == (2.0, -0.4)
    assert len(branch.points_m) > 2


def test_crossing_nonconnected_branch_is_rerouted_around_trunk_reservation():
    """Regression for the original CI failure: trunk priority must cause a detour."""
    nodes = _nodes(
        ("a", 0.0, 0.0),
        ("b", 10.0, 0.0),
        ("c", 5.0, -5.0),
        ("d", 5.0, 5.0),
    )
    segments = (
        RouteSegment("branch", "c", "d", 0.2),
        RouteSegment("trunk", "a", "b", 0.3),
    )
    result = coordinate_duct_network(
        nodes=nodes,
        segments=segments,
        main_trunk_segment_ids=("trunk",),
        options=NetworkCoordinatorOptions(
            routing=RoutingOptions(clearance_m=0.1)
        ),
    )

    assert not result.diagnostics
    branch = next(route for route in result.routes if route.segment_id == "branch")
    assert branch.points_m[0] == (5.0, -5.0)
    assert branch.points_m[-1] == (5.0, 5.0)
    assert len(branch.points_m) > 2


def test_trunk_reservation_rerouting_is_deterministic():
    nodes = _nodes(
        ("a", 0.0, 0.0),
        ("b", 10.0, 0.0),
        ("c", 5.0, -5.0),
        ("d", 5.0, 5.0),
    )
    segments = (
        RouteSegment("branch", "c", "d", 0.2),
        RouteSegment("trunk", "a", "b", 0.3),
    )
    kwargs = {
        "nodes": nodes,
        "main_trunk_segment_ids": ("trunk",),
        "options": NetworkCoordinatorOptions(
            routing=RoutingOptions(clearance_m=0.1)
        ),
    }

    first = coordinate_duct_network(segments=segments, **kwargs)
    second = coordinate_duct_network(segments=tuple(reversed(segments)), **kwargs)

    assert first == second
    assert not first.diagnostics
    branch = next(route for route in first.routes if route.segment_id == "branch")
    assert len(branch.points_m) > 2


def test_global_backtracking_reorders_branches_after_later_branch_failure(monkeypatch):
    """A failed later branch releases prior reservations and retries another order."""
    import duct_design.routing.network_coordinator as coordinator_module
    from duct_design.routing.spatial_router import (
        RoutingDiagnostic,
        SpatialRoutingResult,
    )

    nodes = _nodes(
        ("a0", 0.0, 0.0), ("a1", 2.0, 0.0),
        ("b0", 0.0, 3.0), ("b1", 2.0, 3.0),
    )
    segments = (
        RouteSegment("branch-a", "a0", "a1", 0.1),
        RouteSegment("branch-b", "b0", "b1", 0.1),
    )
    calls = []

    def controlled_router(*, nodes, segments, obstacles=(), options):
        segment = segments[0]
        obstacle_ids = {item.obstacle_id for item in obstacles}
        calls.append((segment.segment_id, obstacle_ids))
        # Simulate a routing constraint where A's selected route blocks B,
        # while B-first leaves a valid alternative for A.
        if segment.segment_id == "branch-b" and any(
            item.startswith("reserved:branch-a") for item in obstacle_ids
        ):
            return SpatialRoutingResult((), (
                RoutingDiagnostic("ROUTE_NOT_FOUND", "Blocked by branch-a.", "branch-b"),
            ))
        node_map = {item.node_id: item for item in nodes}
        start = node_map[segment.start_node_id]
        end = node_map[segment.end_node_id]
        route = RoutedSegment(
            segment.segment_id,
            ((start.x_m, start.y_m), (end.x_m, end.y_m)),
            2.0,
            0,
            segment.width_m,
        )
        return SpatialRoutingResult((route,), ())

    monkeypatch.setattr(coordinator_module, "route_duct_network", controlled_router)
    result = coordinate_duct_network(
        nodes=nodes,
        segments=segments,
        main_trunk_segment_ids=(),
        options=NetworkCoordinatorOptions(max_backtracking_states=10),
    )

    assert result.is_complete
    assert {route.segment_id for route in result.routes} == {"branch-a", "branch-b"}
    assert result.routes[0].segment_id == "branch-b"
    assert result.explored_states >= 3
    assert any(
        segment_id == "branch-a"
        and any(item.startswith("reserved:branch-b") for item in obstacle_ids)
        for segment_id, obstacle_ids in calls
    )
    reordered = coordinate_duct_network(
        nodes=nodes,
        segments=tuple(reversed(segments)),
        main_trunk_segment_ids=(),
        options=NetworkCoordinatorOptions(max_backtracking_states=10),
    )
    assert reordered == result


def test_global_backtracking_limit_returns_no_partial_routes(monkeypatch):
    import duct_design.routing.network_coordinator as coordinator_module
    from duct_design.routing.spatial_router import (
        RoutingDiagnostic,
        SpatialRoutingResult,
    )

    nodes = _nodes(
        ("a0", 0.0, 0.0), ("a1", 2.0, 0.0),
        ("b0", 0.0, 3.0), ("b1", 2.0, 3.0),
    )
    segments = (
        RouteSegment("branch-a", "a0", "a1", 0.1),
        RouteSegment("branch-b", "b0", "b1", 0.1),
    )

    def no_route(*, nodes, segments, obstacles=(), options):
        return SpatialRoutingResult((), (
            RoutingDiagnostic("ROUTE_NOT_FOUND", "No route.", segments[0].segment_id),
        ))

    monkeypatch.setattr(coordinator_module, "route_duct_network", no_route)
    result = coordinate_duct_network(
        nodes=nodes,
        segments=segments,
        main_trunk_segment_ids=(),
        options=NetworkCoordinatorOptions(max_backtracking_states=1),
    )

    assert not result.routes
    assert len(result.diagnostics) == 1
    assert result.diagnostics[0].code == "NETWORK_BACKTRACKING_LIMIT"
    assert result.explored_states == 1


def test_backtracking_limit_must_be_positive_integer():
    import pytest

    with pytest.raises(ValueError, match="max_backtracking_states"):
        NetworkCoordinatorOptions(max_backtracking_states=0)
    with pytest.raises(ValueError, match="max_backtracking_states"):
        NetworkCoordinatorOptions(max_backtracking_states=True)



def test_global_backtracking_reports_no_solution_without_partial_routes(monkeypatch):
    import duct_design.routing.network_coordinator as coordinator_module
    from duct_design.routing.spatial_router import (
        RoutingDiagnostic,
        SpatialRoutingResult,
    )

    nodes = _nodes(("a0", 0.0, 0.0), ("a1", 2.0, 0.0))
    segments = (RouteSegment("branch-a", "a0", "a1", 0.1),)

    def no_route(*, nodes, segments, obstacles=(), options):
        return SpatialRoutingResult((), (
            RoutingDiagnostic("ROUTE_NOT_FOUND", "No route.", segments[0].segment_id),
        ))

    monkeypatch.setattr(coordinator_module, "route_duct_network", no_route)
    result = coordinate_duct_network(
        nodes=nodes,
        segments=segments,
        main_trunk_segment_ids=(),
        options=NetworkCoordinatorOptions(max_backtracking_states=10),
    )

    assert result.routes == ()
    assert result.diagnostics[0].code == "NETWORK_NO_GLOBAL_SOLUTION"
    assert result.failed_segment_ids == ("branch-a",)
    assert result.explored_states == 1
