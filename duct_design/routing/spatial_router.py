"""Deterministic orthogonal spatial routing for preliminary HVAC duct networks.

All coordinates and widths are metres. This module creates 2D centerline
routes only; it does not size ducts, infer equipment locations, or certify
clearances against unmodelled services/structure.
"""
from __future__ import annotations

from dataclasses import dataclass
from heapq import heappop, heappush
from math import hypot, isfinite
from typing import Mapping, Sequence

from shapely.geometry import LineString, Point, Polygon
from shapely.validation import explain_validity


class RoutingError(ValueError):
    """Raised when a spatial route cannot be generated safely."""


@dataclass(frozen=True)
class RouteNode:
    node_id: str
    x_m: float
    y_m: float


@dataclass(frozen=True)
class RouteSegment:
    segment_id: str
    start_node_id: str
    end_node_id: str
    width_m: float


@dataclass(frozen=True)
class RouteObstacle:
    obstacle_id: str
    exterior: tuple[tuple[float, float], ...]
    holes: tuple[tuple[tuple[float, float], ...], ...] = ()


@dataclass(frozen=True)
class RoutingOptions:
    clearance_m: float = 0.05
    bend_penalty_m: float = 0.15
    boundary_offset_m: float = 0.01

    def __post_init__(self) -> None:
        for name in ("clearance_m", "bend_penalty_m", "boundary_offset_m"):
            value = getattr(self, name)
            if not isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative.")
        if self.boundary_offset_m <= 0:
            raise ValueError("boundary_offset_m must be greater than zero.")


@dataclass(frozen=True)
class RoutedSegment:
    segment_id: str
    points_m: tuple[tuple[float, float], ...]
    centerline_length_m: float
    bend_count: int
    required_width_m: float


@dataclass(frozen=True)
class RoutingDiagnostic:
    code: str
    message: str
    element_id: str | None = None


@dataclass(frozen=True)
class SpatialRoutingResult:
    routes: tuple[RoutedSegment, ...]
    diagnostics: tuple[RoutingDiagnostic, ...]

    @property
    def is_complete(self) -> bool:
        return not self.diagnostics and bool(self.routes)


def _finite_point(x: float, y: float, label: str) -> tuple[float, float]:
    if not isfinite(x) or not isfinite(y):
        raise RoutingError(f"{label} coordinates must be finite.")
    return (float(x), float(y))


def _make_obstacles(
    obstacles: Sequence[RouteObstacle], inflation_m: float
) -> tuple[Polygon, ...]:
    result: list[Polygon] = []
    seen: set[str] = set()
    for obstacle in obstacles:
        if not obstacle.obstacle_id or obstacle.obstacle_id in seen:
            raise RoutingError("Obstacle IDs must be non-empty and unique.")
        seen.add(obstacle.obstacle_id)
        if len(obstacle.exterior) < 4:
            raise RoutingError(f"Obstacle {obstacle.obstacle_id} needs a closed exterior ring.")
        polygon = Polygon(obstacle.exterior, holes=obstacle.holes or None)
        if not polygon.is_valid or polygon.is_empty or polygon.area <= 0:
            raise RoutingError(
                f"Obstacle {obstacle.obstacle_id} is invalid: {explain_validity(polygon)}"
            )
        result.append(polygon.buffer(inflation_m) if inflation_m else polygon)
    return tuple(result)


def _simplify(points: list[tuple[float, float]]) -> tuple[tuple[float, float], ...]:
    if len(points) < 3:
        return tuple(points)
    result = [points[0]]
    for index in range(1, len(points) - 1):
        a, b, c = result[-1], points[index], points[index + 1]
        if (a[0] == b[0] == c[0]) or (a[1] == b[1] == c[1]):
            continue
        result.append(b)
    result.append(points[-1])
    return tuple(result)


def _route_one(
    start: tuple[float, float],
    end: tuple[float, float],
    obstacles: tuple[Polygon, ...],
    options: RoutingOptions,
) -> tuple[tuple[tuple[float, float], ...], float, int]:
    start_point, end_point = Point(start), Point(end)
    if start == end:
        raise RoutingError("A duct segment cannot have identical start and end coordinates.")
    for index, obstacle in enumerate(obstacles):
        if obstacle.covers(start_point) or obstacle.covers(end_point):
            raise RoutingError(f"Route endpoint lies inside clearance envelope of obstacle {index + 1}.")

    xs = {start[0], end[0]}
    ys = {start[1], end[1]}
    offset = options.boundary_offset_m
    for obstacle in obstacles:
        min_x, min_y, max_x, max_y = obstacle.bounds
        xs.update((min_x - offset, max_x + offset))
        ys.update((min_y - offset, max_y + offset))

    points = sorted(
        (x, y)
        for x in xs
        for y in ys
        if not any(obstacle.covers(Point(x, y)) for obstacle in obstacles)
    )
    point_index = {point: index for index, point in enumerate(points)}
    start_index, end_index = point_index.get(start), point_index.get(end)
    if start_index is None or end_index is None:
        raise RoutingError("No collision-free routing nodes could be generated.")

    adjacency: list[list[tuple[int, int, float]]] = [[] for _ in points]
    by_x: dict[float, list[int]] = {}
    by_y: dict[float, list[int]] = {}
    for index, (x, y) in enumerate(points):
        by_x.setdefault(x, []).append(index)
        by_y.setdefault(y, []).append(index)

    def connect(groups: Mapping[float, list[int]], axis: int) -> None:
        for indices in groups.values():
            indices.sort(key=lambda i: points[i][1 - axis])
            for left, right in zip(indices, indices[1:]):
                a, b = points[left], points[right]
                line = LineString((a, b))
                if any(line.intersects(obstacle) for obstacle in obstacles):
                    continue
                distance = hypot(b[0] - a[0], b[1] - a[1])
                orientation = 0 if axis == 1 else 1
                adjacency[left].append((right, orientation, distance))
                adjacency[right].append((left, orientation, distance))

    connect(by_x, 1)
    connect(by_y, 0)

    # State includes the previous axis so bend penalties are deterministic.
    initial = (start_index, -1)
    distances = {initial: 0.0}
    previous: dict[tuple[int, int], tuple[int, int]] = {}
    queue: list[tuple[float, int, int]] = [(0.0, start_index, -1)]
    final_state: tuple[int, int] | None = None
    while queue:
        cost, current, previous_axis = heappop(queue)
        state = (current, previous_axis)
        if cost != distances.get(state):
            continue
        if current == end_index:
            final_state = state
            break
        for neighbor, axis, length in adjacency[current]:
            next_cost = cost + length
            if previous_axis != -1 and previous_axis != axis:
                next_cost += options.bend_penalty_m
            next_state = (neighbor, axis)
            if next_cost < distances.get(next_state, float("inf")):
                distances[next_state] = next_cost
                previous[next_state] = state
                heappush(queue, (next_cost, neighbor, axis))

    if final_state is None:
        raise RoutingError("No orthogonal route exists around the supplied obstacles.")

    chain = [final_state]
    while chain[-1] != initial:
        chain.append(previous[chain[-1]])
    chain.reverse()
    raw = [points[state[0]] for state in chain]
    route = _simplify(raw)
    line = LineString(route)
    if any(line.intersects(obstacle) for obstacle in obstacles):
        raise RoutingError("Generated route failed final obstacle-intersection validation.")
    length = sum(
        hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(route, route[1:])
    )
    return route, length, max(0, len(route) - 2)


def route_duct_network(
    *,
    nodes: Sequence[RouteNode],
    segments: Sequence[RouteSegment],
    obstacles: Sequence[RouteObstacle] = (),
    options: RoutingOptions = RoutingOptions(),
    coordinate_routes: bool = False,
) -> SpatialRoutingResult:
    """Route orthogonal edges, optionally reserving space for earlier ducts.

    With coordinate_routes enabled, wider sections are routed first (then
    segment ID for deterministic tie-breaking). Each later section treats
    previously routed duct envelopes as obstacles, except for a bounded local
    fitting zone at an explicitly shared P4 node. This is deterministic
    priority-based coordination, not a globally optimal Steiner-tree solver;
    failed later routes are reported rather than silently displacing approved
    earlier routes.
    """
    if not isinstance(options, RoutingOptions):
        raise TypeError("options must be a RoutingOptions instance.")
    if not isinstance(coordinate_routes, bool):
        raise TypeError("coordinate_routes must be a bool.")
    node_map: dict[str, RouteNode] = {}
    for node in nodes:
        if not node.node_id or node.node_id in node_map:
            raise RoutingError("Node IDs must be non-empty and unique.")
        _finite_point(node.x_m, node.y_m, f"Node {node.node_id}")
        node_map[node.node_id] = node
    segment_ids: set[str] = set()
    segment_map: dict[str, RouteSegment] = {}
    for segment in segments:
        if not segment.segment_id or segment.segment_id in segment_ids:
            raise RoutingError("Segment IDs must be non-empty and unique.")
        segment_ids.add(segment.segment_id)
        if not isfinite(segment.width_m) or segment.width_m <= 0:
            raise RoutingError(f"Segment {segment.segment_id} width_m must be positive and finite.")
        if segment.start_node_id not in node_map or segment.end_node_id not in node_map:
            raise RoutingError(f"Segment {segment.segment_id} references an unknown node.")
        segment_map[segment.segment_id] = segment

    input_order = {item.segment_id: index for index, item in enumerate(segments)}
    route_order = (
        sorted(segments, key=lambda item: (-item.width_m, item.segment_id))
        if coordinate_routes else list(segments)
    )
    routes: list[RoutedSegment] = []
    diagnostics: list[RoutingDiagnostic] = []
    for segment in route_order:
        start_node, end_node = node_map[segment.start_node_id], node_map[segment.end_node_id]
        inflation = segment.width_m / 2.0 + options.clearance_m
        inflated = list(_make_obstacles(obstacles, inflation))
        if coordinate_routes:
            for prior in routes:
                prior_segment = segment_map[prior.segment_id]
                shared_node_ids = {
                    segment.start_node_id, segment.end_node_id,
                }.intersection({
                    prior_segment.start_node_id, prior_segment.end_node_id,
                })
                reserved = LineString(prior.points_m).buffer(
                    prior.required_width_m / 2.0 + segment.width_m / 2.0
                    + 2.0 * options.clearance_m,
                    cap_style="flat", join_style="mitre",
                )
                for node_id in sorted(shared_node_ids):
                    shared_node = node_map[node_id]
                    fitting_radius = (
                        prior.required_width_m / 2.0 + segment.width_m / 2.0
                        + 2.0 * options.clearance_m + 1e-6
                    )
                    reserved = reserved.difference(
                        Point(shared_node.x_m, shared_node.y_m).buffer(fitting_radius)
                    )
                parts = list(reserved.geoms) if hasattr(reserved, "geoms") else [reserved]
                inflated.extend(
                    part for part in parts
                    if isinstance(part, Polygon) and not part.is_empty and part.area > 1e-10
                )
        try:
            points, length, bends = _route_one(
                (start_node.x_m, start_node.y_m),
                (end_node.x_m, end_node.y_m),
                tuple(inflated),
                options,
            )
        except RoutingError as exc:
            diagnostics.append(RoutingDiagnostic("ROUTE_NOT_FOUND", str(exc), segment.segment_id))
            continue
        routes.append(RoutedSegment(
            segment.segment_id, points, length, bends, segment.width_m
        ))

    routes.sort(key=lambda item: input_order[item.segment_id])
    # Final independent occupied-envelope validation remains authoritative.
    for index, first in enumerate(routes):
        first_segment = segment_map[first.segment_id]
        first_line = LineString(first.points_m)
        first_envelope = first_line.buffer(
            first.required_width_m / 2.0 + options.clearance_m,
            cap_style="flat", join_style="mitre",
        )
        for second in routes[index + 1:]:
            second_segment = segment_map[second.segment_id]
            second_line = LineString(second.points_m)
            second_envelope = second_line.buffer(
                second.required_width_m / 2.0 + options.clearance_m,
                cap_style="flat", join_style="mitre",
            )
            overlap = first_envelope.intersection(second_envelope)
            if overlap.is_empty or overlap.area <= 1e-10:
                continue
            shared_node_ids = {
                first_segment.start_node_id, first_segment.end_node_id,
            }.intersection({
                second_segment.start_node_id, second_segment.end_node_id,
            })
            allowed = None
            for node_id in sorted(shared_node_ids):
                node = node_map[node_id]
                radius = (
                    first.required_width_m / 2.0 + second.required_width_m / 2.0
                    + 2.0 * options.clearance_m + 1e-6
                )
                zone = Point(node.x_m, node.y_m).buffer(radius)
                allowed = zone if allowed is None else allowed.union(zone)
            excess = overlap if allowed is None else overlap.difference(allowed)
            if not excess.is_empty and excess.area > 1e-8:
                diagnostics.append(RoutingDiagnostic(
                    "ROUTE_ENVELOPE_COLLISION",
                    f"Duct envelopes for segments {first.segment_id!r} and "
                    f"{second.segment_id!r} overlap outside their shared fitting zone.",
                    first.segment_id,
                ))
    return SpatialRoutingResult(tuple(routes), tuple(diagnostics))

__all__ = [
    "RouteNode", "RouteObstacle", "RouteSegment", "RoutedSegment",
    "RoutingDiagnostic", "RoutingError", "RoutingOptions",
    "SpatialRoutingResult", "route_duct_network",
]
