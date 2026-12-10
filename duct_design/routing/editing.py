"""Manual waypoint editing with engineering-clearance validation."""
from __future__ import annotations

from dataclasses import replace
from math import isfinite
from typing import Sequence

from shapely.geometry import LineString, Point, Polygon

from duct_design.routing.clearance import find_inter_network_collisions
from duct_design.routing.project_adapter import ProjectRoutingResult, RoutedNetwork
from duct_design.routing.spatial_router import (
    RouteObstacle,
    RoutedSegment,
    RoutingOptions,
)
from integration.project_cad_export import DuctNetworkExportSnapshot


def apply_manual_route_edit(
    *,
    result: ProjectRoutingResult,
    networks: Sequence[DuctNetworkExportSnapshot],
    obstacles: Sequence[RouteObstacle],
    options: RoutingOptions,
    network_id: str,
    segment_id: str,
    points_m: Sequence[Sequence[float]],
) -> ProjectRoutingResult:
    """Replace one route's interior waypoints while preserving anchored endpoints.

    The edit is accepted only if it remains orthogonal, simple, obstacle-clear,
    width-clear against every other segment, and clear of every other P4 network.
    No other segment is moved or silently rerouted.
    """
    if not isinstance(result, ProjectRoutingResult) or not result.is_complete:
        raise ValueError("A complete routed project result is required before manual editing.")
    if not isinstance(options, RoutingOptions):
        raise TypeError("options must be a RoutingOptions instance.")
    network_map = {item.network_id: item for item in networks}
    if len(network_map) != len(tuple(networks)):
        raise ValueError("P4 network snapshot IDs must be unique.")
    if network_id not in network_map:
        raise ValueError(f"Unknown P4 network {network_id!r}.")
    source_network = network_map[network_id]
    routed_networks = list(result.networks)
    routed_index = next(
        (index for index, item in enumerate(routed_networks) if item.network_id == network_id),
        None,
    )
    if routed_index is None:
        raise ValueError(f"Network {network_id!r} is not present in the routed result.")
    routed_network = routed_networks[routed_index]
    source_segments = {item.segment_id: item for item in source_network.segments}
    source_segment = source_segments.get(segment_id)
    if source_segment is None:
        raise ValueError(f"Segment {segment_id!r} is not present in P4 network {network_id!r}.")
    route_index = next(
        (index for index, item in enumerate(routed_network.routes) if item.segment_id == segment_id),
        None,
    )
    if route_index is None:
        raise ValueError(f"Segment {segment_id!r} has no existing routed centerline.")
    original = routed_network.routes[route_index]

    if not isinstance(points_m, Sequence) or isinstance(points_m, (str, bytes)) or len(points_m) < 2:
        raise ValueError("Manual route points must contain at least two XY coordinates.")
    normalized: list[tuple[float, float]] = []
    for point in points_m:
        if (
            not isinstance(point, Sequence)
            or isinstance(point, (str, bytes))
            or len(point) != 2
            or any(
                isinstance(value, bool) or not isinstance(value, (int, float))
                for value in point
            )
        ):
            raise ValueError("Each manual route point must contain two numeric coordinates.")
        x, y = float(point[0]), float(point[1])
        if not isfinite(x) or not isfinite(y):
            raise ValueError("Manual route coordinates must be finite.")
        normalized.append((x, y))
    points = tuple(normalized)
    tolerance = 1e-9
    if (
        abs(points[0][0] - original.points_m[0][0]) > tolerance
        or abs(points[0][1] - original.points_m[0][1]) > tolerance
        or abs(points[-1][0] - original.points_m[-1][0]) > tolerance
        or abs(points[-1][1] - original.points_m[-1][1]) > tolerance
    ):
        raise ValueError("Manual edits must preserve the verified start and end anchors.")
    normalized[0] = original.points_m[0]
    normalized[-1] = original.points_m[-1]
    points = tuple(normalized)
    for first, second in zip(points, points[1:]):
        dx, dy = abs(second[0] - first[0]), abs(second[1] - first[1])
        if (dx <= tolerance) == (dy <= tolerance):
            raise ValueError("Every manual route leg must be non-zero and orthogonal.")
    line = LineString(points)
    if not line.is_simple or line.length <= tolerance:
        raise ValueError("Manual route must be a simple, non-degenerate centerline.")

    width = original.required_width_m
    occupied = line.buffer(
        width / 2.0 + options.clearance_m,
        cap_style="flat",
        join_style="mitre",
    )
    for obstacle in obstacles:
        polygon = Polygon(obstacle.exterior)
        inflated = polygon.buffer(width / 2.0 + options.clearance_m)
        if line.intersects(inflated):
            raise ValueError(
                f"Manual route intersects obstacle {obstacle.obstacle_id!r} after width/clearance inflation."
            )

    other_routes: list[tuple[str, RoutedSegment]] = []
    for other_network in routed_networks:
        if other_network.network_id == network_id:
            other_routes.extend(
                (other_network.network_id, item)
                for item in other_network.routes if item.segment_id != segment_id
            )
        else:
            other_routes.extend((other_network.network_id, item) for item in other_network.routes)

    node_xy: dict[str, tuple[float, float]] = {
        source_segment.start_node_id: points[0],
        source_segment.end_node_id: points[-1],
    }
    for other in routed_network.routes:
        source = source_segments[other.segment_id]
        node_xy.setdefault(source.start_node_id, other.points_m[0])
        node_xy.setdefault(source.end_node_id, other.points_m[-1])
    for other_network_id, other in other_routes:
        other_line = LineString(other.points_m)
        other_envelope = other_line.buffer(
            other.required_width_m / 2.0 + options.clearance_m,
            cap_style="flat",
            join_style="mitre",
        )
        overlap = occupied.intersection(other_envelope)
        if overlap.is_empty or overlap.area <= 1e-10:
            continue
        allowed = None
        if other_network_id == network_id:
            other_source = source_segments[other.segment_id]
            shared_nodes = {
                source_segment.start_node_id, source_segment.end_node_id,
            }.intersection({
                other_source.start_node_id, other_source.end_node_id,
            })
            for node_id in sorted(shared_nodes):
                radius = (
                    width / 2.0 + other.required_width_m / 2.0
                    + 2.0 * options.clearance_m + 1e-6
                )
                zone = Point(*node_xy[node_id]).buffer(radius)
                allowed = zone if allowed is None else allowed.union(zone)
        excess = overlap if allowed is None else overlap.difference(allowed)
        if not excess.is_empty and excess.area > 1e-8:
            raise ValueError(
                f"Manual route width envelope conflicts with {other_network_id!r}/{other.segment_id!r}."
            )

    edited_route = RoutedSegment(
        segment_id=segment_id,
        points_m=points,
        centerline_length_m=float(line.length),
        bend_count=len(points) - 2,
        required_width_m=width,
    )
    updated_routes = list(routed_network.routes)
    updated_routes[route_index] = edited_route
    routed_networks[routed_index] = replace(routed_network, routes=tuple(updated_routes))
    collisions = find_inter_network_collisions(
        routed_networks,
        clearance_m=options.clearance_m,
        shared_anchor_zones=result.shared_anchor_zones,
    )
    if collisions:
        first = collisions[0]
        raise ValueError(
            f"Manual route conflicts with network {first.second_network_id!r} "
            f"segment {first.second_segment_id!r}."
        )
    return replace(result, networks=tuple(routed_networks))


__all__ = ["apply_manual_route_edit"]
