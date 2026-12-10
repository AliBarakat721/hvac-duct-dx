"""Convert validated P6 duct centerlines into traceable CAD geometry primitives."""
from __future__ import annotations

from math import hypot, isfinite

from integration.project_cad_geometry import (
    GeneratedCadGeometry, GeometrySourceReference, ProjectCadGeometry,
)
from duct_design.routing.project_adapter import ProjectRoutingResult

SUPPLY_DUCT_LAYER = "HVAC_DUCT_SUPPLY"
RETURN_DUCT_LAYER = "HVAC_DUCT_RETURN"


def _is_finite_number(value: object) -> bool:
    """Accept real int/float values only; bool is not a geometric number."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return isfinite(value)
    except OverflowError:
        return False


def _validate_routing_result(result: ProjectRoutingResult) -> None:
    if not result.networks:
        raise ValueError("Routing result contains no networks.")
    network_ids: set[str] = set()
    segment_ids: set[str] = set()
    for network in result.networks:
        if not isinstance(network.network_id, str) or not network.network_id.strip():
            raise ValueError("Every routed network must have a non-empty ID.")
        if network.network_id in network_ids:
            raise ValueError(f"Duplicate network ID: {network.network_id!r}.")
        network_ids.add(network.network_id)
        if network.network_type not in {"SUPPLY", "RETURN"}:
            raise ValueError(f"Network {network.network_id!r} has unsupported type.")
        if network.diagnostics:
            raise ValueError(f"Network {network.network_id!r} contains routing diagnostics.")
        if not network.routes:
            raise ValueError(f"Network {network.network_id!r} has no routed segments.")
        local_ids: set[str] = set()
        for route in network.routes:
            sid = route.segment_id
            if not isinstance(sid, str) or not sid.strip():
                raise ValueError("Every routed segment must have a non-empty ID.")
            if sid in local_ids or sid in segment_ids:
                raise ValueError(f"Duplicate routed segment ID: {sid!r}.")
            local_ids.add(sid)
            segment_ids.add(sid)
            if not isinstance(route.points_m, tuple) or len(route.points_m) < 2:
                raise ValueError(f"Segment {sid!r} has incomplete centerline geometry.")
            points: list[tuple[float, float]] = []
            for point in route.points_m:
                if not isinstance(point, (tuple, list)) or len(point) != 2:
                    raise ValueError(f"Segment {sid!r} contains an invalid coordinate.")
                x, y = point
                if not _is_finite_number(x) or not _is_finite_number(y):
                    raise ValueError(f"Segment {sid!r} coordinates must be finite numbers.")
                points.append((float(x), float(y)))
            edges = [hypot(b[0]-a[0], b[1]-a[1]) for a, b in zip(points, points[1:])]
            if any(length <= 0 for length in edges):
                raise ValueError(f"Segment {sid!r} contains a zero-length edge.")
            measured = sum(edges)
            if (not _is_finite_number(route.centerline_length_m)
                or route.centerline_length_m <= 0
                or abs(measured-route.centerline_length_m) > max(1e-8, measured*1e-8)):
                raise ValueError(f"Segment {sid!r} has invalid or inconsistent length.")
            if (not _is_finite_number(route.required_width_m)
                or route.required_width_m <= 0):
                raise ValueError(f"Segment {sid!r} has invalid required width.")
            if (isinstance(route.bend_count, bool)
                or not isinstance(route.bend_count, int) or route.bend_count < 0):
                raise ValueError(f"Segment {sid!r} has an invalid bend count.")

        manifest = network.expected_source_segment_ids
        if not isinstance(manifest, tuple) or not manifest:
            raise ValueError(
                f"Network {network.network_id!r} has no independent P4 source-segment manifest."
            )
        if any(not isinstance(item, str) or not item.strip() for item in manifest):
            raise ValueError(f"Network {network.network_id!r} has invalid manifest IDs.")
        if len(set(manifest)) != len(manifest):
            raise ValueError(f"Network {network.network_id!r} has duplicate manifest IDs.")
        if local_ids != set(manifest):
            missing = sorted(set(manifest) - local_ids)
            unexpected = sorted(local_ids - set(manifest))
            raise ValueError(
                f"Network {network.network_id!r} source coverage mismatch; "
                f"missing={missing!r}, unexpected={unexpected!r}."
            )


def build_routed_duct_geometry(result: ProjectRoutingResult) -> ProjectCadGeometry:
    """Create DXF-ready centerline polylines; fittings/fabrication geometry are not implied."""
    if not isinstance(result, ProjectRoutingResult):
        raise TypeError("result must be a ProjectRoutingResult.")
    _validate_routing_result(result)
    entities: list[GeneratedCadGeometry] = []
    for network in result.networks:
        layer = SUPPLY_DUCT_LAYER if network.network_type == "SUPPLY" else RETURN_DUCT_LAYER
        for route in network.routes:
            entities.append(GeneratedCadGeometry(
                key=("duct_route", network.network_id, route.segment_id),
                geometry_kind="LWPOLYLINE",
                layer=layer,
                points_m=route.points_m,
                sources=(
                    GeometrySourceReference("duct_segment", route.segment_id,
                        f"generated_{network.network_type.casefold()}_centerline"),
                    GeometrySourceReference("duct_network", network.network_id,
                        "generated_spatial_route"),
                ),
            ))
    return ProjectCadGeometry(
        project_key=None, units="meters", entities=tuple(entities),
        unavailable=(), findings=(),
    )


def merge_routed_duct_geometry(
    base: ProjectCadGeometry, routed: ProjectCadGeometry,
) -> ProjectCadGeometry:
    """Merge P6 centerlines into an existing verified project CAD geometry set."""
    if not isinstance(base, ProjectCadGeometry) or not isinstance(routed, ProjectCadGeometry):
        raise TypeError("base and routed must be ProjectCadGeometry instances.")
    if base.units != routed.units or base.units != "meters":
        raise ValueError("Project CAD geometry units must both be metres.")
    keys = {entity.key for entity in base.entities}
    duplicates = keys.intersection(entity.key for entity in routed.entities)
    if duplicates:
        raise ValueError(f"Routed geometry keys already exist: {sorted(duplicates)!r}.")
    return ProjectCadGeometry(
        project_key=base.project_key, units="meters",
        entities=(*base.entities, *routed.entities),
        unavailable=(*base.unavailable, *routed.unavailable),
        findings=(*base.findings, *routed.findings),
    )


__all__ = [
    "RETURN_DUCT_LAYER", "SUPPLY_DUCT_LAYER",
    "build_routed_duct_geometry", "merge_routed_duct_geometry",
]
