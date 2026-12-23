"""Canonical project-owned room records for the production application.

CADViewer remains an editor/capture layer.  This module owns the accepted
engineering-facing room identity and validation boundary.
"""
from __future__ import annotations

from contextlib import contextmanager
import copy
from dataclasses import dataclass, field, fields
from hashlib import sha256
import json
import logging
import math
from types import MappingProxyType
from typing import Any, Iterator, Mapping
from uuid import uuid4

_SNAPSHOT_CONTRACT = "project-room-service-snapshot/v1"
_LOGGER = logging.getLogger(__name__)
_UNSET = object()


def _source_mapping_identity(mapping: Any) -> tuple[Any, Any] | None:
    if mapping is None:
        return None
    if not isinstance(mapping, Mapping):
        raise ValueError("Source mapping entries must be mappings.")
    source_id = mapping.get("source_id")
    source_system_id = mapping.get("source_system_id")
    if source_id is None and source_system_id is None:
        return None
    return source_id, source_system_id


class ProjectRoomSnapshotError(ValueError):
    """Raised when a ProjectRoomService snapshot is invalid or incompatible."""


class ProjectRoomRollbackError(RuntimeError):
    """Raised when rolling back a failed ProjectRoomService transaction fails."""

    def __init__(
        self,
        original_exception: BaseException,
        rollback_exception: BaseException,
    ) -> None:
        self.original_exception = original_exception
        self.rollback_exception = rollback_exception
        super().__init__(
            "ProjectRoomService transaction rollback failed "
            f"({type(rollback_exception).__name__}: {rollback_exception}) "
            f"after operation failure "
            f"({type(original_exception).__name__}: {original_exception})."
        )


def _clone_state_value(value: Any, memo: dict[int, Any] | None = None) -> Any:
    """Deeply clone domain state, including MappingProxyType and ProjectRoom."""
    if value is None or isinstance(value, (bool, int, float, str, bytes)):
        return value
    if memo is None:
        memo = {}
    obj_id = id(value)
    if obj_id in memo:
        return memo[obj_id]
    if isinstance(value, MappingProxyType):
        cloned_dict: dict[Any, Any] = {}
        proxy = MappingProxyType(cloned_dict)
        memo[obj_id] = proxy
        for key, item in value.items():
            cloned_dict[_clone_state_value(key, memo)] = _clone_state_value(item, memo)
        return proxy
    if isinstance(value, dict):
        cloned_dict = {}
        memo[obj_id] = cloned_dict
        for key, item in value.items():
            cloned_dict[_clone_state_value(key, memo)] = _clone_state_value(item, memo)
        return cloned_dict
    if isinstance(value, list):
        cloned_list: list[Any] = []
        memo[obj_id] = cloned_list
        for item in value:
            cloned_list.append(_clone_state_value(item, memo))
        return cloned_list
    if isinstance(value, set):
        cloned_set = {_clone_state_value(item, memo) for item in value}
        memo[obj_id] = cloned_set
        return cloned_set
    if isinstance(value, frozenset):
        cloned_frozenset = frozenset(_clone_state_value(item, memo) for item in value)
        memo[obj_id] = cloned_frozenset
        return cloned_frozenset
    if isinstance(value, tuple):
        cloned_tuple = tuple(_clone_state_value(item, memo) for item in value)
        memo[obj_id] = cloned_tuple
        return cloned_tuple
    if isinstance(value, ProjectRoom):
        cloned_fields = {
            item.name: _clone_state_value(getattr(value, item.name), memo)
            for item in fields(ProjectRoom)
        }
        cloned_room = ProjectRoom(**cloned_fields)
        memo[obj_id] = cloned_room
        return cloned_room
    return copy.deepcopy(value, memo)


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

    def with_geometry(
        self, exterior_polygon_m, interior_holes_m=(), *,
        ceiling_height_m=_UNSET, metadata: Mapping[str, Any] | None = None,
    ) -> "ProjectRoom":
        height = self.ceiling_height_m if ceiling_height_m is _UNSET else ceiling_height_m
        room_metadata = dict(self.metadata)
        if metadata is not None:
            room_metadata.update(dict(metadata))
        candidate = RoomCandidate(
            candidate_id="edited", name=self.name,
            exterior_polygon_m=tuple(exterior_polygon_m),
            interior_holes_m=tuple(interior_holes_m),
            source=self.source, source_drawing=self.source_drawing,
            source_identifiers=self.source_identifiers, source_layers=self.source_layers,
            ceiling_height_m=height, metadata=room_metadata,
        )
        ProjectRoomService._validate(candidate)
        geometry_changed = (
            candidate.exterior_polygon_m != self.exterior_polygon_m
            or candidate.interior_holes_m != self.interior_holes_m
        )
        height_changed = candidate.ceiling_height_m != self.ceiling_height_m
        metadata_changed = dict(candidate.metadata) != dict(self.metadata)
        if not geometry_changed and not height_changed and not metadata_changed:
            return self
        area, perimeter = _metric_area_perimeter(
            candidate.exterior_polygon_m, candidate.interior_holes_m)
        return ProjectRoom(
            **{
                **self.__dict__,
                "exterior_polygon_m": candidate.exterior_polygon_m,
                "interior_holes_m": candidate.interior_holes_m,
                "area_m2": area,
                "perimeter_m": perimeter,
                "ceiling_height_m": candidate.ceiling_height_m,
                "metadata": candidate.metadata,
                "geometry_revision": self.geometry_revision + int(geometry_changed or height_changed),
                "downstream_placement_supported": not bool(candidate.interior_holes_m),
            }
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


@dataclass(frozen=True)
class ProjectRoomServiceSnapshot:
    """Isolated, service-instance-specific snapshot of mutable service state."""

    contract: str
    service_id: int
    rooms: dict[str, dict[str, ProjectRoom]]
    fingerprints: dict[str, dict[str, str]]
    relationships: dict[str, dict[str, Any]]
    project_key: str | None


class ProjectRoomService:
    """Own accepted rooms and their durable source/engineering relationships."""

    def __init__(self):
        self._rooms: dict[str, dict[str, ProjectRoom]] = {}
        self._fingerprints: dict[str, dict[str, str]] = {}
        self._relationships: dict[str, dict[str, Any]] = {}
        self._project_key: str | None = None
        self._transaction_depth: int = 0

    @property
    def in_transaction(self) -> bool:
        """Return True while at least one transaction savepoint is active."""
        return self._transaction_depth > 0

    def create_snapshot(self) -> ProjectRoomServiceSnapshot:
        """Capture an isolated, exact in-memory snapshot without validation."""
        memo: dict[int, Any] = {}
        return ProjectRoomServiceSnapshot(
            contract=_SNAPSHOT_CONTRACT,
            service_id=id(self),
            rooms=_clone_state_value(self._rooms, memo),
            fingerprints=_clone_state_value(self._fingerprints, memo),
            relationships=_clone_state_value(self._relationships, memo),
            project_key=self._project_key,
        )

    def restore_snapshot(self, snapshot: ProjectRoomServiceSnapshot) -> None:
        """Directly restore a previously captured in-memory snapshot."""
        if not isinstance(snapshot, ProjectRoomServiceSnapshot):
            raise ProjectRoomSnapshotError(
                "Snapshot must be a ProjectRoomServiceSnapshot."
            )
        if snapshot.contract != _SNAPSHOT_CONTRACT:
            raise ProjectRoomSnapshotError(
                f"Incompatible snapshot contract {snapshot.contract!r}."
            )
        if snapshot.service_id != id(self):
            raise ProjectRoomSnapshotError(
                "Snapshot belongs to a different ProjectRoomService instance."
            )
        if snapshot.project_key is not None and not isinstance(snapshot.project_key, str):
            raise ProjectRoomSnapshotError("Snapshot project_key must be a string or None.")
        if not isinstance(snapshot.rooms, dict):
            raise ProjectRoomSnapshotError("Snapshot rooms must be a dictionary.")
        for system_id, rooms_by_id in snapshot.rooms.items():
            if not isinstance(system_id, str) or not isinstance(rooms_by_id, dict):
                raise ProjectRoomSnapshotError("Snapshot rooms mapping is malformed.")
            for room_id, room in rooms_by_id.items():
                if not isinstance(room_id, str) or not isinstance(room, ProjectRoom):
                    raise ProjectRoomSnapshotError("Snapshot room entry is malformed.")
                if room.system_id != system_id or room.project_room_id != room_id:
                    raise ProjectRoomSnapshotError(
                        "Snapshot room keys do not match ProjectRoom identity."
                    )
        if not isinstance(snapshot.fingerprints, dict):
            raise ProjectRoomSnapshotError("Snapshot fingerprints must be a dictionary.")
        for system_id, fp_map in snapshot.fingerprints.items():
            if not isinstance(system_id, str) or not isinstance(fp_map, dict):
                raise ProjectRoomSnapshotError("Snapshot fingerprints mapping is malformed.")
            for fp_key, fp_room_id in fp_map.items():
                if not isinstance(fp_key, str) or not isinstance(fp_room_id, str):
                    raise ProjectRoomSnapshotError("Snapshot fingerprint entry is malformed.")
        if not isinstance(snapshot.relationships, dict):
            raise ProjectRoomSnapshotError("Snapshot relationships must be a dictionary.")
        for room_id, relation in snapshot.relationships.items():
            if not isinstance(room_id, str) or not isinstance(relation, dict):
                raise ProjectRoomSnapshotError("Snapshot relationship entry is malformed.")

        memo: dict[int, Any] = {}
        staged_rooms = _clone_state_value(snapshot.rooms, memo)
        staged_fingerprints = _clone_state_value(snapshot.fingerprints, memo)
        staged_relationships = _clone_state_value(snapshot.relationships, memo)

        self._rooms = staged_rooms
        self._fingerprints = staged_fingerprints
        self._relationships = staged_relationships
        self._project_key = snapshot.project_key

    @contextmanager
    def transaction(self) -> Iterator["ProjectRoomService"]:
        """Execute mutations atomically with savepoint support for nesting."""
        snapshot = self.create_snapshot()
        self._transaction_depth += 1
        try:
            yield self
        except Exception as op_exc:
            try:
                self.restore_snapshot(snapshot)
            except Exception as rollback_exc:
                _LOGGER.exception(
                    "ProjectRoomService rollback failed after %s: %s",
                    type(op_exc).__name__,
                    op_exc,
                )
                raise ProjectRoomRollbackError(op_exc, rollback_exc) from op_exc
            raise
        finally:
            self._transaction_depth -= 1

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

    def list_all_rooms(self) -> tuple[ProjectRoom, ...]:
        """Return every canonical room in stable system/ID order."""
        return tuple(
            room for system_id in sorted(self._rooms)
            for room in sorted(
                self._rooms[system_id].values(),
                key=lambda item: (item.name.casefold(), item.project_room_id)))

    @property
    def has_rooms(self) -> bool:
        return any(self._rooms.values())

    @property
    def project_key(self) -> str | None:
        return self._project_key

    def get(self, system_id: str, project_room_id: str) -> ProjectRoom | None:
        return self._rooms.get(str(system_id), {}).get(str(project_room_id))

    def find_room(self, project_room_id: str) -> ProjectRoom | None:
        """Return a canonical room by ID across all systems, if registered."""
        return self._find(project_room_id)

    def remove(self, system_id: str, project_room_id: str) -> bool:
        rooms = self._rooms.get(str(system_id), {})
        room = rooms.pop(str(project_room_id), None)
        if room is None:
            return False
        self._fingerprints.get(str(system_id), {}).pop(self._fingerprint(room), None)
        self._relationships.pop(room.project_room_id, None)
        return True

    def update_geometry(
        self, system_id: str, room_id: str, exterior, holes=(), *,
        ceiling_height_m=_UNSET, metadata: Mapping[str, Any] | None = None,
    ) -> ProjectRoom:
        """Apply accepted geometry/height and invalidate dependent approvals/results."""
        room = self.get(system_id, room_id)
        if room is None:
            raise KeyError(f"Unknown canonical room ID {room_id!r}.")
        updated = room.with_geometry(
            exterior, holes, ceiling_height_m=ceiling_height_m, metadata=metadata,
        )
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
            "designer_revision": 0, "mapping_revision": 0,
        })
        change_kind = (
            "geometry/height"
            if updated.geometry_revision != room.geometry_revision
            else "source metadata"
        )
        record["stale_reasons"] = list(dict.fromkeys(
            list(record.get("stale_reasons", [])) + [
                f"CAD room {change_kind} changed at revision {updated.geometry_revision}."]))
        designer = record.get("designer")
        if isinstance(designer, dict):
            designer["stale"] = True
            designer["stale_reason"] = (
                f"Canonical geometry changed to revision {updated.geometry_revision}.")
        record["approval"] = {"state": "STALE", "history": list(
            record.get("approval", {}).get("history", []))}
        from integration.dependency_invalidation import (
            graph_for_persistence, invalidate_downstream, mark_current,
        )
        geometry_value = {
            "project_room_id": updated.project_room_id,
            "system_id": updated.system_id,
            "exterior_polygon_m": updated.exterior_polygon_m,
            "interior_holes_m": updated.interior_holes_m,
        }
        graph = mark_current(
            graph_for_persistence(record.get("unified_dependencies")),
            "geometry", revision=updated.geometry_revision,
            input_value=geometry_value, result_value=geometry_value,
        )
        record["unified_dependencies"] = invalidate_downstream(
            graph, "geometry",
            source_revision=updated.geometry_revision,
            reason=f"Canonical geometry changed to revision {updated.geometry_revision}.",
        )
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
            "designer_revision": 0, "mapping_revision": 0,
            "dependency_results": {},
        }))

    def dependency_state(self, room_id: str) -> dict[str, dict[str, Any]]:
        """Return the normalized F5 dependency graph for a canonical room."""
        from integration.dependency_invalidation import graph_for_persistence
        return graph_for_persistence(self.relationship(room_id).get("unified_dependencies"))

    def dependency_result(
            self, room_id: str, kind: str, *, require_current: bool = True) -> Any:
        """Return the last persisted dependency result only when its node is current."""
        import copy
        if kind not in {"equipment", "diffuser", "duct", "report"}:
            raise ValueError(f"Unsupported dependency result kind: {kind!r}")
        relationship = self.relationship(room_id)
        if require_current and self.dependency_state(room_id)[kind]["status"] != "CURRENT":
            return None
        return copy.deepcopy(
            (relationship.get("dependency_results") or {}).get(kind)
        )

    def record_dependency(
            self, room_id: str, kind: str, *, revision: int,
            input_value: Any = None, result_value: Any = None,
            upstream: Mapping[str, int] | None = None) -> dict[str, Any]:
        """Persist one current Equipment/Diffuser/Duct/Report result contract."""
        import copy
        from integration.dependency_invalidation import mark_current
        record = self.relationship(room_id)
        graph = mark_current(
            record.get("unified_dependencies"), kind, revision=revision,
            input_value=input_value, result_value=result_value, upstream=upstream,
        )
        self._relationships[str(room_id)]["unified_dependencies"] = graph
        if result_value is not None:
            self._relationships[str(room_id)].setdefault("dependency_results", {})[
                str(kind)
            ] = copy.deepcopy(result_value)
        return copy.deepcopy(graph[kind])

    def invalidate_dependencies(self, room_id: str, *, source: str,
                                reason: str, source_revision: int | None = None,
                                source_status: str | None = None) -> dict[str, dict[str, Any]]:
        """Invalidate a dependency and downstream results without deleting snapshots."""
        import copy
        from integration.dependency_invalidation import graph_for_persistence, invalidate_downstream
        record = self.relationship(room_id)
        graph = invalidate_downstream(
            graph_for_persistence(record.get("unified_dependencies")), source,
            reason=reason, source_revision=source_revision,
        )
        if source_status is not None:
            from integration.dependency_invalidation import DEPENDENCY_STATUSES
            if source_status not in DEPENDENCY_STATUSES:
                raise ValueError("Unsupported dependency source status.")
            graph[source]["status"] = source_status
            graph[source]["reason"] = str(reason)
        self._relationships[str(room_id)]["unified_dependencies"] = graph
        return copy.deepcopy(graph)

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
            "designer_revision": 0, "mapping_revision": 0,
        })
        record.setdefault("mapping_revision", 0)
        changed_mapping_kinds: list[str] = []
        if "source_mappings" in updates:
            previous_mappings = record.get("source_mappings") or {}
            next_mappings = updates["source_mappings"] or {}
            if (not isinstance(previous_mappings, Mapping)
                    or not isinstance(next_mappings, Mapping)):
                raise ValueError("source_mappings must be a mapping.")
            changed_mapping_kinds = [
                str(kind)
                for kind in set(previous_mappings) | set(next_mappings)
                if _source_mapping_identity(previous_mappings.get(kind))
                != _source_mapping_identity(next_mappings.get(kind))
            ]
            mapping_revision = record["mapping_revision"]
            if (not isinstance(mapping_revision, int)
                    or isinstance(mapping_revision, bool)
                    or mapping_revision < 0):
                raise ValueError("mapping_revision must be a non-negative integer.")
            if changed_mapping_kinds:
                mapping_revision += 1
                updates["mapping_revision"] = mapping_revision
            normalized_mappings = copy.deepcopy(dict(next_mappings))
            for kind, mapping in normalized_mappings.items():
                if not isinstance(mapping, Mapping):
                    raise ValueError(f"source_mappings[{kind!r}] must be a mapping.")
                normalized_mapping = dict(mapping)
                normalized_mapping["mapping_revision"] = mapping_revision
                normalized_mappings[kind] = normalized_mapping
            updates["source_mappings"] = normalized_mappings
        approval_state = (record.get("approval") or {}).get("state")
        changed = approval_state in {"APPROVED", "VALIDATED", "STALE"} and any(
            record.get(key) != value
                      for key, value in updates.items()
                      if key not in {"stale_reasons"})
        record.update(copy.deepcopy(updates))
        if changed:
            from integration.dependency_invalidation import (
                graph_for_persistence, invalidate_downstream,
            )
            reason = "Room engineering or linked source data changed."
            graph = graph_for_persistence(
                record.get("unified_dependencies"))
            graph = invalidate_downstream(
                graph, "approval", source_revision=(
                    graph["approval"]["revision"] + 1), reason=reason)
            graph["approval"]["status"] = "STALE"
            graph["approval"]["reason"] = reason
            record["unified_dependencies"] = graph
            record["approval"] = {"state": "STALE", "history": list(
                record.get("approval", {}).get("history", []))}
            record["stale_reasons"] = list(dict.fromkeys(
                list(record.get("stale_reasons", [])) + [
                    reason]))
        for kind in changed_mapping_kinds:
            dependency = {"cad": "geometry", "hap": "hap"}.get(kind)
            mapping_removed = next_mappings.get(kind) is None
            if dependency == "geometry" or (
                dependency == "hap" and mapping_removed
            ):
                self.invalidate_dependencies(
                    room_id,
                    source=dependency,
                    reason=f"The {kind.upper()} source mapping changed.",
                    source_status=(
                        "BLOCKED" if mapping_removed else None
                    ),
                )
        return copy.deepcopy(record)

    def invalidate_source_dependency(
            self, room_id: str, *, reason: str, source_identity: str,
            import_revision: int, source_status: str = "CURRENT") -> dict[str, Any]:
        """Invalidate approval and all downstream engineering results.

        HAP re-imports are upstream dependency changes. Keep the mapping and
        historical approval evidence, but fail closed until explicit review.
        """
        import copy
        from datetime import datetime, timezone

        if self._find(room_id) is None:
            raise KeyError(f"Unknown canonical room ID {room_id!r}.")
        record = self._relationships.setdefault(str(room_id), {
            "source_mappings": {}, "engineering": None, "designer": None,
            "provenance": [], "approval": {"state": "IMPORTED", "history": []},
            "stale_reasons": [], "engineering_revision": 0,
            "designer_revision": 0, "mapping_revision": 0,
        })
        record["stale_reasons"] = list(dict.fromkeys(
            list(record.get("stale_reasons", [])) + [str(reason)]))
        record["approval"] = {"state": "STALE", "history": list(
            (record.get("approval") or {}).get("history", []))}
        record["source_revision"] = {
            "source_identity": str(source_identity),
            "import_revision": int(import_revision),
            "invalidated_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        record["downstream_results"] = {
            "status": "STALE", "reason": str(reason),
            "source_identity": str(source_identity),
            "import_revision": int(import_revision),
        }
        from integration.dependency_invalidation import graph_for_persistence, invalidate_downstream
        from integration.dependency_invalidation import fingerprint
        graph = invalidate_downstream(
            graph_for_persistence(record.get("unified_dependencies")), "hap",
            source_revision=int(import_revision), reason=str(reason),
        )
        graph["hap"]["input_fingerprint"] = fingerprint({
            "source_identity": str(source_identity),
            "import_revision": int(import_revision),
        })
        if source_status != "CURRENT":
            from integration.dependency_invalidation import DEPENDENCY_STATUSES
            if source_status not in DEPENDENCY_STATUSES:
                raise ValueError("Unsupported HAP dependency source status.")
            graph["hap"]["status"] = source_status
            graph["hap"]["reason"] = str(reason)
        record["unified_dependencies"] = graph
        designer = record.get("designer")
        if isinstance(designer, dict):
            designer["stale"] = True
            designer["stale_reason"] = str(reason)
        self._relationships[str(room_id)] = record
        return copy.deepcopy(record)

    def confirm_source_mapping(
            self, room_id: str, source_kind: str, source_id: str, *,
            source_name: str, actor: str, reason: str,
            source_system_id: str | None = None, confidence: float = 0.0,
            reasons: tuple[str, ...] = (), engineering: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        """Persist an explicit source-to-canonical mapping with audit details."""
        from datetime import datetime, timezone
        import copy
        from room_engineering.matching import is_valid_english_name

        room = self._find(room_id)
        if room is None:
            raise KeyError(f"Unknown canonical room ID {room_id!r}.")
        kind = str(source_kind or "").strip().lower()
        source_id = str(source_id or "").strip()
        actor, reason = str(actor or "").strip(), str(reason or "").strip()
        if kind not in {"cad", "hap", "designer", "manual"}:
            raise ValueError("Source kind must be CAD, HAP, Designer, or Manual.")
        if not source_id:
            raise ValueError("A stable source room ID is required.")
        if not is_valid_english_name(source_name):
            raise ValueError("INVALID_NAME: provide an English source-room replacement before mapping.")
        if not actor or not reason:
            raise ValueError("An actor and reason are required to confirm a room mapping.")
        if source_system_id is not None and str(source_system_id) != room.system_id:
            raise ValueError(
                f"Source system {source_system_id!r} does not match canonical system {room.system_id!r}.")
        score = float(confidence)
        if not math.isfinite(score) or not 0 <= score <= 1:
            raise ValueError("Mapping confidence must be between 0 and 1.")

        for other in self.list_all_rooms():
            if other.project_room_id == room_id:
                continue
            mapping = (self._relationships.get(other.project_room_id, {})
                       .get("source_mappings", {}).get(kind, {}))
            if mapping.get("status") == "confirmed" and mapping.get("source_id") == source_id:
                raise ValueError("This source room is already mapped to another canonical room.")

        record = self.relationship(room_id)
        mappings = copy.deepcopy(record.get("source_mappings") or {})
        mappings[kind] = {
            "source_id": source_id, "source_name": str(source_name),
            "source_system_id": str(source_system_id or room.system_id),
            "status": "confirmed", "confidence": score,
            "reasons": list(reasons), "geometry_revision": room.geometry_revision,
            "actor": actor, "reason": reason,
            "confirmed_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        updates: dict[str, Any] = {"source_mappings": mappings}
        if kind == "hap" and engineering is not None:
            snapshot = copy.deepcopy(dict(engineering))
            snapshot["geometry_revision"] = room.geometry_revision
            updates["engineering"] = snapshot
            provenance = list(record.get("provenance") or [])
            provenance.append({
                "source": "HAP", "source_id": source_id,
                "source_name": str(source_name), "actor": actor,
                "reason": reason, "at_utc": datetime.now(timezone.utc).isoformat(),
                "engineering": copy.deepcopy(dict(engineering)),
            })
            updates["provenance"] = provenance
        if kind == "designer":
            updates["designer"] = {
                "source_id": source_id, "canonical_room_id": room.room_id,
                "geometry_revision": room.geometry_revision,
                "status": "linked", "stale": False,
            }
        self.update_relationship(room_id, **updates)
        if kind == "hap":
            from integration.dependency_invalidation import graph_for_persistence, mark_current
            current = self.relationship(room_id)
            metadata = dict((engineering or {}).get("extraction_metadata") or {})
            import_revision = int(metadata.get("import_revision") or 0)
            current["unified_dependencies"] = mark_current(
                graph_for_persistence(current.get("unified_dependencies")), "hap",
                revision=import_revision,
                input_value=engineering or {}, result_value=engineering or {},
                upstream={"geometry": room.geometry_revision},
            )
            self._relationships[str(room_id)] = current
        return self.relationship(room_id)

    def reject_source_mapping(
            self, room_id: str, source_kind: str, source_id: str, *,
            actor: str, reason: str) -> dict[str, Any]:
        """Record a user's explicit rejection of a proposed source mapping."""
        from datetime import datetime, timezone
        import copy
        actor, reason = str(actor or "").strip(), str(reason or "").strip()
        if not actor or not reason:
            raise ValueError("An actor and rejection reason are required.")
        record = self.relationship(room_id)
        mappings = copy.deepcopy(record.get("source_mappings") or {})
        mappings[str(source_kind).lower()] = {
            "source_id": str(source_id), "status": "rejected",
            "actor": actor, "reason": reason,
            "rejected_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        return self.update_relationship(room_id, source_mappings=mappings)

    def remove_source_mapping(
            self, room_id: str, source_kind: str, *, actor: str, reason: str
    ) -> dict[str, Any]:
        """Remove an explicit source mapping while retaining an audit event."""
        from datetime import datetime, timezone
        kind = str(source_kind or "").strip().lower()
        actor, reason = str(actor or "").strip(), str(reason or "").strip()
        if kind not in {"cad", "hap", "designer", "manual"}:
            raise ValueError("Source kind must be CAD, HAP, Designer, or Manual.")
        if not actor or not reason:
            raise ValueError("An actor and removal reason are required.")
        record = self.relationship(room_id)
        mappings = copy.deepcopy(record.get("source_mappings") or {})
        removed = mappings.pop(kind, None)
        if removed is None:
            raise ValueError(f"No {kind.upper()} source mapping exists to remove.")
        provenance = list(record.get("provenance") or [])
        provenance.append({
            "source": kind.upper(),
            "event": "mapping_removed",
            "source_id": removed.get("source_id"),
            "actor": actor,
            "reason": reason,
            "at_utc": datetime.now(timezone.utc).isoformat(),
        })
        return self.update_relationship(
            room_id, source_mappings=mappings, provenance=provenance,
        )

    def validate_current(self, room_id: str, *, actor: str, reason: str) -> dict[str, Any]:
        """Clear dependency staleness only after current source data is checked."""
        from datetime import datetime, timezone
        import copy
        room = self._find(room_id)
        if room is None:
            raise KeyError(f"Unknown canonical room ID {room_id!r}.")
        actor, reason = str(actor or "").strip(), str(reason or "").strip()
        if not actor or not reason:
            raise ValueError("An actor and revalidation reason are required.")
        record = self.relationship(room_id)
        hap = (record.get("source_mappings") or {}).get("hap", {})
        engineering = record.get("engineering") or {}
        if hap.get("status") != "confirmed":
            raise ValueError("A confirmed HAP mapping is required before revalidation.")
        if hap.get("geometry_revision") != room.geometry_revision:
            raise ValueError("The HAP mapping must be reconfirmed for the current geometry revision.")
        if engineering.get("geometry_revision") != room.geometry_revision:
            raise ValueError("RoomEngineering data must be refreshed for the current geometry revision.")
        if engineering.get("validation_status") != "passed":
            raise ValueError("RoomEngineering validation must pass before revalidation.")
        history = list((record.get("approval") or {}).get("history", []))
        history.append({"state": "VALIDATED", "actor": actor, "reason": reason,
                        "geometry_revision": room.geometry_revision,
                        "at_utc": datetime.now(timezone.utc).isoformat()})
        from integration.dependency_invalidation import (
            graph_for_persistence, invalidate_downstream, mark_current,
        )
        graph = graph_for_persistence(record.get("unified_dependencies"))
        geometry_value = {
            "project_room_id": room.project_room_id,
            "system_id": room.system_id,
            "exterior_polygon_m": room.exterior_polygon_m,
            "interior_holes_m": room.interior_holes_m,
        }
        graph = mark_current(
            graph, "geometry", revision=room.geometry_revision,
            input_value=geometry_value, result_value=geometry_value)
        extraction_metadata = engineering.get("extraction_metadata") or {}
        hap_revision = hap.get(
            "source_revision", extraction_metadata.get(
                "import_revision", graph["hap"]["revision"]))
        if (not isinstance(hap_revision, int) or isinstance(hap_revision, bool)
                or hap_revision < 0):
            hap_revision = graph["hap"]["revision"]
        graph = mark_current(
            graph, "hap", revision=hap_revision,
            input_value={"mapping": hap, "engineering": engineering},
            result_value=engineering,
            upstream={"geometry": room.geometry_revision})
        approval_revision = graph["approval"]["revision"] + 1
        graph = invalidate_downstream(
            graph, "approval", source_revision=approval_revision,
            reason="Room approval revalidated; dependent results require recalculation.")
        graph = mark_current(
            graph, "approval", revision=approval_revision,
            input_value={"geometry_revision": room.geometry_revision,
                         "hap": hap, "engineering": engineering},
            result_value={"state": "VALIDATED"},
            upstream={"geometry": room.geometry_revision,
                      "hap": hap_revision})
        record["unified_dependencies"] = graph
        record["stale_reasons"] = []
        record["approval"] = {"state": "VALIDATED", "history": history}
        self._relationships[str(room_id)] = copy.deepcopy(record)
        return copy.deepcopy(record)

    def approve(self, room_id: str, *, actor: str, reason: str = "") -> dict[str, Any]:
        """Audit explicit approval after matching and validation have passed."""
        from datetime import datetime, timezone
        import copy
        room = self._find(room_id)
        if room is None:
            raise KeyError(f"Unknown canonical room ID {room_id!r}.")
        if not str(actor or "").strip() or not str(reason or "").strip():
            raise ValueError("An actor and approval reason are required.")
        record = self._relationships.setdefault(str(room_id), {
            "source_mappings": {}, "engineering": None, "designer": None,
            "provenance": [], "approval": {"state": "IMPORTED", "history": []},
            "stale_reasons": [], "engineering_revision": 0,
            "designer_revision": 0, "mapping_revision": 0,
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
        if str(hap_mapping.get("source_system_id") or room.system_id) != room.system_id:
            raise ValueError("The HAP mapping belongs to a different system.")
        if (hap_mapping.get("geometry_revision", room.geometry_revision)
                != room.geometry_revision
                or engineering.get("geometry_revision", room.geometry_revision)
                != room.geometry_revision):
            raise ValueError("Room engineering and mapping must reference the current geometry revision.")
        if record.get("stale_reasons"):
            raise ValueError("Stale room data must be reviewed before approval.")
        history = list(record.get("approval", {}).get("history", []))
        history.append({"state": "APPROVED", "actor": str(actor),
                        "reason": str(reason),
                        "at_utc": datetime.now(timezone.utc).isoformat()})
        record["approval"] = {"state": "APPROVED", "history": history}
        from integration.dependency_invalidation import (
            graph_for_persistence, invalidate_downstream, mark_current,
        )
        graph = graph_for_persistence(record.get("unified_dependencies"))
        geometry_value = {
            "project_room_id": room.project_room_id,
            "system_id": room.system_id,
            "exterior_polygon_m": room.exterior_polygon_m,
            "interior_holes_m": room.interior_holes_m,
        }
        graph = mark_current(
            graph, "geometry", revision=room.geometry_revision,
            input_value=geometry_value, result_value=geometry_value)
        hap_revision = hap_mapping.get(
            "source_revision", (engineering.get("extraction_metadata") or {}).get(
                "import_revision", graph["hap"]["revision"]))
        if (not isinstance(hap_revision, int) or isinstance(hap_revision, bool)
                or hap_revision < 0):
            hap_revision = graph["hap"]["revision"]
        graph = mark_current(
            graph, "hap", revision=hap_revision,
            input_value={"mapping": hap_mapping, "engineering": engineering},
            result_value=engineering,
            upstream={"geometry": room.geometry_revision})
        approval_revision = graph["approval"]["revision"] + 1
        graph = invalidate_downstream(
            graph, "approval", source_revision=approval_revision,
            reason="Approval changed; dependent results require recalculation.")
        record["unified_dependencies"] = mark_current(
            graph, "approval", revision=approval_revision,
            input_value={"geometry_revision": room.geometry_revision,
                         "hap": hap_mapping, "engineering": engineering},
            result_value={"state": "APPROVED"},
            upstream={"geometry": room.geometry_revision,
                      "hap": hap_revision},
        )
        return copy.deepcopy(record["approval"])

    def reject_approval(self, room_id: str, *, actor: str, reason: str) -> dict[str, Any]:
        """Audit an explicit rejection of engineering approval."""
        from datetime import datetime, timezone
        import copy
        if self._find(room_id) is None:
            raise KeyError(f"Unknown canonical room ID {room_id!r}.")
        actor, reason = str(actor or "").strip(), str(reason or "").strip()
        if not actor or not reason:
            raise ValueError("An actor and rejection reason are required.")
        record = self._relationships.setdefault(str(room_id), {
            "source_mappings": {}, "engineering": None, "designer": None,
            "provenance": [], "approval": {"state": "IMPORTED", "history": []},
            "stale_reasons": [], "engineering_revision": 0,
            "designer_revision": 0, "mapping_revision": 0,
        })
        history = list(record.get("approval", {}).get("history", []))
        history.append({"state": "REJECTED", "actor": actor, "reason": reason,
                        "at_utc": datetime.now(timezone.utc).isoformat()})
        record["approval"] = {"state": "REJECTED", "history": history}
        from integration.dependency_invalidation import graph_for_persistence, invalidate_downstream
        record["unified_dependencies"] = invalidate_downstream(
            graph_for_persistence(record.get("unified_dependencies")), "approval",
            reason=f"Approval rejected: {reason}",
        )
        record["unified_dependencies"]["approval"]["status"] = "INVALID"
        return copy.deepcopy(record["approval"])

    def is_ready_for_calculation(self, room_id: str) -> bool:
        from integration.dependency_invalidation import effective_dependency_graph
        room = self._find(room_id)
        record = self._relationships.get(str(room_id), {})
        approval = record.get("approval", {})
        engineering = record.get("engineering") or {}
        hap = (record.get("source_mappings") or {}).get("hap", {})
        try:
            graph = effective_dependency_graph(
                record.get("unified_dependencies"))
        except (AttributeError, TypeError, ValueError):
            return False
        return bool(room and room.validation_status in {"valid", "passed"}
                    and approval.get("state") == "APPROVED"
                    and not record.get("stale_reasons")
                    and engineering.get("validation_status") == "passed"
                    and hap.get("status") == "confirmed"
                    and hap.get("geometry_revision", room.geometry_revision)
                    == room.geometry_revision
                    and engineering.get("geometry_revision", room.geometry_revision)
                    == room.geometry_revision
                    and str(hap.get("source_system_id") or room.system_id)
                    == room.system_id
                    and all(graph[kind]["status"] == "CURRENT"
                            for kind in ("geometry", "hap", "approval")))

    def require_ready_for_calculation(
            self, room_id: str, *, expected_system_id: str | None = None,
            expected_project_key: str | None = None) -> ProjectRoom:
        room = self._find(room_id)
        if room is None:
            raise KeyError(f"Unknown canonical room ID {room_id!r}.")
        if expected_system_id is not None and room.system_id != str(expected_system_id):
            raise ValueError(
                f"Room {room_id!r} belongs to system {room.system_id!r}, not {expected_system_id!r}.")
        if (expected_project_key is not None
                and self._project_key != str(expected_project_key)):
            raise ValueError("Room registry belongs to a different or unsaved project context.")
        if not self.is_ready_for_calculation(room_id):
            raise ValueError(f"Room {room_id!r} is not approved and current for calculation.")
        return room

    def require_rooms_ready_for_calculation(
            self, room_ids, *, expected_system_id: str,
            expected_project_key: str | None = None) -> tuple[ProjectRoom, ...]:
        """Gate a multi-room aggregate and reject duplicate contributions."""
        ids = tuple(str(value) for value in room_ids)
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate canonical room IDs would double-count this calculation.")
        if not ids:
            raise ValueError("At least one canonical room is required for this calculation.")
        return tuple(self.require_ready_for_calculation(
            room_id, expected_system_id=expected_system_id,
            expected_project_key=expected_project_key) for room_id in ids)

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
                            "designer_revision": 0, "mapping_revision": 0,
                            "dependency_results": {},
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
        geometry_fingerprints: dict[tuple[str, str, str], str] = {}
        relationships = {}
        seen_ids = set()
        seen_hap_source_ids = set()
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
            geometry_key = (
                system_id, room.source_drawing,
                self._geometry_fingerprint(room),
            )
            duplicate_room_id = geometry_fingerprints.get(geometry_key)
            if duplicate_room_id is not None:
                raise ValueError(
                    "Persisted room geometry duplicates canonical room "
                    f"{duplicate_room_id!r} within the same system/drawing scope.")
            geometry_fingerprints[geometry_key] = room_id
            rooms_by_system.setdefault(system_id, {})[room_id] = room
            fingerprints.setdefault(system_id, {})[self._fingerprint(room)] = room_id
            relation = raw.get("relationship", {})
            if not isinstance(relation, Mapping):
                raise ValueError("Room relationship must be an object.")
            relation = copy.deepcopy(dict(relation))
            mapping_revision = relation.get("mapping_revision", 0)
            if (not isinstance(mapping_revision, int)
                    or isinstance(mapping_revision, bool)
                    or mapping_revision < 0):
                raise ValueError("Persisted mapping revision must be a non-negative integer.")
            relation["mapping_revision"] = mapping_revision
            if "unified_dependencies" in relation:
                from integration.dependency_invalidation import (
                    fingerprint, validate_dependency_graph,
                )
                try:
                    relation["unified_dependencies"] = validate_dependency_graph(
                        relation["unified_dependencies"])
                except (TypeError, ValueError) as exc:
                    raise ValueError(
                        f"Persisted unified dependencies for room {room_id!r} "
                        f"are invalid: {exc}") from exc
                geometry_dependency = relation["unified_dependencies"]["geometry"]
                if (geometry_dependency["status"] == "CURRENT"
                        and geometry_dependency["revision"] != room.geometry_revision):
                    raise ValueError(
                        f"Persisted geometry dependency revision for room {room_id!r} "
                        "does not match its canonical geometry revision.")
                if geometry_dependency["status"] == "CURRENT":
                    geometry_value = {
                        "project_room_id": room.project_room_id,
                        "system_id": room.system_id,
                        "exterior_polygon_m": room.exterior_polygon_m,
                        "interior_holes_m": room.interior_holes_m,
                    }
                    expected_fingerprint = fingerprint(geometry_value)
                    if (geometry_dependency["input_fingerprint"] is not None
                            and geometry_dependency["input_fingerprint"]
                            != expected_fingerprint):
                        raise ValueError(
                            f"Persisted geometry dependency fingerprint for room "
                            f"{room_id!r} does not match its canonical geometry.")
            source_mappings = relation.get("source_mappings") or {}
            if not isinstance(source_mappings, Mapping):
                raise ValueError("Room source_mappings must be an object.")
            normalized_mappings = {}
            for kind, mapping in source_mappings.items():
                if not isinstance(mapping, Mapping):
                    raise ValueError(
                        f"Persisted source mapping {kind!r} must be an object.")
                mapping_revision_value = mapping.get(
                    "mapping_revision", mapping_revision)
                if (not isinstance(mapping_revision_value, int)
                        or isinstance(mapping_revision_value, bool)
                        or mapping_revision_value != mapping_revision):
                    raise ValueError(
                        f"Persisted source mapping {kind!r} has a mismatched mapping revision.")
                normalized_mapping = copy.deepcopy(dict(mapping))
                normalized_mapping["mapping_revision"] = mapping_revision
                normalized_mappings[str(kind)] = normalized_mapping
            relation["source_mappings"] = normalized_mappings
            source_mappings = normalized_mappings
            hap_mapping = source_mappings.get("hap")
            if hap_mapping is not None:
                if not isinstance(hap_mapping, Mapping):
                    raise ValueError("Persisted HAP mapping must be an object.")
                hap_source_id = str(hap_mapping.get("source_id") or "").strip()
                if not hap_source_id:
                    raise ValueError("Persisted HAP mapping requires a source_id.")
                hap_status = str(hap_mapping.get("status") or "")
                if hap_status not in {"confirmed", "stale", "rejected"}:
                    raise ValueError("Persisted HAP mapping status is invalid.")
                if hap_status == "confirmed" and hap_source_id in seen_hap_source_ids:
                    raise ValueError("A confirmed HAP source room cannot map to multiple canonical rooms.")
                if hap_status == "confirmed":
                    seen_hap_source_ids.add(hap_source_id)
                source_project_id = hap_mapping.get("source_project_id")
                if (source_project_id is not None and project_key is not None
                        and str(source_project_id) != str(project_key)):
                    raise ValueError("Persisted HAP mapping belongs to another project.")
            dependency_results = relation.get("dependency_results") or {}
            if not isinstance(dependency_results, Mapping):
                raise ValueError("Room dependency_results must be an object.")
            normalized_results = {}
            for dependency_kind, dependency_result in dependency_results.items():
                if dependency_kind not in {"equipment", "diffuser", "duct", "report"}:
                    raise ValueError(
                        f"Persisted dependency result kind {dependency_kind!r} is invalid."
                    )
                if not isinstance(dependency_result, Mapping):
                    raise ValueError(
                        f"Persisted dependency result {dependency_kind!r} must be an object."
                    )
                normalized_results[str(dependency_kind)] = copy.deepcopy(
                    dict(dependency_result)
                )
            relation["dependency_results"] = normalized_results
            relationships[room_id] = relation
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
            source_id = str(
                candidate.source_identifiers.get("handle")
                or candidate.candidate_id or project_room.project_room_id)
            self._relationships[project_room.project_room_id] = {
                "source_mappings": {
                    "cad": {
                        "source_id": source_id,
                        "source_name": project_room.name,
                        "status": "accepted",
                        "geometry_revision": project_room.geometry_revision,
                        "mapping_revision": 0,
                        "source_drawing": project_room.source_drawing,
                    }
                },
                "engineering": None, "designer": None,
                "provenance": [{
                    "source": "CAD", "source_id": source_id,
                    "source_name": project_room.name,
                    "drawing": project_room.source_drawing,
                    "geometry_revision": project_room.geometry_revision,
                }],
                "approval": {"state": "IMPORTED", "history": []},
                "stale_reasons": [], "engineering_revision": 0,
                "designer_revision": 0, "mapping_revision": 0,
            }
            from integration.dependency_invalidation import (
                default_dependency_graph, mark_current,
            )
            geometry_value = {
                "project_room_id": project_room.project_room_id,
                "system_id": project_room.system_id,
                "exterior_polygon_m": project_room.exterior_polygon_m,
                "interior_holes_m": project_room.interior_holes_m,
            }
            self._relationships[project_room.project_room_id][
                "unified_dependencies"] = mark_current(
                    default_dependency_graph(), "geometry", revision=0,
                    input_value=geometry_value, result_value=geometry_value,
                )
            accepted.append(project_room)
        return AcceptanceResult(tuple(accepted), (), tuple(duplicate_ids))

    def register_mapped_room(
            self, system_id: str, project_room_id: str,
            candidate: RoomCandidate) -> ProjectRoom | None:
        """Register a room under an explicitly confirmed canonical ID.

        Normal CAD capture continues to use :meth:`accept`, which generates a
        new identity.  Synchronization adapters use this method only when the
        caller has supplied an explicit persisted ``project_room_id``; names,
        geometry, and source handles never become identity substitutes.
        """
        system_id = str(system_id or "").strip()
        project_room_id = str(project_room_id or "").strip()
        if not system_id or not project_room_id:
            raise ValueError("system_id and project_room_id are required.")
        self._validate(candidate)
        existing_room = self._find(project_room_id)
        if existing_room is not None:
            if existing_room.system_id != system_id:
                raise ValueError(
                    f"Canonical room {project_room_id!r} belongs to system "
                    f"{existing_room.system_id!r}, not {system_id!r}."
                )
            return existing_room
        fingerprint = self._candidate_fingerprint(system_id, candidate)
        existing_id = self._fingerprints.setdefault(system_id, {}).get(fingerprint)
        if existing_id is not None and existing_id != project_room_id:
            raise ValueError(
                f"Room geometry is already registered as canonical room {existing_id!r}.")
        area, perimeter = _metric_area_perimeter(
            candidate.exterior_polygon_m, candidate.interior_holes_m)
        room = ProjectRoom(
            project_room_id=project_room_id, system_id=system_id,
            name=candidate.name or "Unnamed room",
            exterior_polygon_m=candidate.exterior_polygon_m,
            interior_holes_m=candidate.interior_holes_m,
            area_m2=area, perimeter_m=perimeter,
            ceiling_height_m=candidate.ceiling_height_m,
            source=candidate.source, source_drawing=candidate.source_drawing,
            source_identifiers=candidate.source_identifiers,
            source_layers=candidate.source_layers,
            metadata=candidate.metadata,
            validation_status=candidate.validation_status,
            downstream_placement_supported=not bool(candidate.interior_holes_m),
        )
        self._rooms.setdefault(system_id, {})[project_room_id] = room
        self._fingerprints[system_id][fingerprint] = project_room_id
        source_id = str(candidate.source_identifiers.get("cad_source_room_id")
                        or candidate.source_identifiers.get("handle")
                        or candidate.candidate_id)
        self._relationships[project_room_id] = {
            "source_mappings": {"cad": {
                "source_id": source_id, "source_name": room.name,
                "status": "accepted", "geometry_revision": room.geometry_revision,
                "mapping_revision": 0,
                "source_drawing": room.source_drawing,
            }},
            "engineering": None, "designer": None,
            "provenance": [{"source": "CAD", "source_id": source_id,
                            "source_name": room.name,
                            "drawing": room.source_drawing,
                            "geometry_revision": room.geometry_revision}],
            "approval": {"state": "IMPORTED", "history": []},
            "stale_reasons": [], "engineering_revision": 0,
            "designer_revision": 0, "mapping_revision": 0,
        }
        from integration.dependency_invalidation import default_dependency_graph, mark_current
        geometry_value = {
            "project_room_id": room.project_room_id,
            "system_id": room.system_id,
            "exterior_polygon_m": room.exterior_polygon_m,
            "interior_holes_m": room.interior_holes_m,
        }
        self._relationships[project_room_id]["unified_dependencies"] = mark_current(
            default_dependency_graph(), "geometry", revision=0,
            input_value=geometry_value, result_value=geometry_value,
        )
        return room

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

    @staticmethod
    def _geometry_fingerprint(room: ProjectRoom) -> str:
        payload = {
            "exterior": room.exterior_polygon_m,
            "holes": room.interior_holes_m,
        }
        return sha256(json.dumps(payload, sort_keys=True, default=list).encode()).hexdigest()
