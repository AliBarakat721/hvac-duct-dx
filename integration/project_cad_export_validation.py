"""Deterministic validation for immutable Unified Project CAD Export snapshots."""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

from integration.project_cad_export import (
    CadSpatialGeometryRef,
    DataAvailability,
    ExportValidationCode,
    ExportValidationFinding,
    ExportValidationSeverity,
    NetworkSpatialAvailability,
    ProjectCadExportSnapshot,
)

_METRE_UNITS = {
    "m": (1.0, "metre"),
    "meter": (1.0, "metre"),
    "meters": (1.0, "metre"),
    "metre": (1.0, "metre"),
    "metres": (1.0, "metre"),
    "in": (0.0254, "linear"),
    "inch": (0.0254, "linear"),
    "inches": (0.0254, "linear"),
    "ft": (0.3048, "linear"),
    "foot": (0.3048, "linear"),
    "feet": (0.3048, "linear"),
    "mm": (0.001, "linear"),
    "millimeter": (0.001, "linear"),
    "millimeters": (0.001, "linear"),
    "millimetre": (0.001, "linear"),
    "millimetres": (0.001, "linear"),
    "cm": (0.01, "linear"),
    "centimeter": (0.01, "linear"),
    "centimeters": (0.01, "linear"),
    "centimetre": (0.01, "linear"),
    "centimetres": (0.01, "linear"),
}
_RELATION_TYPES = {
    "room_indoor_unit",
    "outdoor_indoor_unit",
    "room_terminal",
    "terminal_network",
    "cad_segment_network",
    "room_network",
    "cad_entity_assignment",
}
_RELATION_STATUSES = {"resolved", "stale", "unresolved", "ambiguous", "invalid"}
_DEPENDENCY_STATUSES = {
    "CURRENT",
    "STALE",
    "INVALID",
    "BLOCKED",
    "NOT_CHECKED",
    "REVALIDATION_FAILED",
}
_CAD_POLYLINE_KINDS = {"LWPOLYLINE", "POLYLINE"}


def _cross(a: Sequence[float], b: Sequence[float], c: Sequence[float]) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(a: Sequence[float], b: Sequence[float], p: Sequence[float]) -> bool:
    return (
        min(a[0], b[0]) <= p[0] <= max(a[0], b[0])
        and min(a[1], b[1]) <= p[1] <= max(a[1], b[1])
        and math.isclose(_cross(a, b, p), 0.0, abs_tol=1e-12)
    )


def _segments_intersect(
    a: Sequence[float],
    b: Sequence[float],
    c: Sequence[float],
    d: Sequence[float],
) -> bool:
    ab_c = _cross(a, b, c)
    ab_d = _cross(a, b, d)
    cd_a = _cross(c, d, a)
    cd_b = _cross(c, d, b)
    if ab_c * ab_d < 0 and cd_a * cd_b < 0:
        return True
    return (
        (math.isclose(ab_c, 0.0, abs_tol=1e-12) and _on_segment(a, b, c))
        or (math.isclose(ab_d, 0.0, abs_tol=1e-12) and _on_segment(a, b, d))
        or (math.isclose(cd_a, 0.0, abs_tol=1e-12) and _on_segment(c, d, a))
        or (math.isclose(cd_b, 0.0, abs_tol=1e-12) and _on_segment(c, d, b))
    )


def _ring_issues(ring: Sequence[Sequence[float]]) -> tuple[str, ...]:
    if len(ring) < 3:
        return ("has fewer than three vertices",)
    if any(len(point) != 2 or not all(math.isfinite(value) for value in point) for point in ring):
        return ("contains non-finite or non-2D coordinates",)
    if any(ring[index] == ring[(index + 1) % len(ring)] for index in range(len(ring))):
        return ("contains a zero-length edge",)
    twice_area = sum(
        ring[index][0] * ring[(index + 1) % len(ring)][1]
        - ring[(index + 1) % len(ring)][0] * ring[index][1]
        for index in range(len(ring))
    )
    if math.isclose(twice_area, 0.0, abs_tol=1e-12):
        return ("has zero area",)
    edge_count = len(ring)
    for first in range(edge_count):
        a = ring[first]
        b = ring[(first + 1) % edge_count]
        for second in range(first + 1, edge_count):
            if second in {first, (first + 1) % edge_count}:
                continue
            if first == 0 and second == edge_count - 1:
                continue
            c = ring[second]
            d = ring[(second + 1) % edge_count]
            if _segments_intersect(a, b, c, d):
                return ("self-intersects",)
    return ()


def _point_in_ring(point: Sequence[float], ring: Sequence[Sequence[float]]) -> bool:
    inside = False
    for index, first in enumerate(ring):
        second = ring[(index + 1) % len(ring)]
        if _on_segment(first, second, point):
            return True
        if (first[1] > point[1]) != (second[1] > point[1]):
            crossing_x = (
                (second[0] - first[0]) * (point[1] - first[1])
                / (second[1] - first[1])
                + first[0]
            )
            if point[0] < crossing_x:
                inside = not inside
    return inside


def _rings_intersect(
    first: Sequence[Sequence[float]],
    second: Sequence[Sequence[float]],
) -> bool:
    return any(
        _segments_intersect(
            first[index],
            first[(index + 1) % len(first)],
            second[other],
            second[(other + 1) % len(second)],
        )
        for index in range(len(first))
        for other in range(len(second))
    )


def _cad_geometry_supported(ref: CadSpatialGeometryRef) -> bool:
    if ref.entity_kind == "LINE":
        return len(ref.points_m) == 2 and not ref.bulges
    if ref.entity_kind in _CAD_POLYLINE_KINDS:
        return (
            len(ref.points_m) >= (3 if ref.closed else 2)
            and (not ref.bulges or len(ref.bulges) == len(ref.points_m))
        )
    return False


def _validate_dependency_graph(
    graph: object,
    entity_type: str,
    entity_id: str | None,
    add,
) -> None:
    if not isinstance(graph, Mapping):
        add(
            ExportValidationCode.STALE_DEPENDENCY,
            ExportValidationSeverity.ERROR,
            entity_type,
            entity_id,
            "Dependency graph is not a mapping.",
        )
        return
    records: dict[str, Mapping[str, object]] = {}
    for kind, record in graph.items():
        if not isinstance(kind, str) or not isinstance(record, Mapping):
            add(
                ExportValidationCode.STALE_DEPENDENCY,
                ExportValidationSeverity.ERROR,
                entity_type,
                entity_id,
                "Dependency graph contains an invalid node.",
            )
            continue
        records[kind] = record
    for kind, record in records.items():
        status = record.get("status", "NOT_CHECKED")
        if not isinstance(status, str) or status not in _DEPENDENCY_STATUSES:
            add(
                ExportValidationCode.STALE_DEPENDENCY,
                ExportValidationSeverity.ERROR,
                entity_type,
                entity_id,
                f"Dependency node {kind!r} has an invalid status.",
            )
            continue
        if status != "CURRENT":
            continue
        if not record.get("input_fingerprint") or not record.get("result_fingerprint"):
            add(
                ExportValidationCode.STALE_DEPENDENCY,
                ExportValidationSeverity.ERROR,
                entity_type,
                entity_id,
                f"Current dependency node {kind!r} lacks fingerprint provenance.",
            )
        upstream = record.get("upstream", {})
        if not isinstance(upstream, Mapping):
            add(
                ExportValidationCode.STALE_DEPENDENCY,
                ExportValidationSeverity.ERROR,
                entity_type,
                entity_id,
                f"Dependency node {kind!r} has invalid upstream references.",
            )
            continue
        for upstream_kind, revision in upstream.items():
            source = records.get(upstream_kind) if isinstance(upstream_kind, str) else None
            source_revision = source.get("revision") if source is not None else None
            if source is None or (
                not isinstance(revision, int)
                or isinstance(revision, bool)
                or not isinstance(source_revision, int)
                or isinstance(source_revision, bool)
                or source_revision != revision
                or source.get("status") != "CURRENT"
            ):
                add(
                    ExportValidationCode.STALE_DEPENDENCY,
                    ExportValidationSeverity.ERROR,
                    entity_type,
                    entity_id,
                    f"Current dependency node {kind!r} has stale or invalid upstream revisions.",
                )


def validate_project_cad_export_snapshot(
    snapshot: ProjectCadExportSnapshot,
) -> tuple[ExportValidationFinding, ...]:
    """Return stable findings without modifying the supplied snapshot."""
    if not isinstance(snapshot, ProjectCadExportSnapshot):
        raise TypeError("snapshot must be a ProjectCadExportSnapshot.")

    findings: list[ExportValidationFinding] = []

    def add(
        code: ExportValidationCode,
        severity: ExportValidationSeverity,
        entity_type: str,
        entity_id: str | None,
        message: str,
    ) -> None:
        findings.append(ExportValidationFinding(code, severity, entity_type, entity_id, message))

    if snapshot.units.casefold().strip() not in {
        "m", "meter", "meters", "metre", "metres",
    }:
        add(
            ExportValidationCode.INVALID_UNITS,
            ExportValidationSeverity.ERROR,
            "project",
            snapshot.project_key,
            f"Snapshot coordinate units {snapshot.units!r} are not verified metres.",
        )
    if snapshot.project_key is None:
        add(
            ExportValidationCode.MISSING_PERSISTENT_IDENTITY,
            ExportValidationSeverity.WARNING,
            "project",
            None,
            "No canonical project identity is available from the snapshot sources.",
        )
    identity_candidates = snapshot.metadata.get("project_identity_candidates", {})
    if isinstance(identity_candidates, Mapping):
        project_keys = {
            value for value in identity_candidates.values()
            if isinstance(value, str) and value.strip()
        }
        if len(project_keys) > 1:
            add(
                ExportValidationCode.PROJECT_IDENTITY_CONFLICT,
                ExportValidationSeverity.ERROR,
                "project",
                None,
                "Available canonical project-key sources conflict.",
            )

    room_ids: set[str] = set()
    room_geometry_revisions: dict[str, int] = {}
    equipment_ids: set[str] = set()
    outdoor_ids: set[str] = set()
    terminal_ids: set[str] = set()
    network_ids: set[str] = set()
    relationship_ids: set[str] = set()
    cad_ref_keys: set[tuple[str | None, str]] = set()

    def add_unique(target: set[str], entity_id: str, entity_type: str) -> None:
        if entity_id in target:
            add(
                ExportValidationCode.DUPLICATE_IDENTITY,
                ExportValidationSeverity.ERROR,
                entity_type,
                entity_id,
                f"Duplicate {entity_type} identity {entity_id!r}.",
            )
        target.add(entity_id)

    for room in snapshot.rooms:
        add_unique(room_ids, room.project_room_id, "room")
        room_geometry_revisions[room.project_room_id] = room.geometry_revision
        if room.geometry_availability is not DataAvailability.AVAILABLE:
            add(
                ExportValidationCode.MISSING_ROOM_GEOMETRY,
                ExportValidationSeverity.WARNING,
                "room",
                room.project_room_id,
                "Canonical room boundary geometry is unavailable.",
            )
            continue
        exterior_issues = _ring_issues(room.exterior_polygon_m)
        issues = list(exterior_issues)
        for hole_index, hole in enumerate(room.interior_holes_m):
            hole_issues = _ring_issues(hole)
            issues.extend(f"interior hole {hole_index} {issue}" for issue in hole_issues)
            if (
                not hole_issues
                and not exterior_issues
                and not _point_in_ring(hole[0], room.exterior_polygon_m)
            ):
                issues.append(f"interior hole {hole_index} is outside the exterior boundary")
            if (
                not hole_issues
                and not exterior_issues
                and len(room.exterior_polygon_m) >= 3
                and _rings_intersect(hole, room.exterior_polygon_m)
            ):
                issues.append(f"interior hole {hole_index} intersects the exterior boundary")
            for other_index, other in enumerate(room.interior_holes_m[:hole_index]):
                if (
                    not hole_issues
                    and not _ring_issues(other)
                    and (
                        _rings_intersect(hole, other)
                        or _point_in_ring(hole[0], other)
                        or _point_in_ring(other[0], hole)
                    )
                ):
                    issues.append(f"interior hole {hole_index} overlaps hole {other_index}")
        if issues:
            add(
                ExportValidationCode.INVALID_ROOM_GEOMETRY,
                ExportValidationSeverity.ERROR,
                "room",
                room.project_room_id,
                "; ".join(sorted(set(issues))),
            )
        if room.area_m2 is not None and room.area_m2 <= 0:
            add(
                ExportValidationCode.INVALID_ROOM_GEOMETRY,
                ExportValidationSeverity.ERROR,
                "room",
                room.project_room_id,
                "Room area must be positive when supplied.",
            )
        if room.perimeter_m is not None and room.perimeter_m <= 0:
            add(
                ExportValidationCode.INVALID_ROOM_GEOMETRY,
                ExportValidationSeverity.ERROR,
                "room",
                room.project_room_id,
                "Room perimeter must be positive when supplied.",
            )
        if room.dependency_status not in _DEPENDENCY_STATUSES:
            add(
                ExportValidationCode.STALE_DEPENDENCY,
                ExportValidationSeverity.ERROR,
                "room",
                room.project_room_id,
                f"Unknown dependency status {room.dependency_status!r}.",
            )
        elif room.dependency_status in {"STALE", "INVALID", "BLOCKED", "REVALIDATION_FAILED"}:
            add(
                ExportValidationCode.STALE_DEPENDENCY,
                ExportValidationSeverity.WARNING,
                "room",
                room.project_room_id,
                f"Room dependency status is {room.dependency_status}.",
            )
        dependency_graph = room.metadata.get("dependency_graph", {})
        if dependency_graph:
            _validate_dependency_graph(
                dependency_graph,
                "room",
                room.project_room_id,
                add,
            )

    for equipment in snapshot.equipment:
        if equipment.persistent_id is None:
            add(
                ExportValidationCode.MISSING_PERSISTENT_IDENTITY,
                ExportValidationSeverity.WARNING,
                "equipment",
                None,
                "Equipment selection or placement has no persistent physical identity.",
            )
        else:
            add_unique(equipment_ids, equipment.persistent_id, "equipment")
            if equipment.equipment_role == "outdoor_unit":
                add_unique(outdoor_ids, equipment.persistent_id, "outdoor_unit")
        if equipment.room_id is not None and equipment.room_id not in room_ids:
            add(
                ExportValidationCode.INVALID_RELATIONSHIP_REFERENCE,
                ExportValidationSeverity.ERROR,
                "equipment",
                equipment.persistent_id,
                f"Equipment references unknown canonical room {equipment.room_id!r}.",
            )
        for room_id in equipment.served_room_ids:
            if room_id not in room_ids:
                add(
                    ExportValidationCode.INVALID_RELATIONSHIP_REFERENCE,
                    ExportValidationSeverity.ERROR,
                    "equipment",
                    equipment.persistent_id,
                    f"Equipment serves unknown canonical room {room_id!r}.",
                )
        if equipment.placement.availability is DataAvailability.AVAILABLE:
            if not equipment.placement.has_coordinates:
                add(
                    ExportValidationCode.INVALID_PLACEMENT,
                    ExportValidationSeverity.ERROR,
                    "equipment",
                    equipment.persistent_id,
                    "Available equipment placement is missing finite x/y coordinates.",
                )
        elif equipment.confirmed_selection is not None:
            add(
                ExportValidationCode.UNCONFIRMED_EQUIPMENT_SELECTION,
                ExportValidationSeverity.WARNING,
                "equipment",
                equipment.persistent_id,
                "Selection is preserved, but no verified physical placement is available.",
            )
        if equipment.equipment_role == "outdoor_unit":
            for indoor_id in equipment.connected_indoor_unit_ids:
                if indoor_id not in equipment_ids and not any(
                    item.persistent_id == indoor_id and item.equipment_role == "indoor_unit"
                    for item in snapshot.equipment
                ):
                    add(
                        ExportValidationCode.INVALID_RELATIONSHIP_REFERENCE,
                        ExportValidationSeverity.ERROR,
                        "outdoor_unit",
                        equipment.persistent_id,
                        f"Connected indoor-unit identity {indoor_id!r} is missing.",
                    )

    network_by_id = {network.network_id: network for network in snapshot.networks}
    for terminal in snapshot.terminals:
        if terminal.air_terminal_id is None:
            add(
                ExportValidationCode.MISSING_PERSISTENT_IDENTITY,
                ExportValidationSeverity.WARNING,
                "air_terminal",
                terminal.terminal_id,
                "Terminal topology has no persistent air-terminal identity.",
            )
        else:
            add_unique(terminal_ids, terminal.air_terminal_id, "air_terminal")
        if terminal.project_room_id not in room_ids:
            add(
                ExportValidationCode.INVALID_RELATIONSHIP_REFERENCE,
                ExportValidationSeverity.ERROR,
                "air_terminal",
                terminal.air_terminal_id,
                f"Terminal references unknown canonical room {terminal.project_room_id!r}.",
            )
        if terminal.network_id is not None and terminal.network_id not in {
            network.network_id for network in snapshot.networks
        }:
            add(
                ExportValidationCode.INVALID_RELATIONSHIP_REFERENCE,
                ExportValidationSeverity.ERROR,
                "air_terminal",
                terminal.air_terminal_id,
                f"Terminal references unknown network {terminal.network_id!r}.",
            )
        if terminal.network_id in network_by_id and terminal.node_id is not None:
            network_nodes = {
                node.node_id for node in network_by_id[terminal.network_id].nodes
            }
            if terminal.node_id not in network_nodes:
                add(
                    ExportValidationCode.INVALID_RELATIONSHIP_REFERENCE,
                    ExportValidationSeverity.ERROR,
                    "air_terminal",
                    terminal.air_terminal_id,
                    f"Terminal references unknown network node {terminal.node_id!r}.",
                )
        if terminal.placement.availability is DataAvailability.AVAILABLE:
            if not terminal.placement.has_coordinates:
                add(
                    ExportValidationCode.INVALID_PLACEMENT,
                    ExportValidationSeverity.ERROR,
                    "air_terminal",
                    terminal.air_terminal_id,
                    "Available terminal placement is missing finite x/y coordinates.",
                )
        elif terminal.air_terminal_id is not None:
            add(
                ExportValidationCode.INVALID_PLACEMENT,
                ExportValidationSeverity.WARNING,
                "air_terminal",
                terminal.air_terminal_id,
                "Terminal identity is preserved, but physical placement is unavailable.",
            )

    source_p4 = snapshot.metadata.get("source_p4_state", {})
    source_networks: Mapping[str, object] = {}
    source_allocations: Sequence[object] = ()
    if isinstance(source_p4, Mapping):
        raw_networks = source_p4.get("networks", {})
        raw_allocations = source_p4.get("airflow_allocations", ())
        if isinstance(raw_networks, Mapping):
            source_networks = raw_networks
        if isinstance(raw_allocations, (list, tuple)):
            source_allocations = raw_allocations
        elif raw_allocations:
            add(
                ExportValidationCode.INVALID_NETWORK_TOPOLOGY,
                ExportValidationSeverity.ERROR,
                "p4_state",
                None,
                "Airflow allocations are not represented as a sequence.",
            )

    for network in snapshot.networks:
        add_unique(network_ids, network.network_id, "duct_network")
        node_ids: set[str] = set()
        for node in network.nodes:
            add_unique(node_ids, node.node_id, "duct_node")
            if node.placement.availability is DataAvailability.AVAILABLE:
                if not node.placement.has_coordinates:
                    add(
                        ExportValidationCode.INVALID_PLACEMENT,
                        ExportValidationSeverity.ERROR,
                        "duct_node",
                        node.node_id,
                        "Available node placement is missing finite x/y coordinates.",
                    )
        if network.network_type not in {"SUPPLY", "RETURN"}:
            add(
                ExportValidationCode.INVALID_NETWORK_TOPOLOGY,
                ExportValidationSeverity.ERROR,
                "duct_network",
                network.network_id,
                f"Unsupported network type {network.network_type!r}.",
            )
        if network.source_node_id not in node_ids:
            add(
                ExportValidationCode.INVALID_NETWORK_TOPOLOGY,
                ExportValidationSeverity.ERROR,
                "duct_network",
                network.network_id,
                f"Source node {network.source_node_id!r} is absent from the topology.",
            )
        if network.sink_node_id is not None and network.sink_node_id not in node_ids:
            add(
                ExportValidationCode.INVALID_NETWORK_TOPOLOGY,
                ExportValidationSeverity.ERROR,
                "duct_network",
                network.network_id,
                f"Sink node {network.sink_node_id!r} is absent from the topology.",
            )
        segment_ids: set[str] = set()
        for segment in network.segments:
            add_unique(segment_ids, segment.segment_id, "duct_segment")
            if segment.start_node_id not in node_ids or segment.end_node_id not in node_ids:
                add(
                    ExportValidationCode.INVALID_NETWORK_TOPOLOGY,
                    ExportValidationSeverity.ERROR,
                    "duct_segment",
                    segment.segment_id,
                    "Segment endpoints must reference nodes in the same network.",
                )
            if segment.length_ft <= 0:
                add(
                    ExportValidationCode.INVALID_NETWORK_TOPOLOGY,
                    ExportValidationSeverity.ERROR,
                    "duct_segment",
                    segment.segment_id,
                    "Engineering segment length must be positive.",
                )
            for name, value in (
                ("airflow_cfm", segment.airflow_cfm),
                ("width_in", segment.width_in),
                ("height_in", segment.height_in),
            ):
                if value is not None and value < 0:
                    add(
                        ExportValidationCode.INVALID_NETWORK_TOPOLOGY,
                        ExportValidationSeverity.ERROR,
                        "duct_segment",
                        segment.segment_id,
                        f"{name} cannot be negative.",
                    )
            if segment.geometry_availability is not DataAvailability.AVAILABLE:
                add(
                    ExportValidationCode.MISSING_SPATIAL_NETWORK_GEOMETRY,
                    ExportValidationSeverity.WARNING,
                    "duct_segment",
                    segment.segment_id,
                    "P4 topology and engineering length do not establish a spatial CAD route.",
                )
        for room_id in network.mapped_room_ids:
            if room_id not in room_ids:
                add(
                    ExportValidationCode.INVALID_RELATIONSHIP_REFERENCE,
                    ExportValidationSeverity.ERROR,
                    "duct_network",
                    network.network_id,
                    f"Network maps to unknown canonical room {room_id!r}.",
                )
        if network.spatial_availability is NetworkSpatialAvailability.UNAVAILABLE:
            add(
                ExportValidationCode.MISSING_SPATIAL_NETWORK_GEOMETRY,
                ExportValidationSeverity.WARNING,
                "duct_network",
                network.network_id,
                "Network topology is present without verified spatial route geometry.",
            )
        elif network.spatial_availability is NetworkSpatialAvailability.PARTIAL:
            add(
                ExportValidationCode.MISSING_SPATIAL_NETWORK_GEOMETRY,
                ExportValidationSeverity.WARNING,
                "duct_network",
                network.network_id,
                "Only a subset of network segments has verified spatial geometry.",
            )
        if network.dependency_status not in _DEPENDENCY_STATUSES:
            add(
                ExportValidationCode.STALE_DEPENDENCY,
                ExportValidationSeverity.ERROR,
                "duct_network",
                network.network_id,
                f"Unknown dependency status {network.dependency_status!r}.",
            )
        elif network.dependency_status in {"STALE", "INVALID", "BLOCKED", "REVALIDATION_FAILED"}:
            add(
                ExportValidationCode.STALE_DEPENDENCY,
                ExportValidationSeverity.WARNING,
                "duct_network",
                network.network_id,
                f"Network dependency status is {network.dependency_status}.",
            )
        if network.dependency_status == "CURRENT" and (
            not network.input_fingerprint or not network.result_fingerprint
        ):
            add(
                ExportValidationCode.STALE_DEPENDENCY,
                ExportValidationSeverity.ERROR,
                "duct_network",
                network.network_id,
                "Current P4 network result lacks input or result fingerprint provenance.",
            )
        source_entry = source_networks.get(network.network_id)
        if isinstance(source_entry, Mapping):
            source_network = source_entry.get("network")
            raw_terminals = source_network.get("terminals", ()) if isinstance(
                source_network, Mapping
            ) else ()
            terminal_records = (
                raw_terminals if isinstance(raw_terminals, (list, tuple)) else ()
            )
            for terminal_record in terminal_records:
                if not isinstance(terminal_record, Mapping):
                    continue
                terminal_id = terminal_record.get("terminal_id")
                if not isinstance(terminal_id, str):
                    continue
                matching = [
                    terminal for terminal in snapshot.terminals
                    if terminal.network_id == network.network_id
                    and terminal.terminal_id == terminal_id
                ]
                if not matching:
                    add(
                        ExportValidationCode.INVALID_RELATIONSHIP_REFERENCE,
                        ExportValidationSeverity.ERROR,
                        "duct_terminal",
                        terminal_id,
                        f"P4 terminal in network {network.network_id!r} has no matching snapshot identity.",
                    )

    for allocation in source_allocations:
        if not isinstance(allocation, Mapping):
            add(
                ExportValidationCode.INVALID_NETWORK_TOPOLOGY,
                ExportValidationSeverity.ERROR,
                "airflow_allocation",
                None,
                "P4 airflow allocation is not a mapping.",
            )
            continue
        allocation_id = (
            f"{allocation.get('equipment_id')}:{allocation.get('project_room_id')}"
        )
        room_id = allocation.get("project_room_id")
        if not isinstance(room_id, str) or room_id not in room_ids:
            add(
                ExportValidationCode.INVALID_RELATIONSHIP_REFERENCE,
                ExportValidationSeverity.ERROR,
                "airflow_allocation",
                allocation_id,
                "Airflow allocation references an unknown canonical room.",
            )
        flow = allocation.get("allocated_airflow")
        if (
            isinstance(flow, bool)
            or not isinstance(flow, (int, float))
            or not math.isfinite(float(flow))
            or flow <= 0
        ):
            add(
                ExportValidationCode.INVALID_NETWORK_TOPOLOGY,
                ExportValidationSeverity.ERROR,
                "airflow_allocation",
                allocation_id,
                "Allocated airflow must be positive and finite.",
            )
        if not isinstance(allocation.get("airflow_unit"), str) or not allocation.get(
            "airflow_unit", ""
        ).strip():
            add(
                ExportValidationCode.INVALID_UNITS,
                ExportValidationSeverity.ERROR,
                "airflow_allocation",
                allocation_id,
                "Airflow allocation is missing its engineering unit.",
            )
        indoor_unit_id = allocation.get("indoor_unit_id")
        if indoor_unit_id is not None and (
            not isinstance(indoor_unit_id, str)
            or indoor_unit_id not in equipment_ids
        ):
            add(
                ExportValidationCode.INVALID_RELATIONSHIP_REFERENCE,
                ExportValidationSeverity.ERROR,
                "airflow_allocation",
                allocation_id,
                "Airflow allocation references an unknown indoor-unit identity.",
            )
        status = allocation.get("allocation_status", "valid")
        if status != "valid":
            add(
                ExportValidationCode.STALE_DEPENDENCY,
                ExportValidationSeverity.WARNING,
                "airflow_allocation",
                allocation_id,
                f"Airflow allocation status is {status!r}.",
            )

    for relationship in snapshot.relationships:
        add_unique(relationship_ids, relationship.relationship_id, "relationship")
        status = relationship.status.casefold()
        if status not in _RELATION_STATUSES:
            add(
                ExportValidationCode.INVALID_RELATIONSHIP_STATUS,
                ExportValidationSeverity.ERROR,
                "relationship",
                relationship.relationship_id,
                f"Unsupported relationship status {relationship.status!r}.",
            )
        elif status == "stale":
            add(
                ExportValidationCode.STALE_DEPENDENCY,
                ExportValidationSeverity.WARNING,
                "relationship",
                relationship.relationship_id,
                "; ".join(relationship.stale_reasons) or "Relationship is stale.",
            )
        elif status in {"unresolved", "ambiguous"}:
            add(
                ExportValidationCode.INVALID_RELATIONSHIP_REFERENCE,
                ExportValidationSeverity.WARNING,
                "relationship",
                relationship.relationship_id,
                f"Relationship status is {status}.",
            )
        elif status == "invalid":
            add(
                ExportValidationCode.INVALID_RELATIONSHIP_STATUS,
                ExportValidationSeverity.ERROR,
                "relationship",
                relationship.relationship_id,
                "Relationship is explicitly marked invalid.",
            )
        if (
            relationship.room_id in room_geometry_revisions
            and relationship.room_geometry_revision is not None
            and relationship.room_geometry_revision
            != room_geometry_revisions[relationship.room_id]
        ):
            add(
                ExportValidationCode.STALE_DEPENDENCY,
                (
                    ExportValidationSeverity.ERROR
                    if status == "resolved"
                    else ExportValidationSeverity.WARNING
                ),
                "relationship",
                relationship.relationship_id,
                "Relationship room geometry revision does not match the canonical room.",
            )
        if relationship.relationship_type not in _RELATION_TYPES:
            add(
                ExportValidationCode.INVALID_RELATIONSHIP_REFERENCE,
                ExportValidationSeverity.ERROR,
                "relationship",
                relationship.relationship_id,
                f"Unsupported relationship type {relationship.relationship_type!r}.",
            )
            continue
        endpoint_errors: list[str] = []
        if relationship.room_id is not None and relationship.room_id not in room_ids:
            endpoint_errors.append(f"room {relationship.room_id!r}")
        if (
            relationship.indoor_unit_id is not None
            and relationship.indoor_unit_id not in equipment_ids
        ):
            endpoint_errors.append(f"indoor unit {relationship.indoor_unit_id!r}")
        if (
            relationship.component_id is not None
            and relationship.component_id not in outdoor_ids
        ):
            endpoint_errors.append(f"component {relationship.component_id!r}")
        if relationship.network_id is not None and relationship.network_id not in network_by_id:
            endpoint_errors.append(f"network {relationship.network_id!r}")
        if (
            relationship.air_terminal_id is not None
            and relationship.air_terminal_id not in terminal_ids
        ):
            endpoint_errors.append(f"air terminal {relationship.air_terminal_id!r}")
        if relationship.node_id is not None:
            candidates = (
                network_by_id[relationship.network_id].nodes
                if relationship.network_id in network_by_id
                else tuple(node for network in snapshot.networks for node in network.nodes)
            )
            if not any(node.node_id == relationship.node_id for node in candidates):
                endpoint_errors.append(f"node {relationship.node_id!r}")
        if relationship.segment_ids and relationship.network_id in network_by_id:
            network_segment_ids = {
                segment.segment_id
                for segment in network_by_id[relationship.network_id].segments
            }
            if any(segment_id not in network_segment_ids for segment_id in relationship.segment_ids):
                endpoint_errors.append("one or more duct segments")
        elif relationship.segment_ids:
            endpoint_errors.append("network-scoped duct segments")
        missing_endpoint = {
            "room_indoor_unit": (
                relationship.room_id is None or relationship.indoor_unit_id is None
            ),
            "outdoor_indoor_unit": (
                relationship.component_id is None or relationship.indoor_unit_id is None
            ),
            "room_terminal": (
                relationship.room_id is None
                or relationship.terminal_id is None
                or relationship.air_terminal_id is None
            ),
            "terminal_network": (
                relationship.terminal_id is None
                or relationship.network_id is None
                or relationship.node_id is None
            ),
            "cad_segment_network": (
                relationship.network_id is None
                or not relationship.segment_ids
                or relationship.cad_handle is None
            ),
            "room_network": relationship.room_id is None or relationship.network_id is None,
            "cad_entity_assignment": (
                relationship.node_id is None or relationship.cad_handle is None
            ),
        }[relationship.relationship_type]
        if missing_endpoint:
            endpoint_errors.append("required relationship endpoints")
        if endpoint_errors:
            severity = (
                ExportValidationSeverity.ERROR
                if status in {"resolved", "invalid"}
                else ExportValidationSeverity.WARNING
            )
            add(
                ExportValidationCode.INVALID_RELATIONSHIP_REFERENCE,
                severity,
                "relationship",
                relationship.relationship_id,
                "Invalid or missing endpoints: " + ", ".join(sorted(set(endpoint_errors))),
            )
        source_metadata = relationship.metadata.get("source_metadata")
        if isinstance(source_metadata, Mapping):
            source_import_fingerprint = source_metadata.get("cad_import_fingerprint")
            if (
                source_import_fingerprint is not None
                and source_import_fingerprint != relationship.import_fingerprint
            ):
                add(
                    ExportValidationCode.INVALID_RELATIONSHIP_REFERENCE,
                    (
                        ExportValidationSeverity.ERROR
                        if status == "resolved"
                        else ExportValidationSeverity.WARNING
                    ),
                    "relationship",
                    relationship.relationship_id,
                    "Relationship import fingerprint conflicts with its source metadata.",
                )
        if relationship.cad_handle is not None:
            drawing_id = (
                source_metadata.get("cad_drawing_id")
                if isinstance(source_metadata, Mapping)
                else None
            )
            session_id = (
                source_metadata.get("cad_session_id")
                if isinstance(source_metadata, Mapping)
                else None
            )
            drawing_revision = (
                source_metadata.get("cad_revision")
                if isinstance(source_metadata, Mapping)
                else None
            )
            if not any(
                isinstance(drawing_id, str)
                and bool(drawing_id.strip())
                and ref.cad_handle == relationship.cad_handle
                and ref.drawing_id == drawing_id
                and ref.drawing_session_id == session_id
                and ref.drawing_revision == drawing_revision
                and ref.import_fingerprint == relationship.import_fingerprint
                for ref in snapshot.cad_references
            ):
                add(
                    ExportValidationCode.MISSING_CAD_CONTEXT,
                    ExportValidationSeverity.WARNING,
                    "relationship",
                    relationship.relationship_id,
                    "CAD handle has no verified geometry reference in the snapshot.",
                )

    for ref in snapshot.cad_references:
        key = (ref.drawing_id, ref.cad_handle)
        if key in cad_ref_keys:
            add(
                ExportValidationCode.DUPLICATE_IDENTITY,
                ExportValidationSeverity.ERROR,
                "cad_entity",
                ref.cad_handle,
                "Duplicate CAD handle within one drawing scope.",
            )
        cad_ref_keys.add(key)
        if ref.availability is not DataAvailability.AVAILABLE:
            add(
                ExportValidationCode.UNSUPPORTED_GEOMETRY,
                ExportValidationSeverity.WARNING,
                "cad_entity",
                ref.cad_handle,
                "CAD source geometry is explicitly unavailable.",
            )
            continue
        if any(value != 0.0 for value in ref.bulges) and (
            ref.drawing_revision is None and ref.import_fingerprint is None
        ):
            add(
                ExportValidationCode.UNSUPPORTED_GEOMETRY,
                ExportValidationSeverity.WARNING,
                "cad_entity",
                ref.cad_handle,
                (
                    "CAD polyline bulges are not covered by the P2 signature and have no "
                    "verified drawing revision or fingerprint."
                ),
            )
        if ref.drawing_id is None:
            add(
                ExportValidationCode.MISSING_CAD_CONTEXT,
                ExportValidationSeverity.ERROR,
                "cad_entity",
                ref.cad_handle,
                "Available CAD geometry has no explicit drawing identity.",
            )
        units = ref.source_units.casefold().strip()
        unit = _METRE_UNITS.get(units)
        if unit is None or ref.source_to_m_scale is None:
            add(
                ExportValidationCode.INVALID_CAD_CONVERSION,
                ExportValidationSeverity.ERROR,
                "cad_entity",
                ref.cad_handle,
                "Available CAD geometry lacks a verified source-to-metre conversion.",
            )
        elif not math.isclose(
            ref.source_to_m_scale,
            unit[0],
            rel_tol=1e-9,
            abs_tol=1e-12,
        ):
            add(
                ExportValidationCode.INVALID_CAD_CONVERSION,
                ExportValidationSeverity.ERROR,
                "cad_entity",
                ref.cad_handle,
                "CAD source-to-metre scale does not match its declared source units.",
            )
        if any(
            not all(math.isfinite(value) for value in point)
            for point in ref.points_m
        ):
            add(
                ExportValidationCode.INVALID_COORDINATES,
                ExportValidationSeverity.ERROR,
                "cad_entity",
                ref.cad_handle,
                "CAD geometry contains non-finite coordinates.",
            )
            continue
        if not _cad_geometry_supported(ref):
            add(
                ExportValidationCode.UNSUPPORTED_GEOMETRY,
                ExportValidationSeverity.WARNING,
                "cad_entity",
                ref.cad_handle,
                f"CAD entity kind {ref.entity_kind!r} is not supported by the project geometry writer.",
            )
        if any(
            len(point) > 2 and any(not math.isclose(value, 0.0, abs_tol=1e-12) for value in point[2:])
            for point in ref.points_m
        ):
            add(
                ExportValidationCode.UNSUPPORTED_GEOMETRY,
                ExportValidationSeverity.WARNING,
                "cad_entity",
                ref.cad_handle,
                "3D CAD geometry cannot be projected into the 2D project export.",
            )

    for unsupported in snapshot.unsupported_items:
        severity = ExportValidationSeverity.WARNING
        if unsupported.availability is DataAvailability.AVAILABLE:
            severity = ExportValidationSeverity.ERROR
        add(
            ExportValidationCode.UNSUPPORTED_EXPORT_METADATA,
            severity,
            unsupported.entity_type,
            unsupported.entity_id,
            f"{unsupported.field_name}: {unsupported.reason}",
        )

    if snapshot.dependency_status not in _DEPENDENCY_STATUSES:
        add(
            ExportValidationCode.STALE_DEPENDENCY,
            ExportValidationSeverity.ERROR,
            "project",
            snapshot.project_key,
            f"Unknown project dependency status {snapshot.dependency_status!r}.",
        )
    elif snapshot.dependency_status in {"STALE", "INVALID", "BLOCKED", "REVALIDATION_FAILED"}:
        add(
            ExportValidationCode.STALE_DEPENDENCY,
            ExportValidationSeverity.WARNING,
            "project",
            snapshot.project_key,
            f"Project dependency status is {snapshot.dependency_status}.",
        )

    if snapshot.networks and not any(
        network.spatial_availability is not NetworkSpatialAvailability.UNAVAILABLE
        for network in snapshot.networks
    ):
        add(
            ExportValidationCode.MISSING_SPATIAL_NETWORK_GEOMETRY,
            ExportValidationSeverity.WARNING,
            "duct_network",
            None,
            "Persisted P4 topology does not provide any verified spatial duct route.",
        )

    findings.sort(key=lambda item: (
        item.severity.value,
        item.code.value,
        item.entity_type,
        item.entity_id or "",
        item.message,
    ))
    return tuple(findings)


__all__ = ["validate_project_cad_export_snapshot"]
