"""Route complete project export snapshots using verified equipment/terminal placements.

Only exact, current relationship identities are used to anchor source and
terminal nodes. Unplaced junctions are generated as routing waypoints from
their connected terminal coordinates; these are design geometry, not claimed
surveyed/CAD placements.
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import replace
from math import isclose, isfinite
from statistics import median
from typing import Mapping, Sequence

from shapely.geometry import LineString, Point

from integration.project_cad_export import (
    DataAvailability,
    DuctNetworkExportSnapshot,
    ProjectCadExportSnapshot,
)
from .clearance import find_inter_network_collisions
from .spatial_router import (
    RouteNode,
    RouteObstacle,
    RouteSegment,
    RoutedSegment,
    RoutingOptions,
)
from .network_coordinator import (
    NetworkCoordinatorOptions,
    coordinate_duct_network,
)
from .project_adapter import (
    NetworkRoutingDiagnostic,
    ProjectRoutingResult,
    RoutedNetwork,
)


def _snapshot_segment_envelope_width_in(segment: object) -> float | None:
    """Return the plan-view envelope width for either rectangular or round duct."""
    shape = str(getattr(segment, "duct_shape", "RECTANGULAR")).upper()
    if shape == "ROUND":
        return getattr(segment, "diameter_in", None)
    return getattr(segment, "width_in", None)


def _available_xy(placement: object) -> tuple[float, float] | None:
    if (
        getattr(placement, "availability", None) is DataAvailability.AVAILABLE
        and getattr(placement, "has_coordinates", False)
    ):
        x, y = getattr(placement, "x_m", None), getattr(placement, "y_m", None)
        if x is not None and y is not None and isfinite(x) and isfinite(y):
            return float(x), float(y)
    return None


def _source_equipment(snapshot: ProjectCadExportSnapshot, network: DuctNetworkExportSnapshot):
    room_ids = set(network.mapped_room_ids)
    relevant = [
        rel for rel in snapshot.relationships
        if rel.relationship_type == "room_indoor_unit"
        and rel.system_id == network.system_id
        and rel.room_id in room_ids
    ]
    if any(rel.status != "resolved" for rel in relevant):
        return None, "SOURCE_RELATIONSHIP_NOT_RESOLVED"
    indoor_ids = {rel.indoor_unit_id for rel in relevant if rel.indoor_unit_id}
    if len(indoor_ids) != 1:
        return None, "SOURCE_EQUIPMENT_AMBIGUOUS" if indoor_ids else "SOURCE_EQUIPMENT_UNMAPPED"
    indoor_id = next(iter(indoor_ids))
    matches = [
        item for item in snapshot.equipment
        if item.equipment_role == "indoor_unit"
        and item.persistent_id == indoor_id
        and item.system_id == network.system_id
        and item.identity_availability is DataAvailability.AVAILABLE
    ]
    if len(matches) != 1:
        return None, "SOURCE_EQUIPMENT_SNAPSHOT_MISSING"
    xy = _available_xy(matches[0].placement)
    if xy is None:
        return None, "SOURCE_EQUIPMENT_PLACEMENT_UNAVAILABLE"
    return xy, None


def _terminal_anchors(snapshot: ProjectCadExportSnapshot, network: DuctNetworkExportSnapshot):
    expected_kind = "diffuser" if network.network_type == "SUPPLY" else "return_grille"
    node_ids = {node.node_id for node in network.nodes}
    anchors: dict[str, tuple[float, float]] = {}
    ambiguous_node_ids: set[str] = set()
    diagnostics: list[NetworkRoutingDiagnostic] = []
    candidates = [
        terminal for terminal in snapshot.terminals
        if terminal.network_id == network.network_id
        and terminal.system_id == network.system_id
    ]
    for terminal in candidates:
        if terminal.air_terminal_kind != expected_kind:
            diagnostics.append(NetworkRoutingDiagnostic(
                "TERMINAL_KIND_MISMATCH",
                f"Terminal {terminal.air_terminal_id!r} is {terminal.air_terminal_kind!r}; "
                f"{network.network_type} requires {expected_kind!r}.",
                terminal.air_terminal_id,
            ))
            continue
        if terminal.identity_availability is not DataAvailability.AVAILABLE:
            diagnostics.append(NetworkRoutingDiagnostic(
                "TERMINAL_IDENTITY_UNAVAILABLE",
                "Terminal identity is not verified in the project snapshot.",
                terminal.terminal_id,
            ))
            continue
        if terminal.dependency_status != "CURRENT":
            diagnostics.append(NetworkRoutingDiagnostic(
                "TERMINAL_NOT_CURRENT",
                f"Terminal dependency status is {terminal.dependency_status!r}.",
                terminal.terminal_id,
            ))
            continue
        if not terminal.node_id:
            diagnostics.append(NetworkRoutingDiagnostic(
                "TERMINAL_NODE_UNMAPPED",
                "Verified terminal has no exact P4 node mapping.",
                terminal.terminal_id,
            ))
            continue
        if terminal.node_id not in node_ids:
            diagnostics.append(NetworkRoutingDiagnostic(
                "TERMINAL_NODE_UNKNOWN",
                "Terminal relationship references a node absent from the P4 network.",
                terminal.node_id,
            ))
            continue
        room_terminal = any(
            rel.relationship_type == "room_terminal"
            and rel.status == "resolved"
            and rel.room_id == terminal.project_room_id
            and rel.system_id == network.system_id
            and rel.terminal_id == terminal.terminal_id
            and rel.air_terminal_id == terminal.air_terminal_id
            for rel in snapshot.relationships
        )
        terminal_network = any(
            rel.relationship_type == "terminal_network"
            and rel.status == "resolved"
            and rel.system_id == network.system_id
            and rel.terminal_id == terminal.terminal_id
            and rel.network_id == network.network_id
            and rel.node_id == terminal.node_id
            for rel in snapshot.relationships
        )
        if not room_terminal or not terminal_network:
            diagnostics.append(NetworkRoutingDiagnostic(
                "TERMINAL_RELATIONSHIP_UNVERIFIED",
                "Both resolved ROOM_TERMINAL and TERMINAL_NETWORK relationships must match the P4 topology.",
                terminal.terminal_id,
            ))
            continue
        xy = _available_xy(terminal.placement)
        if xy is None:
            diagnostics.append(NetworkRoutingDiagnostic(
                "TERMINAL_PLACEMENT_UNAVAILABLE",
                "Terminal has no verified metre-based placement.",
                terminal.air_terminal_id,
            ))
            continue
        if terminal.node_id in ambiguous_node_ids:
            continue
        previous = anchors.get(terminal.node_id)
        if previous is not None and previous != xy:
            diagnostics.append(NetworkRoutingDiagnostic(
                "CONFLICTING_TERMINAL_NODE_PLACEMENTS",
                "Multiple terminal placements claim different coordinates for one P4 node.",
                terminal.node_id,
            ))
            anchors.pop(terminal.node_id, None)
            ambiguous_node_ids.add(terminal.node_id)
            continue
        anchors[terminal.node_id] = xy
    return anchors, diagnostics


def _topology_diagnostics(
    network: DuctNetworkExportSnapshot,
    anchor_node_id: str,
) -> list[NetworkRoutingDiagnostic]:
    """Validate directed reachability and basic integrity of the P4 network graph."""
    diagnostics: list[NetworkRoutingDiagnostic] = []
    node_ids = [node.node_id for node in network.nodes]
    known_nodes = set(node_ids)
    if len(known_nodes) != len(node_ids):
        diagnostics.append(NetworkRoutingDiagnostic(
            "DUPLICATE_NETWORK_NODE_ID",
            "Network snapshot contains duplicate node identities.",
            network.network_id,
        ))
    if len({segment.segment_id for segment in network.segments}) != len(network.segments):
        diagnostics.append(NetworkRoutingDiagnostic(
            "DUPLICATE_NETWORK_SEGMENT_ID",
            "Network snapshot contains duplicate segment identities.",
            network.network_id,
        ))
    if anchor_node_id not in known_nodes:
        return diagnostics

    adjacency: dict[str, list[str]] = defaultdict(list)
    for segment in network.segments:
        if segment.start_node_id not in known_nodes or segment.end_node_id not in known_nodes:
            continue
        if network.network_type == "RETURN":
            adjacency[segment.end_node_id].append(segment.start_node_id)
        else:
            adjacency[segment.start_node_id].append(segment.end_node_id)

    reachable = {anchor_node_id}
    queue = deque([anchor_node_id])
    while queue:
        current = queue.popleft()
        for neighbour in adjacency.get(current, ()):
            if neighbour not in reachable:
                reachable.add(neighbour)
                queue.append(neighbour)

    for node in network.nodes:
        if node.node_type == "TERMINAL" and node.node_id not in reachable:
            diagnostics.append(NetworkRoutingDiagnostic(
                "TERMINAL_UNREACHABLE",
                "Terminal node is not directionally reachable from the equipment-side anchor.",
                node.node_id,
            ))
    for segment in network.segments:
        traversal_start = (
            segment.end_node_id if network.network_type == "RETURN" else segment.start_node_id
        )
        if (
            segment.start_node_id in known_nodes
            and segment.end_node_id in known_nodes
            and traversal_start not in reachable
        ):
            diagnostics.append(NetworkRoutingDiagnostic(
                "ORPHAN_SEGMENT",
                "Duct segment belongs to a component disconnected from the equipment-side anchor.",
                segment.segment_id,
            ))
        if (
            segment.start_node_id == segment.end_node_id
            or not isfinite(segment.length_ft)
            or segment.length_ft <= 0
        ):
            diagnostics.append(NetworkRoutingDiagnostic(
                "ZERO_LENGTH_SEGMENT",
                "Duct segment must connect distinct nodes and have a positive finite design length.",
                segment.segment_id,
            ))
    return diagnostics


def _coincident_explicit_placement_diagnostics(
    network: DuctNetworkExportSnapshot,
    terminal_anchors: dict[str, tuple[float, float]],
) -> list[NetworkRoutingDiagnostic]:
    """Reject explicitly placed junctions that coincide with another network node."""
    node_types = {node.node_id: node.node_type for node in network.nodes}
    placements: dict[str, tuple[float, float]] = {}
    for node in network.nodes:
        xy = _available_xy(node.placement)
        if xy is not None:
            placements[node.node_id] = xy
    placements.update(terminal_anchors)

    junction_ids = {
        node_id for node_id, node_type in node_types.items() if node_type == "JUNCTION"
    }
    diagnostics: list[NetworkRoutingDiagnostic] = []
    placed_ids = sorted(placements)
    for index, first_id in enumerate(placed_ids):
        for second_id in placed_ids[index + 1:]:
            if (
                placements[first_id] == placements[second_id]
                and (first_id in junction_ids or second_id in junction_ids)
            ):
                diagnostics.append(NetworkRoutingDiagnostic(
                    "COINCIDENT_EXPLICIT_NODE_PLACEMENTS",
                    f"Explicit placements for nodes {first_id!r} and {second_id!r} "
                    "share the same coordinates; junction geometry must be distinct.",
                    first_id,
                ))
    return diagnostics


def _junction_waypoints(
    network: DuctNetworkExportSnapshot,
    coordinates: dict[str, tuple[float, float]],
    terminal_node_ids: set[str],
) -> list[NetworkRoutingDiagnostic]:
    """Place unplaced junctions by a rooted, top-down rectilinear-median heuristic.

    Each junction's candidate set contains its already placed parent plus all
    reachable placed terminal anchors in its downstream subtree. Processing
    from the source/sink outward prevents nested junctions from collapsing
    onto the same global-source midpoint. Non-tree topology and degenerate
    waypoints are rejected rather than repaired with guessed offsets.
    """
    diagnostics: list[NetworkRoutingDiagnostic] = []
    outgoing: dict[str, list[str]] = defaultdict(list)
    for segment in network.segments:
        outgoing[segment.start_node_id].append(segment.end_node_id)

    if network.network_type == "RETURN":
        traversal: dict[str, list[str]] = defaultdict(list)
        for segment in network.segments:
            traversal[segment.end_node_id].append(segment.start_node_id)
        root_id = network.sink_node_id or network.source_node_id
    else:
        traversal = outgoing
        root_id = network.source_node_id

    node_types = {node.node_id: node.node_type for node in network.nodes}
    if root_id not in node_types:
        return [NetworkRoutingDiagnostic(
            "JUNCTION_ROOT_UNRESOLVED",
            "The source/sink root node is absent from the P4 network snapshot.",
            root_id,
        )]

    # Verify that the directed P4 topology is a single rooted tree before
    # generating any intermediate junction coordinates.
    parent: dict[str, str] = {}
    order: list[str] = []
    visited = {root_id}
    queue = deque([root_id])
    while queue:
        current = queue.popleft()
        for child in sorted(traversal.get(current, ())):
            if child in visited:
                ancestor = current
                is_cycle = child == root_id
                while ancestor in parent:
                    if ancestor == child:
                        is_cycle = True
                        break
                    ancestor = parent[ancestor]
                if is_cycle:
                    code = "TOPOLOGY_CYCLE"
                elif parent.get(child) != current:
                    code = "TOPOLOGY_MULTIPLE_PARENT"
                else:
                    code = "TOPOLOGY_DUPLICATE_EDGE"
                diagnostics.append(NetworkRoutingDiagnostic(
                    code,
                    "P6 waypoint generation requires a directed rooted tree; "
                    "a cycle, duplicate edge, or multiply-parented node was found.",
                    child,
                ))
                continue
            visited.add(child)
            parent[child] = current
            order.append(child)
            queue.append(child)

    referenced_nodes = {
        node_id
        for segment in network.segments
        for node_id in (segment.start_node_id, segment.end_node_id)
    }
    unreachable = sorted(referenced_nodes - visited)
    if unreachable:
        diagnostics.append(NetworkRoutingDiagnostic(
            "TOPOLOGY_DISCONNECTED",
            "P4 segment nodes are not reachable from the source/sink root: "
            + ", ".join(unreachable),
            network.network_id,
        ))
    if diagnostics:
        return diagnostics

    for node_id in order:
        if node_types.get(node_id) != "JUNCTION" or node_id in coordinates:
            continue
        parent_id = parent.get(node_id)
        parent_xy = coordinates.get(parent_id) if parent_id is not None else None
        if parent_xy is None:
            diagnostics.append(NetworkRoutingDiagnostic(
                "JUNCTION_PARENT_PLACEMENT_UNAVAILABLE",
                "The upstream parent must have a verified or previously generated "
                "waypoint before this junction can be positioned.",
                node_id,
            ))
            continue

        descendants = deque(sorted(traversal.get(node_id, ())))
        descendant_visited: set[str] = set()
        terminal_points: list[tuple[float, float]] = []
        while descendants:
            current = descendants.popleft()
            if current in descendant_visited:
                continue
            descendant_visited.add(current)
            if current in terminal_node_ids:
                if current in coordinates:
                    terminal_points.append(coordinates[current])
                continue
            descendants.extend(sorted(traversal.get(current, ())))

        if not terminal_points:
            diagnostics.append(NetworkRoutingDiagnostic(
                "JUNCTION_WAYPOINT_UNRESOLVED",
                "Junction has no reachable, spatially placed terminal subtree; "
                "an explicit node placement is required.",
                node_id,
            ))
            continue

        candidate_points = [parent_xy, *terminal_points]
        waypoint = (
            float(median(point[0] for point in candidate_points)),
            float(median(point[1] for point in candidate_points)),
        )
        if waypoint == parent_xy or waypoint in terminal_points:
            diagnostics.append(NetworkRoutingDiagnostic(
                "JUNCTION_WAYPOINT_DEGENERATE",
                "The rectilinear-median waypoint coincides with an adjacent anchor; "
                "provide an explicit junction placement rather than applying an arbitrary offset.",
                node_id,
            ))
            continue
        coordinates[node_id] = waypoint
    return diagnostics

def _route_intersection_diagnostics(
    network: DuctNetworkExportSnapshot,
    routes: Sequence[RoutedSegment],
    coordinates: dict[str, tuple[float, float]],
) -> list[NetworkRoutingDiagnostic]:
    """Reject crossings/overlaps between routes that are not joined topologically."""
    segment_map = {segment.segment_id: segment for segment in network.segments}
    diagnostics: list[NetworkRoutingDiagnostic] = []
    for index, first in enumerate(routes):
        first_segment = segment_map[first.segment_id]
        first_line = LineString(first.points_m)
        for second in routes[index + 1:]:
            second_segment = segment_map[second.segment_id]
            shared_nodes = {
                first_segment.start_node_id,
                first_segment.end_node_id,
            }.intersection({
                second_segment.start_node_id,
                second_segment.end_node_id,
            })
            intersection = first_line.intersection(LineString(second.points_m))
            if intersection.is_empty:
                continue
            allowed_points = {
                coordinates[node_id] for node_id in shared_nodes
                if node_id in coordinates
            }
            if (
                intersection.geom_type == "Point"
                and any(intersection.distance(Point(point)) <= 1e-9 for point in allowed_points)
            ):
                continue
            diagnostics.append(NetworkRoutingDiagnostic(
                "ROUTE_INTERSECTION",
                f"Generated centerlines for segments {first.segment_id!r} and "
                f"{second.segment_id!r} intersect or overlap away from a shared "
                "topological connection.",
                first.segment_id,
            ))
    return diagnostics



def _main_trunk_segment_ids(network: DuctNetworkExportSnapshot) -> tuple[str, ...]:
    """Identify the unbranched root trunk from the immutable P4 topology.

    Supply is traversed away from its source; Return is traversed backwards
    from its sink. The trunk stops at the first branch, merge, or ambiguous
    continuation. No geometric or airflow-based guess is made.
    """
    segments = tuple(network.segments)
    if network.network_type == "SUPPLY":
        root = network.source_node_id

        def candidates(node_id: str):
            return [segment for segment in segments if segment.start_node_id == node_id]

        def advance(segment: object) -> str:
            return segment.end_node_id
    else:
        root = network.sink_node_id or network.source_node_id

        def candidates(node_id: str):
            return [segment for segment in segments if segment.end_node_id == node_id]

        def advance(segment: object) -> str:
            return segment.start_node_id
    ordered: list[str] = []
    visited_nodes = {root}
    current = root
    while current:
        choices = candidates(current)
        if len(choices) != 1:
            break
        segment = choices[0]
        next_node = advance(segment)
        if next_node in visited_nodes:
            break
        ordered.append(segment.segment_id)
        visited_nodes.add(next_node)
        current = next_node
    return tuple(ordered)


def _external_network_reservations(
    network: DuctNetworkExportSnapshot,
    previously_routed: Sequence[tuple[DuctNetworkExportSnapshot, RoutedNetwork]],
    source_connections: dict[str, tuple[str, tuple[float, float], float]],
    candidate_segment: RouteSegment,
    options: RoutingOptions,
) -> tuple[RouteObstacle, ...]:
    """Reserve previously routed networks; open only a shared indoor-unit zone."""
    current_source = source_connections.get(network.network_id)
    current_root = (
        network.source_node_id
        if network.network_type == "SUPPLY"
        else (network.sink_node_id or network.source_node_id)
    )
    reservations: list[RouteObstacle] = []

    for previous_network, previous_result in previously_routed:
        previous_source = source_connections.get(previous_network.network_id)
        same_equipment_anchor = (
            current_source is not None
            and previous_source is not None
            and current_source[0] == previous_source[0]
            and isclose(current_source[1][0], previous_source[1][0], rel_tol=0.0, abs_tol=1e-9)
            and isclose(current_source[1][1], previous_source[1][1], rel_tol=0.0, abs_tol=1e-9)
        )
        previous_root = (
            previous_network.source_node_id
            if previous_network.network_type == "SUPPLY"
            else (previous_network.sink_node_id or previous_network.source_node_id)
        )
        previous_segments = {item.segment_id: item for item in previous_network.segments}

        for route in previous_result.routes:
            previous_segment = previous_segments.get(route.segment_id)
            if previous_segment is None:
                continue
            envelope = LineString(route.points_m).buffer(
                route.required_width_m / 2.0 + options.clearance_m + 1e-6,
                cap_style="flat",
                join_style="mitre",
            )
            # Only the candidate segment incident to the shared equipment
            # root may use the local connection opening. Other branches keep
            # the complete external reservation as a hard obstacle.
            candidate_root_incident = current_root in {
                candidate_segment.start_node_id,
                candidate_segment.end_node_id,
            }
            if (
                same_equipment_anchor
                and previous_root in {previous_segment.start_node_id, previous_segment.end_node_id}
                and candidate_root_incident
            ):
                candidate_width = candidate_segment.width_m
                allowed_radius = (
                    route.required_width_m / 2.0
                    + candidate_width / 2.0
                    + 2.0 * options.clearance_m
                    + 1e-6
                )
                cut_radius = (
                    allowed_radius
                    + candidate_width / 2.0
                    + options.clearance_m
                    + options.boundary_offset_m
                    + 1e-6
                )
                envelope = envelope.difference(
                    Point(current_source[1]).buffer(cut_radius)
                )

            polygons = (
                (envelope,) if envelope.geom_type == "Polygon"
                else tuple(
                    part for part in getattr(envelope, "geoms", ())
                    if part.geom_type == "Polygon"
                )
            )
            for index, polygon in enumerate(polygons):
                if polygon.is_empty or polygon.area <= 1e-12:
                    continue
                reservations.append(RouteObstacle(
                    obstacle_id=(
                        f"external:{previous_network.network_id}:"
                        f"{route.segment_id}:{index}"
                    ),
                    exterior=tuple((float(x), float(y)) for x, y in polygon.exterior.coords),
                    holes=tuple(
                        tuple((float(x), float(y)) for x, y in ring.coords)
                        for ring in polygon.interiors
                    ),
                ))
    return tuple(reservations)

def route_project_snapshot(
    *,
    snapshot: ProjectCadExportSnapshot,
    obstacles: Sequence[RouteObstacle] = (),
    options: RoutingOptions = RoutingOptions(),
    segment_width_overrides_in: Mapping[tuple[str, str], float] | None = None,
) -> ProjectRoutingResult:
    """Generate connected 2D routes for each P4 network in a project snapshot.

    Source anchors come from the uniquely related indoor unit; terminal anchors
    come from exact terminal-to-network/node mappings. Missing junctions are
    generated as deterministic median waypoints from terminal coordinates.
    """
    if not isinstance(snapshot, ProjectCadExportSnapshot):
        raise TypeError("snapshot must be a ProjectCadExportSnapshot.")
    if not isinstance(options, RoutingOptions):
        raise TypeError("options must be a RoutingOptions instance.")
    if segment_width_overrides_in is not None and not isinstance(segment_width_overrides_in, Mapping):
        raise TypeError("segment_width_overrides_in must be a mapping or None.")
    width_overrides = dict(segment_width_overrides_in or {})
    valid_width_keys = {
        (network.network_id, segment.segment_id)
        for network in snapshot.networks for segment in network.segments
    }
    if set(width_overrides) - valid_width_keys:
        raise ValueError("Selected width overrides reference unknown P4 networks or segments.")
    for key, value in width_overrides.items():
        if (
            not isinstance(key, tuple) or len(key) != 2
            or any(not isinstance(part, str) or not part.strip() for part in key)
            or isinstance(value, bool) or not isinstance(value, (int, float))
            or not isfinite(value) or value <= 0
        ):
            raise ValueError("Width overrides must map (network_id, segment_id) to positive finite inches.")

    results: list[RoutedNetwork] = []
    source_connections: dict[str, tuple[str, tuple[float, float], float]] = {}
    previously_routed: list[tuple[DuctNetworkExportSnapshot, RoutedNetwork]] = []
    original_network_order = {
        network.network_id: index for index, network in enumerate(snapshot.networks)
    }
    processing_networks = sorted(
        snapshot.networks,
        key=lambda network: (
            network.system_id,
            0 if network.network_type == "SUPPLY" else 1 if network.network_type == "RETURN" else 2,
            network.network_id,
        ),
    )
    if snapshot.dependency_status != "CURRENT":
        return ProjectRoutingResult(tuple(
            RoutedNetwork(
                network.network_id,
                network.network_type,
                (),
                (NetworkRoutingDiagnostic(
                    "PROJECT_SNAPSHOT_NOT_CURRENT",
                    "A current project export snapshot is required for spatial routing.",
                    network.network_id,
                ),),
                expected_source_segment_ids=tuple(segment.segment_id for segment in network.segments),
            )
            for network in snapshot.networks
        ))
    # Route in canonical system/type/ID order so reservation results do not
    # depend on the order in which the project snapshot serialized networks.
    for network in processing_networks:
        diagnostics: list[NetworkRoutingDiagnostic] = []
        if not network.segments:
            diagnostics.append(NetworkRoutingDiagnostic(
                "NETWORK_HAS_NO_SEGMENTS",
                "P4 network has no duct segments to route.",
                network.network_id,
            ))
        if network.network_type not in {"SUPPLY", "RETURN"}:
            diagnostics.append(NetworkRoutingDiagnostic(
                "UNSUPPORTED_NETWORK_TYPE",
                f"Unsupported network type {network.network_type!r}.",
                network.network_id,
            ))
        if network.dependency_status != "CURRENT":
            diagnostics.append(NetworkRoutingDiagnostic(
                "NETWORK_NOT_CURRENT",
                f"Network dependency status is {network.dependency_status!r}.",
                network.network_id,
            ))
        if diagnostics:
            results.append(RoutedNetwork(
                network.network_id, network.network_type, (), tuple(diagnostics),
                expected_source_segment_ids=tuple(segment.segment_id for segment in network.segments),
            ))
            continue

        coordinates: dict[str, tuple[float, float]] = {}
        for node in network.nodes:
            xy = _available_xy(node.placement)
            if xy is not None:
                coordinates[node.node_id] = xy

        terminal_anchors, terminal_diagnostics = _terminal_anchors(snapshot, network)
        diagnostics.extend(terminal_diagnostics)
        for node_id, xy in terminal_anchors.items():
            if node_id in coordinates and coordinates[node_id] != xy:
                diagnostics.append(NetworkRoutingDiagnostic(
                    "NODE_TERMINAL_COORDINATE_CONFLICT",
                    "P4 node placement conflicts with its verified terminal placement.",
                    node_id,
                ))
            else:
                coordinates[node_id] = xy

        source_xy, source_error = _source_equipment(snapshot, network)
        if source_error is None and source_xy is not None:
            source_relations = [
                rel for rel in snapshot.relationships
                if rel.relationship_type == "room_indoor_unit"
                and rel.status == "resolved"
                and rel.system_id == network.system_id
                and rel.room_id in set(network.mapped_room_ids)
            ]
            indoor_ids = {rel.indoor_unit_id for rel in source_relations if rel.indoor_unit_id}
            root_id = (
                network.source_node_id
                if network.network_type == "SUPPLY"
                else (network.sink_node_id or network.source_node_id)
            )
            root_widths = [
                width_overrides.get(
                    (network.network_id, segment.segment_id), _snapshot_segment_envelope_width_in(segment)
                ) * 0.0254
                for segment in network.segments
                if root_id in {segment.start_node_id, segment.end_node_id}
                and width_overrides.get(
                    (network.network_id, segment.segment_id), _snapshot_segment_envelope_width_in(segment)
                ) is not None
                and isfinite(width_overrides.get(
                    (network.network_id, segment.segment_id), _snapshot_segment_envelope_width_in(segment)
                ))
                and width_overrides.get(
                    (network.network_id, segment.segment_id), _snapshot_segment_envelope_width_in(segment)
                ) > 0
            ]
            if len(indoor_ids) == 1 and root_widths:
                source_connections[network.network_id] = (
                    next(iter(indoor_ids)), source_xy, max(root_widths)
                )
        source_node_id = (
            network.source_node_id
            if network.network_type == "SUPPLY"
            else (network.sink_node_id or network.source_node_id)
        )
        if source_error:
            diagnostics.append(NetworkRoutingDiagnostic(
                source_error,
                "A unique, current, spatially placed indoor unit could not be resolved "
                "through the network's mapped rooms and ROOM_INDOOR_UNIT relationships.",
                network.network_id,
            ))
        elif source_node_id in coordinates and coordinates[source_node_id] != source_xy:
            diagnostics.append(NetworkRoutingDiagnostic(
                "SOURCE_NODE_COORDINATE_CONFLICT",
                "P4 source node placement conflicts with the related indoor-unit placement.",
                source_node_id,
            ))
        else:
            coordinates[source_node_id] = source_xy

        terminal_node_ids = set(terminal_anchors)
        diagnostics.extend(_coincident_explicit_placement_diagnostics(network, terminal_anchors))
        diagnostics.extend(_topology_diagnostics(network, source_node_id))
        node_ids = {node.node_id for node in network.nodes}
        if source_node_id not in node_ids:
            diagnostics.append(NetworkRoutingDiagnostic(
                "SOURCE_NODE_UNKNOWN",
                "The related indoor unit maps to a source/sink node absent from the P4 topology.",
                source_node_id,
            ))
        diagnostics.extend(_junction_waypoints(network, coordinates, terminal_node_ids))

        for segment in network.segments:
            for node_id in (segment.start_node_id, segment.end_node_id):
                if node_id not in node_ids:
                    diagnostics.append(NetworkRoutingDiagnostic(
                        "UNKNOWN_NETWORK_NODE",
                        "P4 segment references a node absent from its network snapshot.",
                        segment.segment_id,
                    ))
                elif node_id not in coordinates:
                    diagnostics.append(NetworkRoutingDiagnostic(
                        "NODE_PLACEMENT_UNAVAILABLE",
                        "No verified placement or generated junction waypoint is available.",
                        node_id,
                    ))
            effective_width_in = width_overrides.get(
                (network.network_id, segment.segment_id), _snapshot_segment_envelope_width_in(segment)
            )
            if (
                effective_width_in is None or isinstance(effective_width_in, bool)
                or not isfinite(effective_width_in) or effective_width_in <= 0
            ):
                diagnostics.append(NetworkRoutingDiagnostic(
                    "DUCT_WIDTH_UNAVAILABLE",
                    "A positive finite P4 width is required for spatial clearance.",
                    segment.segment_id,
                ))

        routes: tuple[RoutedSegment, ...] = ()
        if not diagnostics:
            route_nodes = tuple(
                RouteNode(node_id, xy[0], xy[1])
                for node_id, xy in sorted(coordinates.items())
            )
            route_segments = tuple(
                RouteSegment(
                    segment.segment_id,
                    segment.start_node_id,
                    segment.end_node_id,
                    width_overrides.get(
                        (network.network_id, segment.segment_id), _snapshot_segment_envelope_width_in(segment)
                    ) * 0.0254,
                )
                for segment in network.segments
            )
            coordinated = coordinate_duct_network(
                nodes=route_nodes,
                segments=route_segments,
                main_trunk_segment_ids=_main_trunk_segment_ids(network),
                obstacles=obstacles,
                additional_obstacles_by_segment={
                    segment.segment_id: _external_network_reservations(
                        network,
                        previously_routed,
                        source_connections,
                        segment,
                        options,
                    )
                    for segment in route_segments
                },
                options=NetworkCoordinatorOptions(routing=options),
            )
            routes = coordinated.routes
            diagnostics.extend(
                NetworkRoutingDiagnostic(item.code, item.message, item.element_id)
                for item in coordinated.diagnostics
            )
            diagnostics.extend(
                _route_intersection_diagnostics(network, routes, coordinates)
            )

        results.append(RoutedNetwork(
            network_id=network.network_id,
            network_type=network.network_type,
            routes=routes,
            diagnostics=tuple(diagnostics),
            expected_source_segment_ids=tuple(segment.segment_id for segment in network.segments),
        ))
        previously_routed.append((network, results[-1]))
    results.sort(key=lambda item: original_network_order[item.network_id])
    shared_anchor_zones: list[tuple[str, str, float, float, float]] = []
    network_ids = [item.network_id for item in snapshot.networks]
    for index, first_id in enumerate(network_ids):
        first = source_connections.get(first_id)
        if first is None:
            continue
        for second_id in network_ids[index + 1:]:
            second = source_connections.get(second_id)
            if second is None or first[0] != second[0]:
                continue
            if not (
                isclose(first[1][0], second[1][0], rel_tol=0.0, abs_tol=1e-9)
                and isclose(first[1][1], second[1][1], rel_tol=0.0, abs_tol=1e-9)
            ):
                continue
            radius = (
                first[2] / 2.0 + second[2] / 2.0
                + 2.0 * options.clearance_m + 1e-6
            )
            shared_anchor_zones.append((
                first_id, second_id, first[1][0], first[1][1], radius,
            ))
    for collision in find_inter_network_collisions(
        results,
        clearance_m=options.clearance_m,
        shared_anchor_zones=tuple(shared_anchor_zones),
    ):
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
    return ProjectRoutingResult(tuple(results), tuple(shared_anchor_zones))


__all__ = ["route_project_snapshot"]
