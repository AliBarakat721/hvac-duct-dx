"""Explicit synchronization from HAP RoomEngineering records to ProjectRoom IDs."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from typing import Any

from room_engineering.models import RoomEngineering


class HapRoomSynchronizationError(ValueError):
    """Raised when an HAP-to-canonical mapping cannot be safely applied."""


@dataclass(frozen=True)
class HapRoomMapping:
    """One explicit HAP source room to canonical ProjectRoom mapping."""

    source_room_id: str
    project_room_id: str
    source_project_id: str | None = None
    source_revision: int = 0
    source_fingerprint: str | None = None
    actor: str = "hap-import"
    reason: str = "Explicit HAP room mapping confirmed"

    def __post_init__(self) -> None:
        if not str(self.source_room_id or "").strip():
            raise HapRoomSynchronizationError("HAP stable source room identifier is required.")
        if not str(self.project_room_id or "").strip():
            raise HapRoomSynchronizationError("Canonical project_room_id is required.")
        if not isinstance(self.source_revision, int) or isinstance(self.source_revision, bool):
            raise HapRoomSynchronizationError("HAP source_revision must be an integer.")
        if self.source_revision < 0:
            raise HapRoomSynchronizationError("HAP source_revision cannot be negative.")
        if not str(self.actor or "").strip() or not str(self.reason or "").strip():
            raise HapRoomSynchronizationError("HAP mapping actor and reason are required.")


@dataclass(frozen=True)
class HapRoomSynchronizationRequest:
    """Atomic HAP synchronization input for one source revision."""

    rooms: tuple[RoomEngineering, ...]
    mappings: tuple[HapRoomMapping, ...]
    source_identity: str
    project_key: str | None = None
    source_revision: int = 0

    def __post_init__(self) -> None:
        if not str(self.source_identity or "").strip():
            raise HapRoomSynchronizationError("HAP source_identity is required.")
        if not isinstance(self.source_revision, int) or isinstance(self.source_revision, bool):
            raise HapRoomSynchronizationError("source_revision must be an integer.")
        source_ids = [item.source_room_id for item in self.mappings]
        targets = [item.project_room_id for item in self.mappings]
        if len(source_ids) != len(set(source_ids)):
            raise HapRoomSynchronizationError("HAP source room IDs must be unique in a synchronization.")
        if len(targets) != len(set(targets)):
            raise HapRoomSynchronizationError(
                "Multiple HAP rooms cannot map to one canonical ProjectRoom."
            )


@dataclass(frozen=True)
class HapRoomSynchronizationResult:
    mapped_room_ids: tuple[str, ...] = ()
    unresolved_source_room_ids: tuple[str, ...] = ()
    stale_room_ids: tuple[str, ...] = ()
    diagnostics: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.stale_room_ids and not self.diagnostics


def _source_id(room: RoomEngineering) -> str:
    metadata = room.extraction_metadata or {}
    return str(metadata.get("hap_source_identity") or room.room_id or "").strip()


def _enriched_engineering(room: RoomEngineering, request: HapRoomSynchronizationRequest,
                          mapping: HapRoomMapping, fingerprint: str) -> dict[str, Any]:
    payload = deepcopy(room.to_dict())
    metadata = dict(payload.get("extraction_metadata") or {})
    metadata.update({
        "hap_source_identity": _source_id(room),
        "hap_source_project_id": mapping.source_project_id,
        "source_identity": request.source_identity,
        "import_revision": mapping.source_revision or request.source_revision,
        "source_fingerprint": fingerprint,
    })
    payload["extraction_metadata"] = metadata
    return payload


def _fingerprint(room: RoomEngineering) -> str:
    """Stable engineering fingerprint, excluding changing source metadata."""
    payload = room.to_dict()
    payload.pop("source_report", None)
    metadata = dict(payload.get("extraction_metadata") or {})
    for key in ("source_identity", "import_revision", "source_fingerprint"):
        metadata.pop(key, None)
    payload["extraction_metadata"] = metadata
    return sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def synchronize_hap_rooms(
    service,
    request: HapRoomSynchronizationRequest,
) -> HapRoomSynchronizationResult:
    """Apply explicit HAP mappings atomically and preserve unresolved sources."""
    if request.project_key is not None and service.project_key != request.project_key:
        raise HapRoomSynchronizationError("HAP synchronization belongs to another project.")
    rooms_by_source: dict[str, RoomEngineering] = {}
    for room in request.rooms:
        source_id = _source_id(room)
        if not source_id:
            raise HapRoomSynchronizationError("Every HAP room requires a stable source identifier.")
        if source_id in rooms_by_source:
            raise HapRoomSynchronizationError(f"Duplicate HAP source room {source_id!r}.")
        rooms_by_source[source_id] = room

    by_source = {item.source_room_id: item for item in request.mappings}
    for mapping in request.mappings:
        room = rooms_by_source.get(mapping.source_room_id)
        if room is None:
            raise HapRoomSynchronizationError(
                f"Mapped HAP source room {mapping.source_room_id!r} is unavailable."
            )
        canonical = service._find(mapping.project_room_id)
        if canonical is None:
            raise HapRoomSynchronizationError(
                f"Unknown canonical ProjectRoom {mapping.project_room_id!r}.")
        if room.system_id and str(room.system_id) != canonical.system_id:
            raise HapRoomSynchronizationError(
                f"HAP room {mapping.source_room_id!r} belongs to system {room.system_id!r}, "
                f"not {canonical.system_id!r}."
            )
        if mapping.source_project_id and request.project_key:
            if str(mapping.source_project_id) != str(request.project_key):
                raise HapRoomSynchronizationError("HAP source project does not match project context.")

    before = service.to_dict()
    mapped: list[str] = []
    stale: list[str] = []
    diagnostics: list[str] = []
    try:
        for mapping in request.mappings:
            room = rooms_by_source[mapping.source_room_id]
            fingerprint = mapping.source_fingerprint or _fingerprint(room)
            revision = mapping.source_revision or request.source_revision
            current = service.relationship(mapping.project_room_id)
            existing = (current.get("source_mappings") or {}).get("hap") or {}
            if (existing.get("status") == "confirmed"
                    and existing.get("source_id") == mapping.source_room_id
                    and existing.get("source_fingerprint") == fingerprint
                    and existing.get("source_revision") == revision):
                mapped.append(mapping.project_room_id)
                continue

            engineering = _enriched_engineering(room, request, mapping, fingerprint)
            service.confirm_source_mapping(
                mapping.project_room_id, "hap", mapping.source_room_id,
                source_name=room.room_name, actor=mapping.actor,
                reason=mapping.reason, source_system_id=room.system_id,
                confidence=1.0, reasons=("explicit_user_mapping",),
                engineering=engineering,
            )
            record = service.relationship(mapping.project_room_id)
            hap = dict((record.get("source_mappings") or {}).get("hap") or {})
            hap.update({
                "source_identity": request.source_identity,
                "source_project_id": mapping.source_project_id,
                "source_revision": revision,
                "source_fingerprint": fingerprint,
                "mapped_at_utc": datetime.now(timezone.utc).isoformat(),
            })
            changed = bool(existing) and existing.get("source_fingerprint") not in (None, fingerprint)
            if changed:
                service.invalidate_source_dependency(
                    mapping.project_room_id,
                    reason=("HAP source data changed; explicit mapping review is required."),
                    source_identity=request.source_identity,
                    import_revision=revision,
                )
                hap["status"] = "stale"
                hap["stale_reason"] = "source_data_changed"
                stale.append(mapping.project_room_id)
            service.update_relationship(mapping.project_room_id, source_mappings={
                **dict(record.get("source_mappings") or {}), "hap": hap})
            mapped.append(mapping.project_room_id)

        for canonical in service.list_all_rooms():
            record = service.relationship(canonical.project_room_id)
            hap = (record.get("source_mappings") or {}).get("hap") or {}
            source_id = str(hap.get("source_id") or "")
            if not source_id or source_id in rooms_by_source or hap.get("source_identity") != request.source_identity:
                continue
            service.invalidate_source_dependency(
                canonical.project_room_id,
                reason="HAP source room is unavailable in the current source revision.",
                source_identity=request.source_identity,
                import_revision=request.source_revision,
            )
            updated = dict(service.relationship(canonical.project_room_id).get("source_mappings") or {})
            updated["hap"] = {**hap, "status": "stale", "stale_reason": "source_room_unavailable"}
            service.update_relationship(canonical.project_room_id, source_mappings=updated)
            stale.append(canonical.project_room_id)

        unresolved = sorted(set(rooms_by_source) - set(by_source))
        diagnostics.extend(
            f"HAP room {source_id!r} has no explicit canonical ProjectRoom mapping."
            for source_id in unresolved
        )
        return HapRoomSynchronizationResult(
            tuple(dict.fromkeys(mapped)), tuple(unresolved), tuple(dict.fromkeys(stale)), tuple(diagnostics)
        )
    except Exception:
        service.restore_dict(before, project_key=service.project_key)
        raise


__all__ = [
    "HapRoomMapping", "HapRoomSynchronizationError", "HapRoomSynchronizationRequest",
    "HapRoomSynchronizationResult", "synchronize_hap_rooms",
]
