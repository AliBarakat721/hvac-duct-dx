"""Canonical project-owned room records for the production application.

CADViewer remains an editor/capture layer.  This module owns the accepted
engineering-facing room identity and validation boundary.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
import json
import math
from types import MappingProxyType
from typing import Any, Mapping
from uuid import uuid4


def _ring(value: Any) -> tuple[tuple[float, float], ...]:
    points = []
    for point in value or ():
        if len(point) < 2:
            raise ValueError("a ring point must contain x and y")
        x, y = float(point[0]), float(point[1])
        if not math.isfinite(x) or not math.isfinite(y):
            raise ValueError("geometry coordinates must be finite")
        points.append((x, y))
    if len(points) > 1 and points[0] == points[-1]:
        points.pop()
    return tuple(points)


def _metric_area_perimeter(exterior, holes):
    def signed_area(ring):
        return 0.5 * sum(
            ring[i][0] * ring[(i + 1) % len(ring)][1]
            - ring[(i + 1) % len(ring)][0] * ring[i][1]
            for i in range(len(ring))
        )

    def perimeter(ring):
        return sum(
            math.dist(ring[i], ring[(i + 1) % len(ring)])
            for i in range(len(ring))
        )

    area = abs(signed_area(exterior)) - sum(abs(signed_area(h)) for h in holes)
    return area, perimeter(exterior)


@dataclass(frozen=True)
class RoomCandidate:
    """Immutable room data returned by a CAD workspace before acceptance."""

    candidate_id: str
    name: str
    exterior_polygon_m: tuple[tuple[float, float], ...]
    interior_holes_m: tuple[tuple[tuple[float, float], ...], ...] = ()
    source: str = "CADViewer"
    source_drawing: str = ""
    source_identifiers: Mapping[str, str] = field(default_factory=dict)
    source_layers: tuple[str, ...] = ()
    ceiling_height_m: float | None = None
    validation_status: str = "valid"
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        exterior = _ring(self.exterior_polygon_m)
        holes = tuple(_ring(hole) for hole in self.interior_holes_m)
        object.__setattr__(self, "exterior_polygon_m", exterior)
        object.__setattr__(self, "interior_holes_m", holes)
        object.__setattr__(self, "source_identifiers", MappingProxyType(dict(self.source_identifiers)))
        object.__setattr__(self, "metadata", MappingProxyType(dict(self.metadata)))
        if self.ceiling_height_m is not None:
            height = float(self.ceiling_height_m)
            if not math.isfinite(height) or height <= 0:
                raise ValueError("ceiling_height_m must be positive and finite")
            object.__setattr__(self, "ceiling_height_m", height)


@dataclass(frozen=True)
class ProjectRoom:
    """Canonical accepted room; all geometry is in metres."""

    project_room_id: str
    system_id: str
    name: str
    exterior_polygon_m: tuple[tuple[float, float], ...]
    interior_holes_m: tuple[tuple[tuple[float, float], ...], ...]
    area_m2: float
    perimeter_m: float
    ceiling_height_m: float | None
    source: str
    source_drawing: str
    source_identifiers: Mapping[str, str]
    source_layers: tuple[str, ...]
    geometry_revision: int = 0
    metadata: Mapping[str, Any] = field(default_factory=dict)
    validation_status: str = "valid"
    downstream_placement_supported: bool = True

    @property
    def room_id(self) -> str:
        """Canonical project room identity (legacy name retained for compatibility)."""
        return self.project_room_id

    def renamed(self, name: str) -> "ProjectRoom":
        import copy
        from room_engineering.matching import is_valid_english_name
        if not is_valid_english_name(name):
            raise ValueError("An English room name is required.")
        metadata = copy.deepcopy(dict(self.metadata))
        provenance = dict(metadata.get("name_provenance", {}))
        provenance.setdefault("original_imported_name", self.name)
        metadata["name_provenance"] = provenance
        return ProjectRoom(**{**self.__dict__, "name": str(name), "metadata": metadata})

    def with_geometry(self, exterior_polygon_m, interior_holes_m=()) -> "ProjectRoom":
        candidate = RoomCandidate(
            candidate_id="edited", name=self.name,
            exterior_polygon_m=tuple(exterior_polygon_m),
            interior_holes_m=tuple(interior_holes_m),
            source=self.source, source_drawing=self.source_drawing,
            source_identifiers=self.source_identifiers, source_layers=self.source_layers,
            ceiling_height_m=self.ceiling_height_m, metadata=self.metadata,
        )
        ProjectRoomService._validate(candidate)
        if (candidate.exterior_polygon_m == self.exterior_polygon_m
                and candidate.interior_holes_m == self.interior_holes_m):
            return self
        area, perimeter = _metric_area_perimeter(
            candidate.exterior_polygon_m, candidate.interior_holes_m)
        return ProjectRoom(
            **{**self.__dict__, "exterior_polygon_m": candidate.exterior_polygon_m,
               "interior_holes_m": candidate.interior_holes_m, "area_m2": area,
               "perimeter_m": perimeter, "geometry_revision": self.geometry_revision + 1,
               "downstream_placement_supported": not bool(candidate.interior_holes_m)}
        )


@dataclass(frozen=True)
class AcceptanceError:
    candidate_id: str
    message: str


@dataclass(frozen=True)
class AcceptanceResult:
    accepted: tuple[ProjectRoom, ...] = ()
    errors: tuple[AcceptanceError, ...] = ()
    duplicate_ids: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.errors


class ProjectRoomService:
    """Own accepted rooms and their durable source/engineering relationships."""

    def __init__(self):
        self._rooms: dict[str, dict[str, ProjectRoom]] = {}
        self._fingerprints: dict[str, dict[str, str]] = {}
        self._relationships: dict[str, dict[str, Any]] = {}
        self._project_key: str | None = None

    def set_project_context(self, project_key: str | None) -> None:
        """Switch project ownership and discard rooms from another project."""
        normalized = str(project_key).strip() if project_key is not None else None
        if normalized == self._project_key:
            return
        self._rooms.clear()
        self._fingerprints.clear()
        self._relationships.clear()
        self._project_key = normalized

    def rebind_project_context(self, project_key: str | None) -> None:
        """Bind the active in-memory project to its saved path without losing rooms."""
        self._project_key = str(project_key).strip() if project_key is not None else None

    def list_rooms(self, system_id: str) -> tuple[ProjectRoom, ...]:
        return tuple(self._rooms.get(str(system_id), {}).values())

    def get(self, system_id: str, project_room_id: str) -> ProjectRoom | None:
        return self._rooms.get(str(system_id), {}).get(str(project_room_id))

    def remove(self, system_id: str, project_room_id: str) -> bool:
        rooms = self._rooms.get(str(system_id), {})
        room = rooms.pop(str(project_room_id), None)
        if room is None:
            return False
        self._fingerprints.get(str(system_id), {}).pop(self._fingerprint(room), None)
        self._relationships.pop(room.project_room_id, None)
        return True

    def update_geometry(self, system_id: str, room_id: str, exterior, holes=()) -> ProjectRoom:
        """Apply accepted geometry and invalidate dependent approvals/results."""
        room = self.get(system_id, room_id)
        if room is None:
            raise KeyError(f"Unknown canonical room ID {room_id!r}.")
        updated = room.with_geometry(exterior, holes)
        if updated is room:
            return room
        new_fingerprint = self._fingerprint(updated)
        existing_id = self._fingerprints.get(str(system_id), {}).get(new_fingerprint)
        if existing_id is not None and existing_id != room_id:
            raise ValueError(
                f"Geometry duplicates canonical room {existing_id!r}.")
        self._fingerprints.get(str(system_id), {}).pop(self._fingerprint(room), None)
        self._fingerprints.setdefault(str(system_id), {})[new_fingerprint] = str(room_id)
        self._rooms[str(system_id)][str(room_id)] = updated
        record = self._relationships.setdefault(str(room_id), {
            "source_mappings": {}, "engineering": None, "designer": None,
            "provenance": [], "approval": {"state": "IMPORTED", "history": []},
            "stale_reasons": [], "engineering_revision": 0,
            "designer_revision": 0,
        })
        record["stale_reasons"] = list(dict.fromkeys(
            list(record.get("stale_reasons", [])) + [
                f"CAD geometry changed to revision {updated.geometry_revision}."]))
        record["approval"] = {"state": "STALE", "history": list(
            record.get("approval", {}).get("history", []))}
        return updated

    def relationship(self, room_id: str) -> dict[str, Any]:
        """Return a detached relationship/approval record for a canonical room."""
        import copy
        if self._find(room_id) is None:
            raise KeyError(f"Unknown canonical room ID {room_id!r}.")
        return copy.deepcopy(self._relationships.setdefault(str(room_id), {
            "source_mappings": {}, "engineering": None, "designer": None,
            "provenance": [], "approval": {"state": "IMPORTED", "history": []},
            "stale_reasons": [], "engineering_revision": 0,
            "designer_revision": 0,
        }))

    def update_relationship(self, room_id: str, **updates) -> dict[str, Any]:
        """Update canonical links; relevant input changes revoke approval."""
        import copy
        allowed = {"source_mappings", "engineering", "designer", "provenance",
                   "stale_reasons", "engineering_revision", "designer_revision"}
        if set(updates) - allowed:
            raise ValueError("Unsupported room relationship field.")
        if self._find(room_id) is None:
            raise KeyError(f"Unknown canonical room ID {room_id!r}.")
        record = self._relationships.setdefault(str(room_id), {
            "source_mappings": {}, "engineering": None, "designer": None,
            "provenance": [], "approval": {"state": "IMPORTED", "history": []},
            "stale_reasons": [], "engineering_revision": 0,
            "designer_revision": 0,
        })
        changed = any(record.get(key) and record.get(key) != value
                      for key, value in updates.items()
                      if key not in {"stale_reasons"})
        record.update(copy.deepcopy(updates))
        if changed:
            record["approval"] = {"state": "STALE", "history": list(
                record.get("approval", {}).get("history", []))}
            record["stale_reasons"] = list(dict.fromkeys(
                list(record.get("stale_reasons", [])) + [
                    "Room engineering or linked source data changed."]))
        return copy.deepcopy(record)

    def approve(self, room_id: str, *, actor: str, reason: str = "") -> dict[str, Any]:
        """Audit explicit approval after matching and validation have passed."""
        from datetime import datetime, timezone
        import copy
        room = self._find(room_id)
        if room is None:
            raise KeyError(f"Unknown canonical room ID {room_id!r}.")
        record = self._relationships.setdefault(str(room_id), {
            "source_mappings": {}, "engineering": None, "designer": None,
            "provenance": [], "approval": {"state": "IMPORTED", "history": []},
            "stale_reasons": [], "engineering_revision": 0,
            "designer_revision": 0,
        })
        if room.validation_status not in {"valid", "passed"}:
            raise ValueError("Room geometry must be valid before approval.")
        engineering = record.get("engineering")
        if not isinstance(engineering, dict) or engineering.get("validation_status") != "passed":
            raise ValueError("Validated RoomEngineering data is required before approval.")
        mappings = record.get("source_mappings") or {}
        hap_mapping = mappings.get("hap")
        if not isinstance(hap_mapping, dict) or hap_mapping.get("status") != "confirmed":
            raise ValueError("A confirmed HAP mapping is required before approval.")
        if record.get("stale_reasons"):
            raise ValueError("Stale room data must be reviewed before approval.")
        history = list(record.get("approval", {}).get("history", []))
        history.append({"state": "APPROVED", "actor": str(actor),
                        "reason": str(reason),
                        "at_utc": datetime.now(timezone.utc).isoformat()})
        record["approval"] = {"state": "APPROVED", "history": history}
        return copy.deepcopy(record["approval"])

    def is_ready_for_calculation(self, room_id: str) -> bool:
        room = self._find(room_id)
        record = self._relationships.get(str(room_id), {})
        approval = record.get("approval", {})
        engineering = record.get("engineering") or {}
        return bool(room and room.validation_status in {"valid", "passed"}
                    and approval.get("state") == "APPROVED"
                    and not record.get("stale_reasons")
                    and engineering.get("validation_status") == "passed")

    def require_ready_for_calculation(self, room_id: str) -> ProjectRoom:
        room = self._find(room_id)
        if room is None:
            raise KeyError(f"Unknown canonical room ID {room_id!r}.")
        if not self.is_ready_for_calculation(room_id):
            raise ValueError(f"Room {room_id!r} is not approved and current for calculation.")
        return room

    def _find(self, room_id: str) -> ProjectRoom | None:
        for rooms in self._rooms.values():
            if str(room_id) in rooms:
                return rooms[str(room_id)]
        return None

    def to_dict(self) -> dict[str, Any]:
        """Serialize the complete registry; no GUI/session-only objects are included."""
        import copy
        records = []
        for system_id, rooms in self._rooms.items():
            for room in rooms.values():
                records.append({
                    "project_room_id": room.project_room_id,
                    "system_id": room.system_id, "name": room.name,
                    "exterior_polygon_m": [list(p) for p in room.exterior_polygon_m],
                    "interior_holes_m": [[list(p) for p in ring]
                                          for ring in room.interior_holes_m],
                    "area_m2": room.area_m2, "perimeter_m": room.perimeter_m,
                    "ceiling_height_m": room.ceiling_height_m,
                    "source": room.source, "source_drawing": room.source_drawing,
                    "source_identifiers": dict(room.source_identifiers),
                    "source_layers": list(room.source_layers),
                    "geometry_revision": room.geometry_revision,
                    "metadata": dict(room.metadata),
                    "validation_status": room.validation_status,
                    "downstream_placement_supported": room.downstream_placement_supported,
                    "relationship": copy.deepcopy(self._relationships.get(
                        room.project_room_id, {
                            "source_mappings": {}, "engineering": None,
                            "designer": None, "provenance": [],
                            "approval": {"state": "IMPORTED", "history": []},
                            "stale_reasons": [], "engineering_revision": 0,
                            "designer_revision": 0,
                        })),
                })
        return {"contract": "project-room-registry/v1", "rooms": records}

    def restore_dict(self, payload: Mapping[str, Any], *, project_key: str | None = None) -> None:
        """Validate and replace registry contents atomically from persisted data."""
        import copy
        if not isinstance(payload, Mapping) or payload.get("contract") != "project-room-registry/v1":
            raise ValueError("Unsupported project room registry contract.")
        raw_rooms = payload.get("rooms")
        if not isinstance(raw_rooms, list):
            raise ValueError("Project room registry rooms must be a list.")
        rooms_by_system: dict[str, dict[str, ProjectRoom]] = {}
        fingerprints: dict[str, dict[str, str]] = {}
        relationships = {}
        seen_ids = set()
        for raw in raw_rooms:
            if not isinstance(raw, Mapping):
                raise ValueError("Project room registry entries must be objects.")
            room_id = str(raw.get("project_room_id") or "")
            system_id = str(raw.get("system_id") or "")
            if not room_id or not system_id or room_id in seen_ids:
                raise ValueError("Project room IDs and systems must be unique and non-empty.")
            seen_ids.add(room_id)
            area = float(raw["area_m2"])
            perimeter = float(raw["perimeter_m"])
            geometry_revision = raw.get("geometry_revision", 0)
            if (not math.isfinite(area) or not math.isfinite(perimeter)
                    or not isinstance(geometry_revision, int)
                    or isinstance(geometry_revision, bool) or geometry_revision < 0):
                raise ValueError("Room metrics or geometry revision are invalid.")
            room = ProjectRoom(
                project_room_id=room_id, system_id=system_id,
                name=str(raw.get("name") or "Unnamed room"),
                exterior_polygon_m=_ring(raw.get("exterior_polygon_m", ())),
                interior_holes_m=tuple(_ring(r) for r in raw.get("interior_holes_m", ())),
                area_m2=area, perimeter_m=perimeter,
                ceiling_height_m=raw.get("ceiling_height_m"), source=str(raw.get("source", "CADViewer")),
                source_drawing=str(raw.get("source_drawing", "")),
                source_identifiers=dict(raw.get("source_identifiers") or {}),
                source_layers=tuple(raw.get("source_layers") or ()),
                geometry_revision=geometry_revision,
                metadata=dict(raw.get("metadata") or {}),
                validation_status=str(raw.get("validation_status", "valid")),
                downstream_placement_supported=bool(raw.get("downstream_placement_supported", True)),
            )
            self._validate(RoomCandidate("restore", room.name, room.exterior_polygon_m,
                room.interior_holes_m, room.source, room.source_drawing,
                room.source_identifiers, room.source_layers, room.ceiling_height_m,
                room.validation_status, room.metadata))
            expected_area, expected_perimeter = _metric_area_perimeter(
                room.exterior_polygon_m, room.interior_holes_m)
            if (not math.isclose(area, expected_area, rel_tol=1e-9, abs_tol=1e-9)
                    or not math.isclose(perimeter, expected_perimeter,
                                        rel_tol=1e-9, abs_tol=1e-9)):
                raise ValueError("Persisted room metrics do not match its geometry.")
            rooms_by_system.setdefault(system_id, {})[room_id] = room
            fingerprints.setdefault(system_id, {})[self._fingerprint(room)] = room_id
            relation = raw.get("relationship", {})
            if not isinstance(relation, Mapping):
                raise ValueError("Room relationship must be an object.")
            relationships[room_id] = copy.deepcopy(dict(relation))
        self._rooms = rooms_by_system
        self._fingerprints = fingerprints
        self._relationships = relationships
        self._project_key = str(project_key).strip() if project_key else None

    def accept(self, system_id: str, candidates: list[RoomCandidate] | tuple[RoomCandidate, ...]) -> AcceptanceResult:
        system_id = str(system_id or "").strip()
        candidates = tuple(candidates or ())
        if not system_id:
            return AcceptanceResult(errors=(AcceptanceError("", "An active system is required."),))
        if not candidates:
            return AcceptanceResult()

        errors = []
        prepared = []
        seen = set()
        for candidate in candidates:
            try:
                self._validate(candidate)
                fingerprint = self._candidate_fingerprint(system_id, candidate)
                if fingerprint in seen:
                    continue
                seen.add(fingerprint)
                prepared.append((candidate, fingerprint))
            except (TypeError, ValueError) as exc:
                errors.append(AcceptanceError(str(getattr(candidate, "candidate_id", "")), str(exc)))
        if errors:
            return AcceptanceResult(errors=tuple(errors))

        existing = self._fingerprints.setdefault(system_id, {})
        rooms = self._rooms.setdefault(system_id, {})
        accepted = []
        duplicate_ids = []
        for candidate, fingerprint in prepared:
            if fingerprint in existing:
                duplicate_ids.append(existing[fingerprint])
                continue
            area, perimeter = _metric_area_perimeter(
                candidate.exterior_polygon_m, candidate.interior_holes_m)
            project_room = ProjectRoom(
                project_room_id=uuid4().hex,
                system_id=system_id,
                name=candidate.name or "Unnamed room",
                exterior_polygon_m=candidate.exterior_polygon_m,
                interior_holes_m=candidate.interior_holes_m,
                area_m2=area,
                perimeter_m=perimeter,
                ceiling_height_m=candidate.ceiling_height_m,
                source=candidate.source,
                source_drawing=candidate.source_drawing,
                source_identifiers=candidate.source_identifiers,
                source_layers=candidate.source_layers,
                metadata=candidate.metadata,
                validation_status=candidate.validation_status,
                downstream_placement_supported=not bool(candidate.interior_holes_m),
            )
            rooms[project_room.project_room_id] = project_room
            existing[fingerprint] = project_room.project_room_id
            accepted.append(project_room)
        return AcceptanceResult(tuple(accepted), (), tuple(duplicate_ids))

    @staticmethod
    def _validate(candidate: RoomCandidate) -> None:
        from room_engineering.matching import is_valid_english_name
        if not is_valid_english_name(candidate.name):
            raise ValueError(
                "INVALID_NAME: room name must be English; provide an English replacement."
            )
        exterior = candidate.exterior_polygon_m
        if len(exterior) < 3:
            raise ValueError("exterior polygon needs at least 3 vertices")
        for hole in candidate.interior_holes_m:
            if len(hole) < 3:
                raise ValueError("each interior hole needs at least 3 vertices")
        area, perimeter = _metric_area_perimeter(exterior, candidate.interior_holes_m)
        if not math.isfinite(area) or area <= 0:
            raise ValueError("geometry has no positive area")
        if not math.isfinite(perimeter) or perimeter <= 0:
            raise ValueError("geometry has no positive perimeter")
        try:
            from shapely.geometry import Polygon
        except ImportError as exc:
            raise ValueError(
                "Shapely is required to validate ProjectRoom geometry.") from exc
        polygon = Polygon(exterior, candidate.interior_holes_m)
        if not polygon.is_valid:
            raise ValueError("geometry is invalid: self-intersection or invalid ring")

    @staticmethod
    def _candidate_fingerprint(system_id: str, candidate: RoomCandidate) -> str:
        payload = {
            "system_id": system_id, "drawing": candidate.source_drawing,
            "source": dict(candidate.source_identifiers),
            "exterior": candidate.exterior_polygon_m,
            "holes": candidate.interior_holes_m,
        }
        return sha256(json.dumps(payload, sort_keys=True, default=list).encode()).hexdigest()

    @staticmethod
    def _fingerprint(room: ProjectRoom) -> str:
        candidate = RoomCandidate(
            "accepted", room.name, room.exterior_polygon_m, room.interior_holes_m,
            room.source, room.source_drawing, room.source_identifiers, room.source_layers,
            room.ceiling_height_m, room.validation_status, room.metadata)
        return ProjectRoomService._candidate_fingerprint(room.system_id, candidate)
