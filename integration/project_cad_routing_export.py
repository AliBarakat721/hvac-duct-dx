"""Convert generated P6 duct centerlines into traceable CAD geometry primitives."""
from __future__ import annotations

from integration.project_cad_geometry import (
    GeneratedCadGeometry,
    GeometrySourceReference,
    ProjectCadGeometry,
)
from duct_design.routing.project_adapter import ProjectRoutingResult


SUPPLY_DUCT_LAYER = "HVAC_DUCT_SUPPLY"
RETURN_DUCT_LAYER = "HVAC_DUCT_RETURN"


def build_routed_duct_geometry(result: ProjectRoutingResult) -> ProjectCadGeometry:
    """Create DXF-ready centerline polylines; fitting solids/width outlines are not implied."""
    if not isinstance(result, ProjectRoutingResult):
        raise TypeError("result must be a ProjectRoutingResult.")
    if not result.networks or not result.is_complete:
        raise ValueError("Only a complete, diagnostic-free routing result can be exported.")

    entities: list[GeneratedCadGeometry] = []
    for network in result.networks:
        layer = (
            SUPPLY_DUCT_LAYER if network.network_type == "SUPPLY"
            else RETURN_DUCT_LAYER
        )
        for route in network.routes:
            entities.append(GeneratedCadGeometry(
                key=("duct_route", network.network_id, route.segment_id),
                geometry_kind="LWPOLYLINE",
                layer=layer,
                points_m=route.points_m,
                sources=(
                    GeometrySourceReference(
                        "duct_segment",
                        route.segment_id,
                        f"generated_{network.network_type.casefold()}_centerline",
                    ),
                    GeometrySourceReference(
                        "duct_network",
                        network.network_id,
                        "generated_spatial_route",
                    ),
                ),
            ))
    return ProjectCadGeometry(
        project_key=None,
        units="meters",
        entities=tuple(entities),
        unavailable=(),
        findings=(),
    )


def merge_routed_duct_geometry(
    base: ProjectCadGeometry,
    routed: ProjectCadGeometry,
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
        project_key=base.project_key,
        units="meters",
        entities=(*base.entities, *routed.entities),
        unavailable=(*base.unavailable, *routed.unavailable),
        findings=(*base.findings, *routed.findings),
    )


__all__ = [
    "RETURN_DUCT_LAYER",
    "SUPPLY_DUCT_LAYER",
    "build_routed_duct_geometry",
    "merge_routed_duct_geometry",
]
