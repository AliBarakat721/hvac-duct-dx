"""Build explicit, user-confirmed spatial anchors from the CAD page mapping."""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any

from integration.project_cad_export import VerifiedSpatialPlacement


def build_explicit_cad_mapping_placements(
    *,
    mapping: Mapping[str, Any],
    target_to_m_scale: float,
    system_id: str,
    mapped_room_ids: Iterable[str],
    relationships: Iterable[object],
) -> tuple[VerifiedSpatialPlacement, ...]:
    """Convert source/sink and terminal mapping coordinates into metre placements.

    Coordinates are accepted only from the explicit CAD mapping after the user
    has built the P4 network. Canonical indoor-unit and air-terminal identities
    must be uniquely resolved through project relationships.
    """
    if not isinstance(mapping, Mapping):
        raise TypeError("mapping must be a mapping.")
    if (
        isinstance(target_to_m_scale, bool)
        or not isinstance(target_to_m_scale, (int, float))
        or not math.isfinite(target_to_m_scale)
        or target_to_m_scale <= 0
    ):
        raise ValueError("target_to_m_scale must be finite and positive.")
    if not isinstance(system_id, str) or not system_id.strip():
        raise ValueError("system_id must be non-empty.")
    room_ids = {str(item) for item in mapped_room_ids if str(item)}
    relationship_rows = tuple(relationships)

    def relation_value(relation: object, name: str) -> str | None:
        value = getattr(relation, name, None)
        value = getattr(value, "value", value)
        return value if isinstance(value, str) else None

    def to_metres_xy(raw_coordinate: object, label: str) -> tuple[float, float]:
        if (
            not isinstance(raw_coordinate, (list, tuple))
            or len(raw_coordinate) != 2
            or any(
                isinstance(value, bool) or not isinstance(value, (int, float))
                for value in raw_coordinate
            )
        ):
            raise ValueError(f"{label} must contain two numeric coordinates.")
        coordinates = tuple(float(value) * target_to_m_scale for value in raw_coordinate)
        if not all(math.isfinite(value) for value in coordinates):
            raise ValueError(f"{label} must contain finite coordinates.")
        return coordinates

    root_xy = to_metres_xy(
        mapping.get("source_or_sink_coordinate"),
        "The active CAD source/sink coordinate",
    )
    source_relationships = [
        rel for rel in relationship_rows
        if relation_value(rel, "relationship_type") == "room_indoor_unit"
        and relation_value(rel, "status") == "resolved"
        and getattr(rel, "system_id", None) == system_id
        and getattr(rel, "room_id", None) in room_ids
    ]
    indoor_ids = {
        getattr(rel, "indoor_unit_id", None)
        for rel in source_relationships
        if getattr(rel, "indoor_unit_id", None)
    }
    if len(indoor_ids) != 1:
        raise ValueError(
            "The active CAD network needs one uniquely resolved indoor-unit relationship "
            "before its source/sink coordinate can be used."
        )

    placements = [
        VerifiedSpatialPlacement(
            entity_type="indoor_unit",
            entity_id=next(iter(indoor_ids)),
            system_id=system_id,
            x_m=root_xy[0],
            y_m=root_xy[1],
            anchor="duct_connection",
            source="explicit_cad_network_mapping",
        )
    ]
    terminal_mappings = mapping.get("terminal_mappings", ())
    if not isinstance(terminal_mappings, (list, tuple)) or not terminal_mappings:
        raise ValueError("Active CAD terminal_mappings must be a non-empty array.")
    seen_terminal_ids: set[str] = set()
    for terminal_mapping in terminal_mappings:
        if not isinstance(terminal_mapping, Mapping):
            raise ValueError("Active CAD terminal mapping rows must be objects.")
        terminal_id = terminal_mapping.get("terminal_id")
        room_id = terminal_mapping.get("room_id")
        if not isinstance(terminal_id, str) or not terminal_id:
            raise ValueError("A CAD terminal mapping needs an exact terminal ID.")
        if not isinstance(room_id, str) or not room_id or room_id not in room_ids:
            raise ValueError("A CAD terminal mapping needs a canonical room ID in the mapped network rooms.")
        if terminal_id in seen_terminal_ids:
            raise ValueError(f"CAD terminal {terminal_id!r} is mapped more than once.")
        seen_terminal_ids.add(terminal_id)
        terminal_xy = to_metres_xy(
            terminal_mapping.get("node_coordinate"),
            f"CAD terminal {terminal_id!r} coordinate",
        )
        terminal_relationships = [
            rel for rel in relationship_rows
            if relation_value(rel, "relationship_type") == "room_terminal"
            and relation_value(rel, "status") == "resolved"
            and getattr(rel, "system_id", None) == system_id
            and getattr(rel, "room_id", None) == room_id
            and getattr(rel, "terminal_id", None) == terminal_id
            and getattr(rel, "air_terminal_id", None)
        ]
        air_terminal_ids = {
            getattr(rel, "air_terminal_id", None)
            for rel in terminal_relationships
            if getattr(rel, "air_terminal_id", None)
        }
        if len(air_terminal_ids) != 1:
            raise ValueError(
                f"CAD terminal {terminal_id!r} has no unique resolved ROOM_TERMINAL identity."
            )
        placements.append(VerifiedSpatialPlacement(
            entity_type="air_terminal",
            entity_id=next(iter(air_terminal_ids)),
            system_id=system_id,
            room_id=room_id,
            x_m=terminal_xy[0],
            y_m=terminal_xy[1],
            anchor="node_coordinate",
            source="explicit_cad_network_mapping",
        ))
    return tuple(placements)


__all__ = ["build_explicit_cad_mapping_placements"]
