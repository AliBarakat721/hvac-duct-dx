"""Canonical, session-only room records for the production application.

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

    def renamed(self, name: str) -> "ProjectRoom":
        return ProjectRoom(**{**self.__dict__, "name": str(name)})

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
    """Own accepted rooms independently of CADViewer widget state."""

    def __init__(self):
        self._rooms: dict[str, dict[str, ProjectRoom]] = {}
        self._fingerprints: dict[str, dict[str, str]] = {}
        self._project_key: str | None = None

    def set_project_context(self, project_key: str | None) -> None:
        """Switch project ownership and discard rooms from another project."""
        normalized = str(project_key).strip() if project_key is not None else None
        if normalized == self._project_key:
            return
        self._rooms.clear()
        self._fingerprints.clear()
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
        return True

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
