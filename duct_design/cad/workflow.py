"""Qt-independent CAD workflow contracts for Phase 6.

CAD geometry, engineering assignments, and network calculations remain separate
artifacts.  This module handles identity, matching, assignment provenance, and
safe re-import merging; DXF parsing and duct-network construction stay in the
existing ``io`` and ``mapping`` modules.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Iterable, Mapping


class AssignmentSource(StrEnum):
    AUTOMATIC = "automatic"
    MANUAL = "manual"


class AssignmentStatus(StrEnum):
    RESOLVED = "resolved"
    REVIEW_GEOMETRY_CHANGED = "review_geometry_changed"
    UNRESOLVED_MISSING_ENTITY = "unresolved_missing_entity"
    UNMATCHED = "unmatched"


class RoomMatchStatus(StrEnum):
    EXACT = "exact"
    NORMALIZED = "normalized"
    MANUAL = "manual"
    AMBIGUOUS = "ambiguous"
    UNMATCHED = "unmatched"


@dataclass(frozen=True)
class CadDiffuserAssignment:
    """Auditable CAD terminal assignment used by engineering and persistence."""

    diffuser_id: str
    entity_handle: str
    equipment_id: str | None
    room_id: str | None
    airflow_cfm: float | None
    position: tuple[float, float, float]
    orientation_deg: float | None = None
    neck_size: str | None = None
    assignment_source: AssignmentSource = AssignmentSource.AUTOMATIC
    assignment_status: AssignmentStatus = AssignmentStatus.RESOLVED
    geometry_signature: str | None = None

    def validate(self) -> tuple[str, ...]:
        errors: list[str] = []
        if not self.diffuser_id.strip() or not self.entity_handle.strip():
            errors.append("diffuser_id and entity_handle are required")
        if len(self.position) not in {2, 3} or any(
            not isinstance(value, (int, float)) or not math.isfinite(value)
            for value in self.position
        ):
            errors.append("position must contain finite coordinates")
        if self.airflow_cfm is not None and (
            not math.isfinite(self.airflow_cfm) or self.airflow_cfm < 0
        ):
            errors.append("airflow_cfm must be finite and non-negative")
        if self.orientation_deg is not None and not math.isfinite(self.orientation_deg):
            errors.append("orientation_deg must be finite")
        return tuple(errors)

    def to_dict(self) -> dict[str, Any]:
        return {
            "diffuser_id": self.diffuser_id,
            "entity_handle": self.entity_handle,
            "equipment_id": self.equipment_id,
            "room_id": self.room_id,
            "airflow_cfm": self.airflow_cfm,
            "position": list(self.position),
            "orientation_deg": self.orientation_deg,
            "neck_size": self.neck_size,
            "assignment_source": self.assignment_source.value,
            "assignment_status": self.assignment_status.value,
            "geometry_signature": self.geometry_signature,
        }


@dataclass(frozen=True)
class CadRoomMatch:
    cad_room_id: str
    engineering_room_id: str | None
    status: RoomMatchStatus
    confidence: float
    candidates: tuple[str, ...] = ()
    reason: str = ""


def _norm(value: Any) -> str:
    return "".join(str(value or "").casefold().split()).replace("-", "").replace("_", "")


def match_cad_rooms(
    cad_rooms: Iterable[Mapping[str, Any]],
    engineering_rooms: Iterable[Mapping[str, Any]],
    *,
    manual_matches: Mapping[str, str] | None = None,
) -> tuple[CadRoomMatch, ...]:
    """Match stable CAD room identities to engineering room identities.

    Exact IDs win, then normalized IDs/names.  Ambiguous or missing matches are
    returned explicitly and never auto-assigned.
    """
    manual = {str(key): str(value) for key, value in (manual_matches or {}).items()}
    engineering = tuple(engineering_rooms)
    by_id = {str(row.get("room_id")): row for row in engineering if row.get("room_id")}
    normalized: dict[str, list[str]] = {}
    for row in engineering:
        room_id = str(row.get("room_id") or "")
        for value in (room_id, row.get("room_name"), row.get("name")):
            key = _norm(value)
            if key:
                normalized.setdefault(key, []).append(room_id)
    results: list[CadRoomMatch] = []
    for cad in cad_rooms:
        cad_id = str(cad.get("room_id") or cad.get("id") or "")
        if not cad_id:
            continue
        if cad_id in manual:
            target = manual[cad_id]
            status = RoomMatchStatus.MANUAL if target in by_id else RoomMatchStatus.UNMATCHED
            results.append(CadRoomMatch(cad_id, target if target in by_id else None, status,
                                        1.0 if target in by_id else 0.0,
                                        reason="manual match" if target in by_id else "manual target missing"))
            continue
        if cad_id in by_id:
            results.append(CadRoomMatch(cad_id, cad_id, RoomMatchStatus.EXACT, 1.0))
            continue
        candidates = tuple(sorted(set(normalized.get(_norm(cad_id), ()))))
        if len(candidates) == 1:
            results.append(CadRoomMatch(cad_id, candidates[0], RoomMatchStatus.NORMALIZED, 0.9))
        elif len(candidates) > 1:
            results.append(CadRoomMatch(cad_id, None, RoomMatchStatus.AMBIGUOUS, 0.0, candidates,
                                        "normalized identity matches multiple engineering rooms"))
        else:
            results.append(CadRoomMatch(cad_id, None, RoomMatchStatus.UNMATCHED, 0.0,
                                        reason="no exact or normalized engineering room match"))
    return tuple(results)


def geometry_signature(entity: Mapping[str, Any]) -> str:
    """Hash geometry and identity fields used to validate old assignments."""
    payload = {
        key: entity.get(key)
        for key in ("handle", "kind", "layer", "geometry", "closed", "text", "block_name")
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def merge_cad_assignments(
    previous: Iterable[CadDiffuserAssignment],
    automatic: Iterable[CadDiffuserAssignment],
    live_entity_signatures: Mapping[str, str],
) -> tuple[tuple[CadDiffuserAssignment, ...], tuple[CadDiffuserAssignment, ...], tuple[str, ...]]:
    """Merge a fresh automatic scan without replacing manual assignments.

    Returns ``(auto_assignments, manual_assignments, diagnostics)``. Manual
    rows remain present when an entity disappears, so a caller can block network
    calculation until the user resolves the conflict.
    """
    previous_rows = tuple(previous)
    automatic_rows = tuple(automatic)
    auto_by_handle = {row.entity_handle: row for row in automatic_rows}
    old_manual = [row for row in previous_rows if row.assignment_source is AssignmentSource.MANUAL]
    old_auto = [row for row in previous_rows if row.assignment_source is AssignmentSource.AUTOMATIC]
    manual_rows: list[CadDiffuserAssignment] = []
    diagnostics: list[str] = []
    for row in old_manual:
        current_signature = live_entity_signatures.get(row.entity_handle)
        if current_signature is None:
            updated = row.__class__(**{**row.__dict__, "assignment_status": AssignmentStatus.UNRESOLVED_MISSING_ENTITY})
            manual_rows.append(updated)
            diagnostics.append(f"manual assignment {row.diffuser_id} references missing entity {row.entity_handle}")
        elif row.geometry_signature and row.geometry_signature != current_signature:
            updated = row.__class__(**{**row.__dict__, "assignment_status": AssignmentStatus.REVIEW_GEOMETRY_CHANGED,
                                       "geometry_signature": current_signature})
            manual_rows.append(updated)
            diagnostics.append(f"manual assignment {row.diffuser_id} geometry changed; review required")
        else:
            manual_rows.append(row)
    manual_handles = {row.entity_handle for row in manual_rows}
    auto_rows: list[CadDiffuserAssignment] = []
    for row in old_auto:
        if row.entity_handle in auto_by_handle and row.entity_handle not in manual_handles:
            auto_rows.append(auto_by_handle.pop(row.entity_handle))
    for row in automatic_rows:
        if row.entity_handle not in manual_handles and row.entity_handle in auto_by_handle:
            auto_rows.append(row)
            auto_by_handle.pop(row.entity_handle, None)
    return (
        tuple(sorted(auto_rows, key=lambda row: row.diffuser_id)),
        tuple(sorted(manual_rows, key=lambda row: row.diffuser_id)),
        tuple(dict.fromkeys(diagnostics)),
    )


__all__ = [
    "AssignmentSource", "AssignmentStatus", "CadDiffuserAssignment", "CadRoomMatch",
    "RoomMatchStatus", "geometry_signature", "match_cad_rooms", "merge_cad_assignments",
]
