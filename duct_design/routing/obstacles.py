"""Explicit CAD-layer to routing-obstacle conversion.

Only closed, straight-edged polylines on caller-approved obstacle layers are
accepted. The converter never guesses that an arbitrary CAD entity is a wall,
beam, fire zone, or service obstruction.
"""
from __future__ import annotations

from collections.abc import Mapping
from math import isfinite
from typing import Iterable

from shapely.geometry import Polygon

from duct_design.routing.spatial_router import RouteObstacle
from integration.project_cad_export import ProjectCadExportSnapshot


def route_obstacles_from_snapshot(
    snapshot: ProjectCadExportSnapshot,
    *,
    obstacle_layers: Iterable[str],
) -> tuple[RouteObstacle, ...]:
    """Convert explicitly classified closed CAD polylines into metre obstacles.

    CAD source geometry is already expressed in the import's target units; it is
    scaled using the verified target_to_m_scale captured in the project snapshot.
    Bulged polylines are rejected because arc tessellation would otherwise
    introduce an undocumented clearance approximation.
    """
    if not isinstance(snapshot, ProjectCadExportSnapshot):
        raise TypeError("snapshot must be a ProjectCadExportSnapshot.")
    layers = frozenset(obstacle_layers)
    if not layers or any(not isinstance(item, str) or not item.strip() for item in layers):
        raise ValueError("At least one non-empty, explicitly approved obstacle layer is required.")
    drawings = snapshot.metadata.get("cad_source_entities", {})
    if not isinstance(drawings, Mapping):
        raise ValueError("Snapshot does not contain structured CAD source entities.")
    if len(drawings) != 1:
        raise ValueError(
            "Obstacle extraction requires exactly one aligned CAD drawing; "
            "multi-drawing coordinate registration is not supported."
        )
    obstacles: list[RouteObstacle] = []
    seen: set[str] = set()
    for drawing_id, drawing in sorted(drawings.items()):
        if not isinstance(drawing, Mapping):
            raise ValueError(f"CAD drawing {drawing_id!r} metadata is invalid.")
        scale = drawing.get("target_to_m_scale")
        if (
            isinstance(scale, bool) or not isinstance(scale, (int, float))
            or not isfinite(scale) or scale <= 0
        ):
            raise ValueError(
                f"CAD drawing {drawing_id!r} has no verified positive target-to-metre scale."
            )
        entities = drawing.get("entities", ())
        for entity in entities:
            if not isinstance(entity, Mapping) or entity.get("layer") not in layers:
                continue
            handle = entity.get("handle")
            entity_id = f"{drawing_id}:{handle}"
            if not isinstance(handle, str) or not handle or entity_id in seen:
                raise ValueError("Obstacle CAD entity identities must be non-empty and unique.")
            seen.add(entity_id)
            if entity.get("kind") not in {"LWPOLYLINE", "POLYLINE"} or not entity.get("closed"):
                raise ValueError(
                    f"Obstacle {entity_id!r} must be a closed LWPOLYLINE/POLYLINE."
                )
            if any(abs(float(value)) > 1e-12 for value in entity.get("bulges", ())):
                raise ValueError(
                    f"Obstacle {entity_id!r} contains bulges; curved obstacle conversion is unsupported."
                )
            raw = entity.get("geometry", ())
            if len(raw) < 4:
                raise ValueError(f"Obstacle {entity_id!r} needs at least four ring vertices.")
            ring = tuple(
                (float(point[0]) * scale, float(point[1]) * scale)
                for point in raw
            )
            if not all(isfinite(value) for point in ring for value in point):
                raise ValueError(f"Obstacle {entity_id!r} contains non-finite coordinates.")
            polygon = Polygon(ring)
            if polygon.is_empty or not polygon.is_valid or polygon.area <= 0:
                raise ValueError(f"Obstacle {entity_id!r} is not a valid polygon.")
            obstacles.append(RouteObstacle(entity_id, ring))
    if not obstacles:
        raise ValueError(
            "No obstacle geometry was found on the approved CAD layers; refusing an unbounded route search."
        )
    return tuple(obstacles)


__all__ = ["route_obstacles_from_snapshot"]
