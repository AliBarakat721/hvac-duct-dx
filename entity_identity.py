"""Stable identity helpers for persisted HVAC entities."""
from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence


_INDOOR_UNIT_NAMESPACE = uuid.UUID("4d6d4b2e-9d3d-4dc4-9a95-0b06d93f6d44")


def new_entity_id() -> str:
    """Return a new opaque ID for an entity created in the current project."""
    return uuid.uuid4().hex


def legacy_indoor_unit_id(
    room: Mapping[str, object],
    item: Mapping[str, object],
    occurrence: int = 0,
) -> str:
    """Derive a repeatable ID for an old placement that had no persisted ID.

    The legacy payload has no identity to recover. Using the room identity and
    placement values keeps migration idempotent and independent of list order
    for distinct placements. ``occurrence`` only disambiguates byte-identical
    legacy records, which are otherwise indistinguishable.
    """
    room_key = str(
        room.get("canonical_room_id")
        or room.get("project_room_id")
        or room.get("name")
        or "room"
    ).strip()
    values = (
        room_key,
        str(item.get("x_m", "")),
        str(item.get("y_m", "")),
        str(item.get("rotation_deg", 0.0)),
        str(occurrence),
    )
    return uuid.uuid5(_INDOOR_UNIT_NAMESPACE, "|".join(values)).hex


def ensure_indoor_unit_ids(room: Mapping[str, object]) -> dict:
    """Return a detached room payload with stable IDs for all Indoor Units."""
    result = dict(room)
    raw = result.get("indoor_units", [])
    if not isinstance(raw, list):
        return result

    # Count identical legacy placements so their generated IDs are deterministic.
    seen_signatures: dict[tuple[str, str, str], int] = {}
    units: list[dict] = []
    for raw_item in raw:
        item = dict(raw_item) if isinstance(raw_item, Mapping) else raw_item
        if not isinstance(item, dict):
            units.append(item)
            continue
        existing = item.get("indoor_unit_id") or item.get("id")
        if existing is None or not str(existing).strip():
            signature = (
                str(item.get("x_m", "")),
                str(item.get("y_m", "")),
                str(item.get("rotation_deg", 0.0)),
            )
            occurrence = seen_signatures.get(signature, 0)
            seen_signatures[signature] = occurrence + 1
            item["indoor_unit_id"] = legacy_indoor_unit_id(
                result, item, occurrence)
        else:
            item["indoor_unit_id"] = str(existing)
        # ``id`` was never part of the Indoor Unit contract; accept it only as
        # a migration alias and emit the canonical field from this point on.
        item.pop("id", None)
        units.append(item)
    result["indoor_units"] = units
    return result


def indoor_unit_ids_from_rooms(rooms: Sequence[Mapping[str, object]]) -> tuple[set[str], bool]:
    """Collect IDs and whether the supplied room payload declares Indoor Units."""
    ids: set[str] = set()
    declared = False
    for room in rooms:
        if not isinstance(room, Mapping) or "indoor_units" not in room:
            continue
        declared = True
        units = room.get("indoor_units")
        if not isinstance(units, list):
            continue
        for item in units:
            if isinstance(item, Mapping):
                value = item.get("indoor_unit_id") or item.get("id")
                if value is not None and str(value).strip():
                    ids.add(str(value))
    return ids, declared
