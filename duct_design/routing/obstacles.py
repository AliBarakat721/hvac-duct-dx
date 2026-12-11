"""Explicit CAD-layer to routing-obstacle conversion.

Only closed, straight-edged polylines on caller-approved obstacle layers are
accepted. Drawing coordinates are transformed into one explicitly registered
project frame; the converter never infers drawing alignment or obstacle meaning.
"""
from __future__ import annotations

from collections.abc import Mapping
from math import isfinite
from typing import Iterable

from shapely.geometry import Polygon

from duct_design.routing.spatial_router import RouteObstacle
from integration.project_cad_export import ProjectCadExportSnapshot


Affine2D = tuple[float, float, float, float, float, float]


def _validated_transform(value: object, drawing_id: str) -> Affine2D:
    if not isinstance(value, (tuple, list)) or len(value) != 6:
        raise ValueError(
            f"Drawing {drawing_id!r} needs an explicit six-value affine registration "
            "(a, b, c, d, tx, ty)."
        )
    if any(
        isinstance(item, bool) or not isinstance(item, (int, float)) or not isfinite(item)
        for item in value
    ):
        raise ValueError(f"Drawing {drawing_id!r} registration values must be finite numbers.")
    a, b, c, d, tx, ty = (float(item) for item in value)
    if abs(a * d - b * c) <= 1e-12:
        raise ValueError(f"Drawing {drawing_id!r} registration transform is singular.")
    return a, b, c, d, tx, ty


def route_obstacles_from_snapshot(
    snapshot: ProjectCadExportSnapshot,
    *,
    obstacle_layers: Iterable[str],
    drawing_transforms: Mapping[str, Affine2D] | None = None,
) -> tuple[RouteObstacle, ...]:
    """Convert approved CAD polylines into obstacles in a common metre frame.

    Each source drawing is first converted to metres using its verified scale,
    then transformed by the affine mapping:
    x' = a*x + c*y + tx; y' = b*x + d*y + ty.

    A single drawing without a supplied transform uses identity. Multiple
    drawings require one explicit transform per drawing. No alignment is
    inferred from filenames, extents, or matching geometry. Bulged polylines
    remain rejected rather than being silently tessellated.
    """
    if not isinstance(snapshot, ProjectCadExportSnapshot):
        raise TypeError("snapshot must be a ProjectCadExportSnapshot.")
    layers = frozenset(obstacle_layers)
    if not layers or any(not isinstance(item, str) or not item.strip() for item in layers):
        raise ValueError("At least one non-empty, explicitly approved obstacle layer is required.")
    drawings = snapshot.metadata.get("cad_source_entities", {})
    if not isinstance(drawings, Mapping) or not drawings:
        raise ValueError("Snapshot does not contain structured CAD source entities.")

    drawing_ids = {str(item) for item in drawings}
    if drawing_transforms is None:
        drawing_transforms = snapshot.metadata.get("cad_drawing_transforms")
    if drawing_transforms is None:
        if len(drawings) != 1:
            raise ValueError(
                "Multiple CAD drawings require explicit registration transforms into one project frame."
            )
        transforms = {next(iter(drawing_ids)): (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)}
    else:
        if not isinstance(drawing_transforms, Mapping):
            raise TypeError("drawing_transforms must be a mapping of drawing IDs to affine transforms.")
        supplied_ids = set(drawing_transforms)
        if supplied_ids != drawing_ids:
            missing = sorted(drawing_ids - supplied_ids)
            unknown = sorted(supplied_ids - drawing_ids)
            raise ValueError(
                f"Drawing registration coverage mismatch; missing={missing}, unknown={unknown}."
            )
        transforms = {
            drawing_id: _validated_transform(drawing_transforms[drawing_id], drawing_id)
            for drawing_id in drawing_ids
        }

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
        a, b, c, d, tx, ty = transforms[str(drawing_id)]
        entities = drawing.get("entities", ())
        if not isinstance(entities, (tuple, list)):
            raise ValueError(f"CAD drawing {drawing_id!r} entities must be a sequence.")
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
            bulges = entity.get("bulges", ())
            if not isinstance(bulges, (tuple, list)) or any(
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not isfinite(value)
                or abs(value) > 1e-12
                for value in bulges
            ):
                raise ValueError(
                    f"Obstacle {entity_id!r} contains invalid or curved bulges; "
                    "curved obstacle conversion is unsupported."
                )
            raw = entity.get("geometry", ())
            if not isinstance(raw, (tuple, list)) or len(raw) < 4:
                raise ValueError(f"Obstacle {entity_id!r} needs at least four ring vertices.")
            ring_points: list[tuple[float, float]] = []
            for point in raw:
                if (
                    not isinstance(point, (tuple, list))
                    or len(point) < 2
                    or any(
                        isinstance(value, bool)
                        or not isinstance(value, (int, float))
                        or not isfinite(value)
                        for value in point[:2]
                    )
                ):
                    raise ValueError(f"Obstacle {entity_id!r} contains invalid coordinates.")
                x, y = float(point[0]) * scale, float(point[1]) * scale
                ring_points.append((a * x + c * y + tx, b * x + d * y + ty))
            ring = tuple(ring_points)
            if not all(isfinite(value) for point in ring for value in point):
                raise ValueError(f"Obstacle {entity_id!r} registration produced non-finite coordinates.")
            polygon = Polygon(ring)
            if polygon.is_empty or not polygon.is_valid or polygon.area <= 0:
                raise ValueError(f"Obstacle {entity_id!r} is not a valid polygon after registration.")
            obstacles.append(RouteObstacle(entity_id, ring))
    if not obstacles:
        raise ValueError(
            "No obstacle geometry was found on the approved CAD layers; refusing an unbounded route search."
        )
    return tuple(obstacles)


__all__ = ["Affine2D", "route_obstacles_from_snapshot"]
