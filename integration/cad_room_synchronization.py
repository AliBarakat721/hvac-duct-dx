"""Explicit CAD drawing/session to canonical ProjectRoom synchronization.

CAD room records are source observations.  ``ProjectRoomService`` remains the
single owner of canonical identity and persisted relationship state; this
module only validates an explicit synchronization envelope and delegates room
creation/update operations to that service.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from integration.project_room_service import ProjectRoomService, RoomCandidate
from duct_design.cad.models import CadImport


class CadRoomSynchronizationError(ValueError):
    """Raised when an explicit CAD room synchronization is unsafe."""


def ceiling_height_from_cad_row(row: Mapping[str, Any]) -> float | None:
    """Read a CAD-provided ceiling height without inventing a default."""
    raw = row.get("height_m")
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise CadRoomSynchronizationError("CAD ceiling height must be a positive finite number in metres.")
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise CadRoomSynchronizationError(
            f"Invalid CAD ceiling height {raw!r}; expected metres."
        ) from exc
    import math
    if not math.isfinite(value) or value <= 0:
        raise CadRoomSynchronizationError(
            f"Invalid CAD ceiling height {raw!r}; expected a positive finite value in metres."
        )
    return value


@dataclass(frozen=True)
class CadRoomMapping:
    """One explicit CAD source-room to canonical-room mapping."""

    source_room_id: str
    project_room_id: str
    name: str
    exterior_polygon_m: tuple[tuple[float, float], ...]
    interior_holes_m: tuple[tuple[tuple[float, float], ...], ...] = ()
    source_entity_handles: tuple[str, ...] = ()
    source_identifiers: Mapping[str, str] = ()
    source_layers: tuple[str, ...] = ()
    ceiling_height_m: float | None = None
    metadata: Mapping[str, Any] = ()

    def __post_init__(self) -> None:
        for field_name in ("source_room_id", "project_room_id", "name"):
            if not str(getattr(self, field_name) or "").strip():
                raise CadRoomSynchronizationError(f"{field_name} must be non-empty.")
        handles = tuple(str(value).strip() for value in self.source_entity_handles)
        if any(not value for value in handles) or len(handles) != len(set(handles)):
            raise CadRoomSynchronizationError(
                "source_entity_handles must contain unique non-empty handles."
            )
        object.__setattr__(self, "source_entity_handles", handles)
        object.__setattr__(self, "source_identifiers", dict(self.source_identifiers or {}))
        object.__setattr__(self, "metadata", dict(self.metadata or {}))


@dataclass(frozen=True)
class CadRoomSynchronization:
    """All inputs for one atomic CAD room synchronization."""

    identity: Any
    cad_import: CadImport
    system_id: str
    mappings: tuple[CadRoomMapping, ...]
    project_key: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.cad_import, CadImport):
            raise TypeError("cad_import must be a CadImport.")
        if not str(self.system_id or "").strip():
            raise CadRoomSynchronizationError("system_id must be non-empty.")
        if not self.mappings:
            raise CadRoomSynchronizationError("At least one explicit CAD room mapping is required.")
        source_ids = [item.source_room_id for item in self.mappings]
        canonical_ids = [item.project_room_id for item in self.mappings]
        if len(source_ids) != len(set(source_ids)):
            raise CadRoomSynchronizationError("CAD source room IDs must be unique.")
        if len(canonical_ids) != len(set(canonical_ids)):
            raise CadRoomSynchronizationError("Canonical project room IDs must be unique.")


@dataclass(frozen=True)
class CadRoomSynchronizationResult:
    synchronized_room_ids: tuple[str, ...]
    stale_room_ids: tuple[str, ...] = ()
    diagnostics: tuple[str, ...] = ()


def _identity_fields(identity: Any) -> tuple[str, str, str, str | None]:
    values = tuple(str(getattr(identity, name, "") or "").strip()
                  for name in ("drawing_id", "session_id", "revision"))
    if any(not value for value in values):
        raise CadRoomSynchronizationError(
            "CAD drawing identity must include drawing_id, session_id, and revision."
        )
    fingerprint = getattr(identity, "import_fingerprint", None)
    return (*values, str(fingerprint).strip() if fingerprint else None)


def _source_metadata(identity: Any, mapping: CadRoomMapping) -> dict[str, Any]:
    drawing_id, session_id, revision, fingerprint = _identity_fields(identity)
    result = {
        "cad_drawing_id": drawing_id,
        "cad_session_id": session_id,
        "cad_revision": revision,
        "cad_source_room_id": mapping.source_room_id,
    }
    if fingerprint:
        result["cad_import_fingerprint"] = fingerprint
    return result


def synchronize_cad_rooms(
    request: CadRoomSynchronization,
    service: ProjectRoomService,
    *,
    actor: str = "cad-import",
    reason: str = "Explicit CAD room mapping confirmed",
) -> CadRoomSynchronizationResult:
    """Synchronize explicit CAD rooms without inferring identity from names.

    Validation completes before mutating the registry.  Existing canonical IDs
    are updated in place; new IDs are created exactly as supplied by the
    explicit mapping.  A source missing from a later revision is marked stale
    rather than removed.
    """
    drawing_id, session_id, revision, fingerprint = _identity_fields(request.identity)
    if request.project_key is not None and service.project_key not in (None, request.project_key):
        raise CadRoomSynchronizationError("Existing room registry belongs to another project.")
    entities = {str(entity.handle): entity for entity in request.cad_import.entities}
    if len(entities) != len(request.cad_import.entities):
        raise CadRoomSynchronizationError("CAD import contains duplicate entity handles.")
    for mapping in request.mappings:
        missing = sorted(set(mapping.source_entity_handles) - set(entities))
        if missing:
            raise CadRoomSynchronizationError(
                f"CAD room {mapping.source_room_id!r} references missing entities: {', '.join(missing)}."
            )
        room = service.find_room(mapping.project_room_id)
        if room is not None and room.system_id != request.system_id:
            raise CadRoomSynchronizationError(
                f"Canonical room {mapping.project_room_id!r} belongs to another system."
            )

    existing_source_ids: dict[str, str] = {}
    for room in service.list_all_rooms():
        cad = (service.relationship(room.project_room_id).get("source_mappings") or {}).get("cad") or {}
        source_id = cad.get("source_id")
        if source_id:
            existing_source_ids[str(source_id)] = room.project_room_id
    for mapping in request.mappings:
        owner = existing_source_ids.get(mapping.source_room_id)
        if owner is not None and owner != mapping.project_room_id:
            raise CadRoomSynchronizationError(
                f"CAD source room {mapping.source_room_id!r} is ambiguously mapped to {owner!r} and {mapping.project_room_id!r}."
            )

    with service.transaction():
        synchronized: list[str] = []
        for mapping in request.mappings:
            source_identifiers = {
                **dict(mapping.source_identifiers),
                "cad_source_room_id": mapping.source_room_id,
                "drawing_id": drawing_id,
                "session_id": session_id,
                "revision": revision,
            }
            candidate = RoomCandidate(
                candidate_id=mapping.source_room_id,
                name=mapping.name,
                exterior_polygon_m=mapping.exterior_polygon_m,
                interior_holes_m=mapping.interior_holes_m,
                source="CAD",
                source_drawing=drawing_id,
                source_identifiers=source_identifiers,
                source_layers=mapping.source_layers,
                ceiling_height_m=mapping.ceiling_height_m,
                metadata={**dict(mapping.metadata), **_source_metadata(request.identity, mapping)},
            )
            current = service.get(request.system_id, mapping.project_room_id)
            if current is None:
                result = service.register_mapped_room(
                    request.system_id, mapping.project_room_id, candidate,
                )
                if not result:
                    raise CadRoomSynchronizationError(
                        f"Could not create canonical room {mapping.project_room_id!r}."
                    )
            else:
                service.update_geometry(
                    request.system_id, mapping.project_room_id,
                    candidate.exterior_polygon_m, candidate.interior_holes_m,
                    ceiling_height_m=candidate.ceiling_height_m,
                    metadata=candidate.metadata,
                )
            room = service.get(request.system_id, mapping.project_room_id)
            assert room is not None
            record = service.relationship(room.project_room_id)
            source_mapping = {
                "source_id": mapping.source_room_id,
                "source_name": mapping.name,
                "source_system_id": request.system_id,
                "source_drawing": drawing_id,
                "source_session": session_id,
                "source_revision": revision,
                "source_entity_handles": list(mapping.source_entity_handles),
                "import_fingerprint": fingerprint,
                "status": "confirmed",
                "geometry_revision": room.geometry_revision,
                "actor": actor,
                "reason": reason,
                "confirmed_at_utc": datetime.now(timezone.utc).isoformat(),
            }
            mappings = dict(record.get("source_mappings") or {})
            mappings["cad"] = source_mapping
            provenance = list(record.get("provenance") or [])
            provenance.append({"source": "CAD", **source_mapping})
            service.update_relationship(
                room.project_room_id,
                source_mappings=mappings,
                provenance=provenance,
            )
            synchronized.append(room.project_room_id)

        stale: list[str] = []
        current_scope = (drawing_id, session_id)
        incoming = {item.source_room_id for item in request.mappings}
        for room in service.list_rooms(request.system_id):
            cad = (service.relationship(room.project_room_id).get("source_mappings") or {}).get("cad") or {}
            if cad.get("source_id") not in incoming:
                if (cad.get("source_drawing"), cad.get("source_session")) == current_scope:
                    record = service.relationship(room.project_room_id)
                    updated = dict(record.get("source_mappings") or {})
                    updated["cad"] = {**cad, "status": "stale",
                                       "stale_reason": "source_room_missing_from_revision"}
                    reasons = list(record.get("stale_reasons") or [])
                    reasons.append("CAD source room is missing from the current drawing revision.")
                    service.update_relationship(
                        room.project_room_id, source_mappings=updated,
                        stale_reasons=list(dict.fromkeys(reasons)),
                    )
                    service.invalidate_dependencies(
                        room.project_room_id, source="geometry",
                        source_revision=room.geometry_revision,
                        reason="CAD source room is missing from the current drawing revision.",
                    )
                    stale.append(room.project_room_id)
        return CadRoomSynchronizationResult(tuple(synchronized), tuple(stale))


__all__ = [
    "CadRoomMapping", "CadRoomSynchronization", "CadRoomSynchronizationError",
    "CadRoomSynchronizationResult", "synchronize_cad_rooms",
]
