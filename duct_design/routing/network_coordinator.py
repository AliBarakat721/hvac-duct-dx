"""Coordinate deterministic, bounded global backtracking for duct networks.

All geometry is two-dimensional and expressed in metres. Main-trunk segments
retain supplied priority; branch order is searched globally within a bounded
state budget. Accepted ducts remain reservations, with only a local,
width-aware opening around an explicitly shared junction endpoint.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Mapping, Sequence

from shapely.geometry import LineString, Point
from shapely.geometry.base import BaseGeometry

from .spatial_router import (
    RouteNode,
    RouteObstacle,
    RouteSegment,
    RoutedSegment,
    RoutingDiagnostic,
    RoutingOptions,
    route_duct_network,
)


@dataclass(frozen=True)
class NetworkCoordinatorOptions:
    """Network coordination settings; all dimensions are metres."""

    routing: RoutingOptions = RoutingOptions()
    reservation_epsilon_m: float = 1e-6
    max_backtracking_states: int = 1000

    def __post_init__(self) -> None:
        if not isinstance(self.routing, RoutingOptions):
            raise TypeError("routing must be a RoutingOptions instance.")
        if not isfinite(self.reservation_epsilon_m) or self.reservation_epsilon_m <= 0:
            raise ValueError("reservation_epsilon_m must be positive and finite.")
        if (
            isinstance(self.max_backtracking_states, bool)
            or not isinstance(self.max_backtracking_states, int)
            or self.max_backtracking_states <= 0
        ):
            raise ValueError("max_backtracking_states must be a positive integer.")


@dataclass(frozen=True)
class NetworkRoutingResult:
    """Routes in deterministic trunk-first order and unresolved diagnostics."""

    routes: tuple[RoutedSegment, ...]
    diagnostics: tuple[RoutingDiagnostic, ...]
    explored_states: int = 0

    @property
    def is_complete(self) -> bool:
        return not self.diagnostics and bool(self.routes)

    @property
    def failed_segment_ids(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(
            item.element_id for item in self.diagnostics
            if item.element_id is not None
        ))


def _shared_endpoint(first: RouteSegment, second: RouteSegment) -> str | None:
    shared = {first.start_node_id, first.end_node_id}.intersection(
        {second.start_node_id, second.end_node_id}
    )
    return next(iter(shared)) if len(shared) == 1 else None


def _junction_allowance_radius(
    first_width_m: float,
    second_width_m: float,
    options: NetworkCoordinatorOptions,
) -> float:
    """Return the local fitting-zone radius for the two occupied envelopes."""
    return (
        first_width_m / 2.0
        + second_width_m / 2.0
        + 2.0 * options.routing.clearance_m
        + options.reservation_epsilon_m
    )


def _polygon_obstacles(
    geometry: BaseGeometry,
    *,
    obstacle_prefix: str,
) -> tuple[RouteObstacle, ...]:
    """Serialize Polygon/MultiPolygon reservations without losing interior rings."""
    if geometry.is_empty:
        return ()
    polygons = (
        (geometry,) if geometry.geom_type == "Polygon"
        else tuple(part for part in getattr(geometry, "geoms", ())
                   if part.geom_type == "Polygon")
    )
    result: list[RouteObstacle] = []
    for index, polygon in enumerate(polygons):
        if polygon.is_empty or polygon.area <= 1e-12:
            continue
        result.append(RouteObstacle(
            obstacle_id=f"{obstacle_prefix}:{index}",
            exterior=tuple((float(x), float(y)) for x, y in polygon.exterior.coords),
            holes=tuple(
                tuple((float(x), float(y)) for x, y in ring.coords)
                for ring in polygon.interiors
            ),
        ))
    return tuple(result)


def _reservation_obstacles(
    routes: Sequence[RoutedSegment],
    *,
    candidate: RouteSegment,
    segment_by_id: dict[str, RouteSegment],
    node_by_id: dict[str, RouteNode],
    options: NetworkCoordinatorOptions,
) -> tuple[RouteObstacle, ...]:
    """Build obstacles from every accepted duct, not excluding connected routes.

    A shared endpoint cuts a disk-shaped opening from that route's reservation.
    The cut radius compensates for the candidate router's subsequent obstacle
    inflation, leaving only the explicit local junction allowance unreserved.
    Outside that disk the accepted duct envelope remains a hard obstacle.
    """
    reservations: list[RouteObstacle] = []
    for route in routes:
        line = LineString(route.points_m)
        reserved_envelope = line.buffer(
            route.required_width_m / 2.0
            + options.routing.clearance_m
            + options.reservation_epsilon_m,
            cap_style="flat",
            join_style="mitre",
        )
        accepted_segment = segment_by_id[route.segment_id]
        shared_node_id = _shared_endpoint(candidate, accepted_segment)
        if shared_node_id is not None:
            node = node_by_id[shared_node_id]
            allowed_radius = _junction_allowance_radius(
                route.required_width_m,
                candidate.width_m,
                options,
            )
            # route_duct_network expands this obstacle by candidate half-width
            # plus clearance. Compensate so the remaining opening is exactly
            # the allowed local fitting region (plus grid boundary tolerance).
            cut_radius = (
                allowed_radius
                + candidate.width_m / 2.0
                + options.routing.clearance_m
                + options.routing.boundary_offset_m
                + options.reservation_epsilon_m
            )
            reserved_envelope = reserved_envelope.difference(
                Point(node.x_m, node.y_m).buffer(cut_radius)
            )
        reservations.extend(_polygon_obstacles(
            reserved_envelope,
            obstacle_prefix=f"reserved:{route.segment_id}",
        ))
    return tuple(reservations)


def _validate_accepted_routes(
    routes: Sequence[RoutedSegment],
    segment_by_id: dict[str, RouteSegment],
    node_by_id: dict[str, RouteNode],
    *,
    options: NetworkCoordinatorOptions,
) -> tuple[RoutingDiagnostic, ...]:
    """Validate duct-envelope separation, allowing overlap only at a junction."""
    diagnostics: list[RoutingDiagnostic] = []
    for index, first_route in enumerate(routes):
        first_segment = segment_by_id[first_route.segment_id]
        first_envelope = LineString(first_route.points_m).buffer(
            first_route.required_width_m / 2.0 + options.routing.clearance_m,
            cap_style="flat",
            join_style="mitre",
        )
        for second_route in routes[index + 1:]:
            second_segment = segment_by_id[second_route.segment_id]
            second_envelope = LineString(second_route.points_m).buffer(
                second_route.required_width_m / 2.0 + options.routing.clearance_m,
                cap_style="flat",
                join_style="mitre",
            )
            overlap = first_envelope.intersection(second_envelope)
            if overlap.is_empty or overlap.area <= 1e-10:
                continue

            shared_node_id = _shared_endpoint(first_segment, second_segment)
            if shared_node_id is None:
                excess = overlap
            else:
                node = node_by_id[shared_node_id]
                allowance = Point(node.x_m, node.y_m).buffer(
                    _junction_allowance_radius(
                        first_route.required_width_m,
                        second_route.required_width_m,
                        options,
                    )
                )
                excess = overlap.difference(allowance)

            if not excess.is_empty and excess.area > 1e-8:
                diagnostics.append(RoutingDiagnostic(
                    "NETWORK_ENVELOPE_CONFLICT",
                    f"Duct envelopes for {first_route.segment_id!r} and "
                    f"{second_route.segment_id!r} violate clearance outside "
                    "their local shared-junction region.",
                    second_route.segment_id,
                ))
    return tuple(diagnostics)


def coordinate_duct_network(
    *,
    nodes: Sequence[RouteNode],
    segments: Sequence[RouteSegment],
    main_trunk_segment_ids: Sequence[str],
    obstacles: Sequence[RouteObstacle] = (),
    additional_obstacles_by_segment: Mapping[str, Sequence[RouteObstacle]] | None = None,
    options: NetworkCoordinatorOptions = NetworkCoordinatorOptions(),
) -> NetworkRoutingResult:
    """Find a complete deterministic route using bounded global branch backtracking.

    Trunk IDs retain their supplied order and are routed first. Remaining
    branches are explored with depth-first search. If a later branch cannot
    be routed, earlier branch choices are released and alternative branch
    orders are explored. The search is bounded; partial networks are never
    returned as successful results.
    """
    if not isinstance(options, NetworkCoordinatorOptions):
        raise TypeError("options must be a NetworkCoordinatorOptions instance.")

    node_by_id = {node.node_id: node for node in nodes}
    if len(node_by_id) != len(nodes) or any(not key for key in node_by_id):
        raise ValueError("Node IDs must be non-empty and unique.")
    segment_by_id = {segment.segment_id: segment for segment in segments}
    if len(segment_by_id) != len(segments) or any(not key for key in segment_by_id):
        raise ValueError("Segment IDs must be non-empty and unique.")
    trunk_ids = tuple(main_trunk_segment_ids)
    if len(set(trunk_ids)) != len(trunk_ids):
        raise ValueError("main_trunk_segment_ids must not contain duplicates.")
    unknown_trunks = set(trunk_ids).difference(segment_by_id)
    if unknown_trunks:
        raise ValueError(f"Unknown main-trunk segment IDs: {sorted(unknown_trunks)!r}")
    missing_node_diagnostics = tuple(
        RoutingDiagnostic(
            "NETWORK_NODE_MISSING",
            "Segment references a node absent from the supplied network.",
            segment.segment_id,
        )
        for segment in segments
        if segment.start_node_id not in node_by_id or segment.end_node_id not in node_by_id
    )
    if missing_node_diagnostics:
        return NetworkRoutingResult((), missing_node_diagnostics)

    branch_ids = tuple(sorted(set(segment_by_id).difference(trunk_ids)))
    accepted_trunk: list[RoutedSegment] = []
    for segment_id in trunk_ids:
        segment = segment_by_id[segment_id]
        reservations = _reservation_obstacles(
            accepted_trunk, candidate=segment, segment_by_id=segment_by_id,
            node_by_id=node_by_id, options=options,
        )
        try:
            routed = route_duct_network(
                nodes=nodes, segments=(segment,),
                obstacles=(
                    tuple(obstacles)
                    + tuple((additional_obstacles_by_segment or {}).get(segment_id, ()))
                    + reservations
                ),
                options=options.routing,
            )
        except (TypeError, ValueError) as exc:
            return NetworkRoutingResult((), (
                RoutingDiagnostic("NETWORK_SEGMENT_INVALID", str(exc), segment_id),
            ))
        if routed.diagnostics or len(routed.routes) != 1:
            return NetworkRoutingResult(
                (), routed.diagnostics or (RoutingDiagnostic(
                    "NETWORK_ROUTE_FAILED",
                    "The trunk router returned no route and no diagnostic.",
                    segment_id,
                ),),
            )
        accepted_trunk.extend(routed.routes)

    explored_states = 0
    limit_reached = False
    last_failed_id: str | None = None
    solution: tuple[RoutedSegment, ...] | None = None

    def search(remaining: tuple[str, ...], accepted: tuple[RoutedSegment, ...]) -> bool:
        nonlocal explored_states, limit_reached, last_failed_id, solution
        if not remaining:
            conflicts = _validate_accepted_routes(
                accepted, segment_by_id, node_by_id, options=options,
            )
            if not conflicts:
                solution = accepted
                return True
            last_failed_id = conflicts[-1].element_id
            return False

        for segment_id in remaining:
            if explored_states >= options.max_backtracking_states:
                limit_reached = True
                return False
            explored_states += 1
            segment = segment_by_id[segment_id]
            reservations = _reservation_obstacles(
                accepted, candidate=segment, segment_by_id=segment_by_id,
                node_by_id=node_by_id, options=options,
            )
            try:
                routed = route_duct_network(
                    nodes=nodes, segments=(segment,),
                    obstacles=(
                        tuple(obstacles)
                        + tuple((additional_obstacles_by_segment or {}).get(segment_id, ()))
                        + reservations
                    ),
                    options=options.routing,
                )
            except (TypeError, ValueError):
                last_failed_id = segment_id
                continue
            if routed.diagnostics or len(routed.routes) != 1:
                last_failed_id = segment_id
                continue
            next_remaining = tuple(item for item in remaining if item != segment_id)
            if search(next_remaining, accepted + routed.routes):
                return True
            if limit_reached:
                return False
        return False

    if search(branch_ids, tuple(accepted_trunk)):
        return NetworkRoutingResult(solution or (), (), explored_states)
    if limit_reached:
        diagnostic = RoutingDiagnostic(
            "NETWORK_BACKTRACKING_LIMIT",
            "Global backtracking reached max_backtracking_states "
            f"({options.max_backtracking_states}) before finding a complete "
            "collision-free network. No partial routes were accepted.",
            last_failed_id,
        )
    else:
        diagnostic = RoutingDiagnostic(
            "NETWORK_NO_GLOBAL_SOLUTION",
            "No complete collision-free branch ordering was found after "
            f"exploring {explored_states} routing states. No partial routes "
            "were accepted.",
            last_failed_id,
        )
    return NetworkRoutingResult((), (diagnostic,), explored_states)

__all__ = [
    "NetworkCoordinatorOptions",
    "NetworkRoutingResult",
    "coordinate_duct_network",
]
