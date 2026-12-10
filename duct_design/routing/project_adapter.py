"""Adapters from immutable P4 duct-network snapshots to P6 spatial routes.

This layer consumes only explicit metre-based node placements already present
in the export snapshot. It never derives coordinates from topology, room
centroids, terminal proximity, or engineering lengths.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from math import isfinite
from typing import Mapping, Sequence

from integration.project_cad_export import (
    DuctNetworkExportSnapshot,
    DataAvailability,
)
from .clearance import find_inter_network_collisions
from .spatial_router import (
    RouteNode,
    RouteObstacle,
    RouteSegment,
    RoutedSegment,
    RoutingOptions,
    route_duct_network,
)


_INCH_TO_M = 0.0254


@dataclass(frozen=True)
class NetworkRoutingDiagnostic:
    code: str
    message: str
    element_id: str | None = None


@dataclass(frozen=True)
class RoutedNetwork:
    network_id: str
    network_type: str
    routes: tuple[RoutedSegment, ...]
    diagnostics: tuple[NetworkRoutingDiagnostic, ...]

    @property
    def is_complete(self) -> bool:
        return not self.diagnostics and bool(self.routes)


@dataclass(frozen=True)
class ProjectRoutingResult:
    networks: tuple[RoutedNetwork, ...]
    shared_anchor_zones: tuple[tuple[str, str, float, float, float], ...] = ()

    @property
    def is_complete(self) -> bool:
        return bool(self.networks) and all(item.is_complete for item in self.networks)


def route_export_networks(
    *,
    networks: Sequence[DuctNetworkExportSnapshot],
    obstacles: Sequence[RouteObstacle] = (),
    options: RoutingOptions = RoutingOptions(),
    segment_width_overrides_in: Mapping[tuple[str, str], float] | None = None,
) -> ProjectRoutingResult:
    """Route P4 snapshot edges using only explicit, current spatial evidence.

    P4 segment width is stored in inches and converted to metres for the
    router. P4 engineering length, airflow, topology and fingerprints are
    preserved by leaving the source snapshot untouched. A segment with
    missing placement or width is reported, never guessed.
    """
    if not isinstance(options, RoutingOptions):
        raise TypeError("options must be a RoutingOptions instance.")

    if segment_width_overrides_in is not None and not isinstance(segment_width_overrides_in, Mapping):
        raise TypeError("segment_width_overrides_in must be a mapping or None.")
    width_overrides = dict(segment_width_overrides_in or {})
    for key, value in width_overrides.items():
        if (
            not isinstance(key, tuple) or len(key) != 2
            or any(not isinstance(part, str) or not part.strip() for part in key)
            or isinstance(value, bool) or not isinstance(value, (int, float))
            or not isfinite(value) or value <= 0
        ):
            raise ValueError("Width overrides must map (network_id, segment_id) to positive finite inches.")

    results: list[RoutedNetwork] = []
    seen_networks: set[str] = set()
    for network in networks:
        if not isinstance(network, DuctNetworkExportSnapshot):
            raise TypeError("networks must contain DuctNetworkExportSnapshot values.")
        if network.network_id in seen_networks:
            raise ValueError(f"Duplicate network ID {network.network_id!r}.")
        seen_networks.add(network.network_id)

        diagnostics: list[NetworkRoutingDiagnostic] = []
        if network.network_type not in {"SUPPLY", "RETURN"}:
            diagnostics.append(NetworkRoutingDiagnostic(
                "UNSUPPORTED_NETWORK_TYPE",
                f"Network type {network.network_type!r} is not SUPPLY or RETURN.",
                network.network_id,
            ))
        if network.dependency_status != "CURRENT":
            diagnostics.append(NetworkRoutingDiagnostic(
                "NETWORK_NOT_CURRENT",
                f"Network dependency status is {network.dependency_status!r}; current P4 results are required.",
                network.network_id,
            ))
        network_blocked = bool(diagnostics)

        node_map = {node.node_id: node for node in network.nodes}
        if len(node_map) != len(network.nodes):
            diagnostics.append(NetworkRoutingDiagnostic(
                "DUPLICATE_NODE_ID",
                "P4 network contains duplicate node identities; routing is blocked.",
                network.network_id,
            ))
            network_blocked = True
        segment_ids = [item.segment_id for item in network.segments]
        if len(set(segment_ids)) != len(segment_ids):
            diagnostics.append(NetworkRoutingDiagnostic(
                "DUPLICATE_SEGMENT_ID",
                "P4 network contains duplicate segment identities; routing is blocked.",
                network.network_id,
            ))
            network_blocked = True
        route_nodes: dict[str, RouteNode] = {}
        for node in network.nodes:
            placement = node.placement
            if (
                placement.availability is DataAvailability.AVAILABLE
                and placement.has_coordinates
                and placement.x_m is not None
                and placement.y_m is not None
                and isfinite(placement.x_m)
                and isfinite(placement.y_m)
            ):
                route_nodes[node.node_id] = RouteNode(
                    node.node_id, placement.x_m, placement.y_m
                )

        route_segments: list[RouteSegment] = []
        for segment in network.segments:
            if segment.start_node_id not in node_map or segment.end_node_id not in node_map:
                diagnostics.append(NetworkRoutingDiagnostic(
                    "UNKNOWN_NETWORK_NODE",
                    "P4 segment references a node absent from its network snapshot.",
                    segment.segment_id,
                ))
                continue
            missing = [
                node_id for node_id in (segment.start_node_id, segment.end_node_id)
                if node_id not in route_nodes
            ]
            if missing:
                diagnostics.append(NetworkRoutingDiagnostic(
                    "NODE_PLACEMENT_UNAVAILABLE",
                    "Explicit verified metre coordinates are missing for node(s): "
                    + ", ".join(missing),
                    segment.segment_id,
                ))
                continue
            width_in = width_overrides.get((network.network_id, segment.segment_id), segment.width_in)
            if (
                width_in is None
                or isinstance(width_in, bool)
                or not isfinite(width_in)
                or width_in <= 0
            ):
                diagnostics.append(NetworkRoutingDiagnostic(
                    "DUCT_WIDTH_UNAVAILABLE",
                    "A positive, finite P4 segment width is required for spatial clearance.",
                    segment.segment_id,
                ))
                continue
            route_segments.append(RouteSegment(
                segment_id=segment.segment_id,
                start_node_id=segment.start_node_id,
                end_node_id=segment.end_node_id,
                width_m=width_in * _INCH_TO_M,
            ))

        routed = None
        if route_segments and not network_blocked:
            # Segment-local blockers do not prevent independent valid edges.
            routed = route_duct_network(
                nodes=tuple(route_nodes.values()),
                segments=tuple(route_segments),
                obstacles=obstacles,
                options=options,
                coordinate_routes=True,
            )

        routes = routed.routes if routed is not None else ()
        if routed is not None:
            diagnostics.extend(
                NetworkRoutingDiagnostic(item.code, item.message, item.element_id)
                for item in routed.diagnostics
            )
        results.append(RoutedNetwork(
            network_id=network.network_id,
            network_type=network.network_type,
            routes=routes,
            diagnostics=tuple(diagnostics),
        ))

    for collision in find_inter_network_collisions(results, clearance_m=options.clearance_m):
        message = (
            f"Network {collision.first_network_id!r} segment {collision.first_segment_id!r} "
            f"overlaps network {collision.second_network_id!r} segment "
            f"{collision.second_segment_id!r} by {collision.overlap_area_m2:.6g} m²."
        )
        for index, item in enumerate(results):
            if item.network_id == collision.first_network_id:
                diagnostic = NetworkRoutingDiagnostic(
                    "INTER_NETWORK_DUCT_ENVELOPE_COLLISION", message,
                    collision.first_segment_id,
                )
                results[index] = replace(item, diagnostics=(*item.diagnostics, diagnostic))
            elif item.network_id == collision.second_network_id:
                diagnostic = NetworkRoutingDiagnostic(
                    "INTER_NETWORK_DUCT_ENVELOPE_COLLISION", message,
                    collision.second_segment_id,
                )
                results[index] = replace(item, diagnostics=(*item.diagnostics, diagnostic))
    return ProjectRoutingResult(tuple(results))


__all__ = [
    "NetworkRoutingDiagnostic",
    "ProjectRoutingResult",
    "RoutedNetwork",
    "route_export_networks",
]
