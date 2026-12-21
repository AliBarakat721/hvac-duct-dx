"""Typed project relationships shared by CAD, rooms, equipment, and networks.

This module defines a pure-Python, Qt-independent relationship contract and
in-memory indexes only; it does not provide persistence, CAD, UI, or validator
integration. The physical path is air terminal → terminal → node → segment:
ROOM_TERMINAL ties the air terminal to ``terminal_id`` and TERMINAL_NETWORK
continues from that same terminal ID to its node and network segments.

``system_id`` is the active project-system scope. ``source_system_id`` records
only the system claimed by an imported source and is provenance, not scope.
The contract remains ``project-relationships/v1`` because nothing has been
persisted yet and this correction amends the pre-persistence contract.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import StrEnum
import hashlib
import json
import math
from types import MappingProxyType
from typing import Any

PROJECT_RELATIONSHIPS_CONTRACT = "project-relationships/v1"


class RelationshipType(StrEnum):
    """Supported explicit relationships between project entities."""

    ROOM_INDOOR_UNIT = "room_indoor_unit"
    OUTDOOR_INDOOR_UNIT = "outdoor_indoor_unit"
    ROOM_TERMINAL = "room_terminal"
    TERMINAL_NETWORK = "terminal_network"
    CAD_SEGMENT_NETWORK = "cad_segment_network"
    ROOM_NETWORK = "room_network"
    CAD_ENTITY_ASSIGNMENT = "cad_entity_assignment"


class AirTerminalKind(StrEnum):
    """Physical air-terminal category represented by Room Designer."""

    DIFFUSER = "diffuser"
    RETURN_GRILLE = "return_grille"


class RelationshipStatus(StrEnum):
    """Review state of a relationship."""

    RESOLVED = "resolved"
    STALE = "stale"
    UNRESOLVED = "unresolved"
    AMBIGUOUS = "ambiguous"
    INVALID = "invalid"


class RelationshipSource(StrEnum):
    """Origin of a relationship decision."""

    AUTOMATIC = "automatic"
    MANUAL = "manual"
    IMPORTED = "imported"


class RelationshipSeverity(StrEnum):
    """Severity used by relationship review diagnostics."""

    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


class RelationshipContractError(ValueError):
    """Raised when a relationship payload violates the contract."""


@dataclass(frozen=True)
class RelationshipDiagnostic:
    """Stable, serializable diagnostic attached to a relationship registry."""

    code: str
    severity: RelationshipSeverity
    message: str
    relationship_id: str | None = None
    entity_id: str | None = None
    requires_review: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.severity, RelationshipSeverity):
            raise RelationshipContractError("Diagnostic severity is invalid.")
        if not str(self.code).strip() or not str(self.message).strip():
            raise RelationshipContractError("Diagnostic code and message must be non-empty.")
        if not isinstance(self.requires_review, bool):
            raise RelationshipContractError("Diagnostic requires_review must be boolean.")
        _optional_id(self.relationship_id, "relationship_id")
        _optional_id(self.entity_id, "entity_id")

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity.value,
            "message": self.message,
            "relationship_id": self.relationship_id,
            "entity_id": self.entity_id,
            "requires_review": self.requires_review,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "RelationshipDiagnostic":
        if not isinstance(payload, Mapping):
            raise RelationshipContractError("Relationship diagnostic must be an object.")
        try:
            return cls(
                str(payload["code"]),
                RelationshipSeverity(str(payload["severity"])),
                str(payload["message"]),
                _optional_id(payload.get("relationship_id")),
                _optional_id(payload.get("entity_id")),
                payload.get("requires_review", True),
            )
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, RelationshipContractError):
                raise
            raise RelationshipContractError("Invalid relationship diagnostic.") from exc


@dataclass(frozen=True)
class RelationshipStatusEvent:
    """Immutable audit record for one actual relationship status transition."""

    relationship_id: str
    previous_status: RelationshipStatus
    new_status: RelationshipStatus
    timestamp: datetime
    actor: str | None = None
    reason: str | None = None
    stale_reasons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require_id(self.relationship_id, "relationship_id")
        if not isinstance(self.previous_status, RelationshipStatus) or not isinstance(
            self.new_status, RelationshipStatus
        ):
            raise RelationshipContractError("Status event statuses must be supported values.")
        if self.previous_status is self.new_status:
            raise RelationshipContractError("Status events must represent an actual transition.")
        if not isinstance(self.timestamp, datetime):
            raise RelationshipContractError("Status event timestamp must be a datetime.")
        if self.timestamp.tzinfo is None or self.timestamp.utcoffset() is None:
            raise RelationshipContractError("Status event timestamp must be timezone-aware.")
        object.__setattr__(self, "timestamp", self.timestamp.astimezone(timezone.utc))
        _optional_id(self.actor, "actor")
        _optional_id(self.reason, "reason")
        if not isinstance(self.stale_reasons, (list, tuple)) or isinstance(
            self.stale_reasons, (str, bytes)
        ):
            raise RelationshipContractError("Status event stale_reasons must be an array.")
        reasons = tuple(self.stale_reasons)
        if any(not isinstance(item, str) or not item.strip() for item in reasons):
            raise RelationshipContractError(
                "Status event stale_reasons must contain non-empty strings."
            )
        object.__setattr__(self, "stale_reasons", reasons)
        if self.new_status is RelationshipStatus.STALE and not reasons:
            raise RelationshipContractError(
                "Stale status events require at least one stale reason."
            )
        if self.new_status is RelationshipStatus.RESOLVED and (not self.actor or not self.reason):
            raise RelationshipContractError(
                "Resolving a relationship requires non-empty actor and reason."
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "relationship_id": self.relationship_id,
            "previous_status": self.previous_status.value,
            "new_status": self.new_status.value,
            "timestamp": self.timestamp.isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "actor": self.actor,
            "reason": self.reason,
            "stale_reasons": list(self.stale_reasons),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "RelationshipStatusEvent":
        if not isinstance(payload, Mapping):
            raise RelationshipContractError("Relationship status event must be an object.")
        try:
            timestamp_value = payload["timestamp"]
            if not isinstance(timestamp_value, str):
                raise RelationshipContractError("Status event timestamp must be an ISO string.")
            timestamp = datetime.fromisoformat(timestamp_value.replace("Z", "+00:00"))
            stale_reasons = payload.get("stale_reasons", [])
            if not isinstance(stale_reasons, (list, tuple)) or isinstance(
                stale_reasons, (str, bytes)
            ):
                raise RelationshipContractError("Status event stale_reasons must be an array.")
            return cls(
                relationship_id=payload["relationship_id"],
                previous_status=RelationshipStatus(payload["previous_status"]),
                new_status=RelationshipStatus(payload["new_status"]),
                timestamp=timestamp,
                actor=payload.get("actor"),
                reason=payload.get("reason"),
                stale_reasons=tuple(stale_reasons),
            )
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, RelationshipContractError):
                raise
            raise RelationshipContractError("Invalid relationship status event.") from exc


@dataclass(frozen=True)
class ProjectRelationship:
    """One explicit relationship between canonical and source entities."""

    relationship_id: str
    relationship_type: RelationshipType
    status: RelationshipStatus = RelationshipStatus.RESOLVED
    source: RelationshipSource = RelationshipSource.MANUAL
    room_id: str | None = None
    indoor_unit_id: str | None = None
    component_id: str | None = None
    cad_handle: str | None = None
    imported_room_id: str | None = None
    source_system_id: str | None = None
    system_id: str | None = None
    network_id: str | None = None
    terminal_id: str | None = None
    air_terminal_id: str | None = None
    air_terminal_kind: AirTerminalKind | None = None
    node_id: str | None = None
    segment_ids: tuple[str, ...] = ()
    geometry_signature: str | None = None
    room_geometry_revision: int | None = None
    mapping_revision: int | None = None
    import_fingerprint: str | None = None
    actor: str | None = None
    reason: str | None = None
    stale_reasons: tuple[str, ...] = ()
    status_history: tuple[RelationshipStatusEvent, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.segment_ids, (list, tuple)) or isinstance(
            self.segment_ids, (str, bytes)
        ):
            raise RelationshipContractError("segment_ids and stale_reasons must be arrays.")
        if not isinstance(self.stale_reasons, (list, tuple)) or isinstance(
            self.stale_reasons, (str, bytes)
        ):
            raise RelationshipContractError("segment_ids and stale_reasons must be arrays.")
        try:
            segments = tuple(self.segment_ids)
            stale = tuple(self.stale_reasons)
        except TypeError as exc:
            raise RelationshipContractError(
                "segment_ids and stale_reasons must be arrays."
            ) from exc
        object.__setattr__(self, "segment_ids", segments)
        object.__setattr__(self, "stale_reasons", stale)
        if not isinstance(self.status_history, (list, tuple)) or isinstance(
            self.status_history, (str, bytes)
        ):
            raise RelationshipContractError("status_history must be an array.")
        history = tuple(self.status_history)
        if any(not isinstance(event, RelationshipStatusEvent) for event in history):
            raise RelationshipContractError(
                "status_history entries must be RelationshipStatusEvent values."
            )
        object.__setattr__(self, "status_history", history)
        if not isinstance(self.metadata, Mapping):
            raise RelationshipContractError("metadata must be a mapping.")
        object.__setattr__(self, "metadata", _freeze_json(self.metadata, "metadata"))
        self.validate()

    @classmethod
    def create(cls, relationship_type: RelationshipType, **fields: Any) -> "ProjectRelationship":
        """Create a relationship with a deterministic ID derived from endpoints."""
        rel_type = _enum(RelationshipType, relationship_type, "relationship_type")
        identity_names = _identity_field_names(rel_type)
        identity = {name: fields[name] for name in identity_names if name in fields}
        return cls(derive_relationship_id(rel_type, **identity), rel_type, **fields)

    def validate(self) -> None:
        _require_id(self.relationship_id, "relationship_id")
        for enum_type, value, name in (
            (RelationshipType, self.relationship_type, "relationship_type"),
            (RelationshipStatus, self.status, "status"),
            (RelationshipSource, self.source, "source"),
        ):
            if not isinstance(value, enum_type):
                raise RelationshipContractError(f"{name} must be a supported {enum_type.__name__}.")
        if self.air_terminal_kind is not None and not isinstance(
            self.air_terminal_kind, AirTerminalKind
        ):
            raise RelationshipContractError(
                "air_terminal_kind must be a supported AirTerminalKind or null."
            )
        id_fields = (
            "room_id",
            "indoor_unit_id",
            "component_id",
            "cad_handle",
            "imported_room_id",
            "source_system_id",
            "system_id",
            "network_id",
            "terminal_id",
            "air_terminal_id",
            "node_id",
            "geometry_signature",
            "import_fingerprint",
            "actor",
            "reason",
        )
        for name in id_fields:
            _optional_id(getattr(self, name), name)
        if (self.air_terminal_id is None) != (self.air_terminal_kind is None):
            raise RelationshipContractError(
                "air_terminal_id and air_terminal_kind must both be set or both be null."
            )
        if len(self.segment_ids) != len(set(self.segment_ids)):
            raise RelationshipContractError("segment_ids must be unique within a relationship.")
        for value in self.segment_ids:
            _require_id(value, "segment_ids entry")
        for name in ("room_geometry_revision", "mapping_revision"):
            value = getattr(self, name)
            if value is not None and (
                not isinstance(value, int) or isinstance(value, bool) or value < 0
            ):
                raise RelationshipContractError(f"{name} must be a non-negative integer or null.")
        if self.status is RelationshipStatus.STALE and not self.stale_reasons:
            raise RelationshipContractError(
                "Stale relationships require at least one stale reason."
            )
        if any(not isinstance(item, str) or not item.strip() for item in self.stale_reasons):
            raise RelationshipContractError("stale_reasons must contain non-empty strings.")
        if self.status is RelationshipStatus.RESOLVED and self.stale_reasons:
            raise RelationshipContractError("Resolved relationships cannot contain stale reasons.")
        previous_event: RelationshipStatusEvent | None = None
        for event in self.status_history:
            if event.relationship_id != self.relationship_id:
                raise RelationshipContractError(
                    "Status history relationship_id must match its relationship."
                )
            if previous_event is not None:
                if event.previous_status is not previous_event.new_status:
                    raise RelationshipContractError(
                        "Status history transitions must be contiguous."
                    )
                if event.timestamp < previous_event.timestamp:
                    raise RelationshipContractError("Status history timestamps must be ordered.")
            previous_event = event
        if self.status_history and self.status_history[-1].new_status is not self.status:
            raise RelationshipContractError(
                "The last status history event must match the relationship status."
            )
        if self.source is RelationshipSource.MANUAL and (
            not isinstance(self.actor, str)
            or not self.actor.strip()
            or not isinstance(self.reason, str)
            or not self.reason.strip()
        ):
            raise RelationshipContractError(
                "Manual relationships require non-empty actor and reason."
            )

        required = {
            RelationshipType.ROOM_INDOOR_UNIT: ("room_id", "indoor_unit_id", "system_id"),
            RelationshipType.OUTDOOR_INDOOR_UNIT: ("component_id", "indoor_unit_id", "system_id"),
            RelationshipType.ROOM_TERMINAL: (
                "room_id",
                "system_id",
                "terminal_id",
                "air_terminal_id",
                "air_terminal_kind",
            ),
            RelationshipType.TERMINAL_NETWORK: ("terminal_id", "network_id", "node_id"),
            RelationshipType.CAD_SEGMENT_NETWORK: ("network_id", "cad_handle"),
            RelationshipType.ROOM_NETWORK: ("room_id", "network_id", "system_id"),
        }
        for name in required.get(self.relationship_type, ()):
            _require_id(getattr(self, name), name)
        if self.relationship_type is RelationshipType.CAD_SEGMENT_NETWORK and not self.segment_ids:
            raise RelationshipContractError(
                "cad_segment_network relationships require at least one segment_id."
            )
        if self.relationship_type is RelationshipType.CAD_ENTITY_ASSIGNMENT:
            if not self.cad_handle:
                raise RelationshipContractError(
                    "cad_entity_assignment relationships require cad_handle."
                )
            targets = (
                (self.room_id is not None)
                + (self.terminal_id is not None)
                + (self.node_id is not None)
                + bool(self.segment_ids)
            )
            if targets != 1:
                raise RelationshipContractError(
                    "cad_entity_assignment relationships require exactly one target entity."
                )

    def to_dict(self) -> dict[str, Any]:
        return {
            "relationship_id": self.relationship_id,
            "relationship_type": self.relationship_type.value,
            "status": self.status.value,
            "source": self.source.value,
            "room_id": self.room_id,
            "indoor_unit_id": self.indoor_unit_id,
            "component_id": self.component_id,
            "cad_handle": self.cad_handle,
            "imported_room_id": self.imported_room_id,
            "source_system_id": self.source_system_id,
            "system_id": self.system_id,
            "network_id": self.network_id,
            "terminal_id": self.terminal_id,
            "air_terminal_id": self.air_terminal_id,
            "air_terminal_kind": self.air_terminal_kind.value if self.air_terminal_kind else None,
            "node_id": self.node_id,
            "segment_ids": list(self.segment_ids),
            "geometry_signature": self.geometry_signature,
            "room_geometry_revision": self.room_geometry_revision,
            "mapping_revision": self.mapping_revision,
            "import_fingerprint": self.import_fingerprint,
            "actor": self.actor,
            "reason": self.reason,
            "stale_reasons": list(self.stale_reasons),
            "status_history": [event.to_dict() for event in self.status_history],
            "metadata": _thaw_json(self.metadata),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ProjectRelationship":
        if not isinstance(payload, Mapping):
            raise RelationshipContractError("Project relationship must be an object.")
        try:
            segments, stale = payload.get("segment_ids", []), payload.get("stale_reasons", [])
            history = payload.get("status_history", [])
            if (
                not isinstance(segments, (list, tuple))
                or isinstance(segments, (str, bytes))
                or not isinstance(stale, (list, tuple))
                or isinstance(stale, (str, bytes))
            ):
                raise RelationshipContractError("segment_ids and stale_reasons must be arrays.")
            if not isinstance(history, (list, tuple)) or isinstance(history, (str, bytes)):
                raise RelationshipContractError("status_history must be an array.")
            kind = payload.get("air_terminal_kind")
            return cls(
                relationship_id=payload["relationship_id"],
                relationship_type=RelationshipType(payload["relationship_type"]),
                status=RelationshipStatus(payload["status"]),
                source=RelationshipSource(payload["source"]),
                room_id=payload.get("room_id"),
                indoor_unit_id=payload.get("indoor_unit_id"),
                component_id=payload.get("component_id"),
                cad_handle=payload.get("cad_handle"),
                imported_room_id=payload.get("imported_room_id"),
                source_system_id=payload.get("source_system_id"),
                system_id=payload.get("system_id"),
                network_id=payload.get("network_id"),
                terminal_id=payload.get("terminal_id"),
                air_terminal_id=payload.get("air_terminal_id"),
                air_terminal_kind=AirTerminalKind(kind) if kind is not None else None,
                node_id=payload.get("node_id"),
                segment_ids=tuple(segments),
                geometry_signature=payload.get("geometry_signature"),
                room_geometry_revision=payload.get("room_geometry_revision"),
                mapping_revision=payload.get("mapping_revision"),
                import_fingerprint=payload.get("import_fingerprint"),
                actor=payload.get("actor"),
                reason=payload.get("reason"),
                stale_reasons=tuple(stale),
                status_history=tuple(RelationshipStatusEvent.from_dict(item) for item in history),
                metadata=payload.get("metadata", {}),
            )
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, RelationshipContractError):
                raise
            raise RelationshipContractError(f"Invalid project relationship: {exc}") from exc


class ProjectRelationshipRegistry:
    """Immutable-style relationship collection with deterministic indexes."""

    def __init__(
        self,
        relationships: Iterable[ProjectRelationship] = (),
        *,
        project_key: str | None = None,
        diagnostics: Iterable[RelationshipDiagnostic] = (),
    ) -> None:
        normalized = tuple(sorted(relationships, key=lambda item: item.relationship_id))
        self._validate_unique(normalized)
        self._relationships = normalized
        self._by_id = {x.relationship_id: x for x in normalized}
        self._by_room = _index(normalized, lambda x: x.room_id)
        self._by_system = _index(normalized, lambda x: x.system_id)
        self._by_indoor_unit = _index(normalized, lambda x: x.indoor_unit_id)
        self._by_component = _index(normalized, lambda x: x.component_id)
        self._by_air_terminal = _index(normalized, lambda x: x.air_terminal_id)
        self._by_cad_handle = _index(normalized, lambda x: x.cad_handle)
        self._by_network = _index(normalized, lambda x: x.network_id)
        self._by_terminal = _index(normalized, lambda x: x.terminal_id)
        self._by_node = _index(normalized, lambda x: x.node_id)
        self._by_segment = _index_many(normalized, lambda x: x.segment_ids)
        if project_key is not None and not isinstance(project_key, str):
            raise RelationshipContractError("project_key must be a string or null.")
        if project_key is not None and not project_key.strip():
            raise RelationshipContractError("project_key must be non-empty when supplied.")
        self._project_key = project_key
        severity_rank = {
            RelationshipSeverity.ERROR: 0,
            RelationshipSeverity.WARNING: 1,
            RelationshipSeverity.INFO: 2,
        }
        self._diagnostics = tuple(
            sorted(
                diagnostics,
                key=lambda x: (
                    severity_rank[x.severity],
                    x.code,
                    x.relationship_id or "",
                    x.entity_id or "",
                ),
            )
        )

    @staticmethod
    def _validate_unique(relationships: tuple[ProjectRelationship, ...]) -> None:
        seen_ids: dict[str, ProjectRelationship] = {}
        identities: dict[tuple[Any, ...], ProjectRelationship] = {}
        indoor_unit_systems: dict[str, str] = {}
        for rel in relationships:
            if rel.relationship_type is RelationshipType.ROOM_INDOOR_UNIT:
                unit_id = rel.indoor_unit_id
                system_id = rel.system_id
                previous_system = indoor_unit_systems.get(unit_id)
                if previous_system is not None and previous_system != system_id:
                    raise RelationshipContractError(
                        f"Indoor Unit {unit_id!r} cannot be assigned to systems "
                        f"{previous_system!r} and {system_id!r}."
                    )
                indoor_unit_systems[unit_id] = system_id
            previous = seen_ids.get(rel.relationship_id)
            if previous:
                raise RelationshipContractError(
                    f"Duplicate relationship ID {previous.relationship_id!r} and "
                    f"{rel.relationship_id!r}."
                )
            seen_ids[rel.relationship_id] = rel
            for key in relationship_semantic_keys(rel):
                previous = identities.get(key)
                if previous:
                    if key[1] == "segment_id":
                        raise RelationshipContractError(
                            f"Conflicting relationships {previous.relationship_id!r} and "
                            f"{rel.relationship_id!r} for segment ID {key[-1]!r}."
                        )
                    raise RelationshipContractError(
                        f"Conflicting relationships {previous.relationship_id!r} and "
                        f"{rel.relationship_id!r} for key {key!r}."
                    )
                identities[key] = rel

    @property
    def project_key(self) -> str | None:
        return self._project_key

    @property
    def relationships(self) -> tuple[ProjectRelationship, ...]:
        return self._relationships

    @property
    def diagnostics(self) -> tuple[RelationshipDiagnostic, ...]:
        return self._diagnostics

    def get(self, relationship_id: str) -> ProjectRelationship | None:
        return self._by_id.get(str(relationship_id))

    def for_room(self, value: str) -> tuple[ProjectRelationship, ...]:
        return self._by_room.get(str(value), ())

    def for_system(self, value: str) -> tuple[ProjectRelationship, ...]:
        return self._by_system.get(str(value), ())

    def for_indoor_unit(self, value: str) -> tuple[ProjectRelationship, ...]:
        return self._by_indoor_unit.get(str(value), ())

    def for_component(self, value: str) -> tuple[ProjectRelationship, ...]:
        return self._by_component.get(str(value), ())

    def for_air_terminal(self, value: str) -> tuple[ProjectRelationship, ...]:
        return self._by_air_terminal.get(str(value), ())

    def for_cad_handle(self, value: str) -> tuple[ProjectRelationship, ...]:
        return self._by_cad_handle.get(str(value), ())

    def for_network(self, value: str) -> tuple[ProjectRelationship, ...]:
        return self._by_network.get(str(value), ())

    def for_terminal(self, value: str) -> tuple[ProjectRelationship, ...]:
        return self._by_terminal.get(str(value), ())

    def for_node(self, value: str) -> tuple[ProjectRelationship, ...]:
        return self._by_node.get(str(value), ())

    def for_segment(self, value: str) -> tuple[ProjectRelationship, ...]:
        return self._by_segment.get(str(value), ())

    def with_relationship(self, rel: ProjectRelationship) -> "ProjectRelationshipRegistry":
        if rel.relationship_id in self._by_id:
            raise RelationshipContractError(
                f"Relationship ID {rel.relationship_id!r} already exists; use with_replaced()."
            )
        return self._new((*self._relationships, rel))

    def with_replaced(self, rel: ProjectRelationship) -> "ProjectRelationshipRegistry":
        if rel.relationship_id not in self._by_id:
            raise RelationshipContractError(f"Unknown relationship ID {rel.relationship_id!r}.")
        return self._new(
            tuple(
                rel if x.relationship_id == rel.relationship_id else x for x in self._relationships
            )
        )

    def without(self, relationship_id: str) -> "ProjectRelationshipRegistry":
        """Return a copy without an ID and its attached diagnostics."""
        if relationship_id not in self._by_id:
            raise RelationshipContractError(f"Unknown relationship ID {relationship_id!r}.")
        return ProjectRelationshipRegistry(
            (x for x in self._relationships if x.relationship_id != relationship_id),
            project_key=self._project_key,
            diagnostics=(
                item for item in self._diagnostics if item.relationship_id != relationship_id
            ),
        )

    def with_status(
        self,
        relationship_id: str,
        status: RelationshipStatus,
        *,
        stale_reasons: Iterable[str] = (),
        actor: str | None = None,
        reason: str | None = None,
        timestamp: datetime | None = None,
    ) -> "ProjectRelationshipRegistry":
        """Return a validated copy, appending an event only for a real transition.

        Repeating the current status is idempotent and does not add history. The
        optional timestamp is useful for deterministic imports and tests; every
        stored event normalizes it to UTC. Transition actor/reason values belong
        to the event and do not overwrite the relationship's original provenance.
        """
        rel = self._by_id.get(relationship_id)
        if rel is None:
            raise RelationshipContractError(f"Unknown relationship ID {relationship_id!r}.")
        next_stale_reasons = tuple(stale_reasons)
        if status is rel.status and status is RelationshipStatus.STALE and not next_stale_reasons:
            next_stale_reasons = rel.stale_reasons
        if (
            status is RelationshipStatus.RESOLVED
            and rel.status is not RelationshipStatus.RESOLVED
            and (not actor or not actor.strip() or not reason or not reason.strip())
        ):
            raise RelationshipContractError(
                "Resolving a relationship requires non-empty actor and reason."
            )
        updates: dict[str, Any] = {"status": status, "stale_reasons": next_stale_reasons}
        if status is not rel.status:
            event_stale_reasons = next_stale_reasons or rel.stale_reasons
            event = RelationshipStatusEvent(
                relationship_id=rel.relationship_id,
                previous_status=rel.status,
                new_status=status,
                timestamp=timestamp if timestamp is not None else datetime.now(timezone.utc),
                actor=actor,
                reason=reason,
                stale_reasons=event_stale_reasons,
            )
            updates["status_history"] = (*rel.status_history, event)
        updated = replace(rel, **updates)
        if updated == rel:
            return self
        return self.with_replaced(updated)

    def with_diagnostics(
        self, diagnostics: Iterable[RelationshipDiagnostic]
    ) -> "ProjectRelationshipRegistry":
        return ProjectRelationshipRegistry(
            self._relationships, project_key=self._project_key, diagnostics=diagnostics
        )

    def _new(self, relationships: Iterable[ProjectRelationship]) -> "ProjectRelationshipRegistry":
        return ProjectRelationshipRegistry(
            relationships, project_key=self._project_key, diagnostics=self._diagnostics
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract": PROJECT_RELATIONSHIPS_CONTRACT,
            "project_key": self._project_key,
            "relationships": [x.to_dict() for x in self._relationships],
            "diagnostics": [x.to_dict() for x in self._diagnostics],
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ProjectRelationshipRegistry":
        if (
            not isinstance(payload, Mapping)
            or payload.get("contract") != PROJECT_RELATIONSHIPS_CONTRACT
        ):
            raise RelationshipContractError("Unsupported project relationship contract.")
        relationships, diagnostics = (
            payload.get("relationships", []),
            payload.get("diagnostics", []),
        )
        if not isinstance(relationships, list) or not isinstance(diagnostics, list):
            raise RelationshipContractError("relationships and diagnostics must be arrays.")
        return cls(
            (ProjectRelationship.from_dict(x) for x in relationships),
            project_key=payload.get("project_key"),
            diagnostics=(RelationshipDiagnostic.from_dict(x) for x in diagnostics),
        )

    @classmethod
    def empty(cls, *, project_key: str | None = None) -> "ProjectRelationshipRegistry":
        return cls(project_key=project_key)


def derive_relationship_id(relationship_type: RelationshipType, **identity_fields: Any) -> str:
    """Derive a stable ID from relationship type and canonical identity fields."""
    rel_type = _enum(RelationshipType, relationship_type, "relationship_type")
    expected = _identity_field_names(rel_type)
    missing = tuple(name for name in expected if name not in identity_fields)
    unexpected = tuple(name for name in identity_fields if name not in expected)
    if missing:
        raise RelationshipContractError(
            f"{rel_type.value} identity requires fields: {', '.join(missing)}."
        )
    if unexpected:
        raise RelationshipContractError(
            f"{rel_type.value} identity does not support fields: {', '.join(unexpected)}."
        )

    identity: dict[str, Any] = {}
    for name in expected:
        value = identity_fields[name]
        if name == "segment_ids":
            if not isinstance(value, (list, tuple)) or isinstance(value, (str, bytes)):
                raise RelationshipContractError("segment_ids identity must be an array.")
            segments = tuple(_require_id(item, "segment_ids entry") for item in value)
            if not segments or len(segments) != len(set(segments)):
                raise RelationshipContractError(
                    "segment_ids identity must contain unique, non-empty identifiers."
                )
            identity[name] = sorted(segments)
        elif name == "air_terminal_kind":
            identity[name] = _enum(AirTerminalKind, value, name)
        else:
            identity[name] = _require_id(value, name)

    normalized = _canonical(identity)
    encoded = json.dumps(
        normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return f"{rel_type.value}:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def _identity_field_names(relationship_type: RelationshipType) -> tuple[str, ...]:
    """Return stable semantic identity fields for deterministic ID creation."""
    return {
        RelationshipType.ROOM_INDOOR_UNIT: ("room_id", "indoor_unit_id", "system_id"),
        RelationshipType.OUTDOOR_INDOOR_UNIT: ("indoor_unit_id",),
        RelationshipType.ROOM_TERMINAL: ("air_terminal_id", "air_terminal_kind", "terminal_id"),
        RelationshipType.TERMINAL_NETWORK: ("terminal_id",),
        RelationshipType.CAD_SEGMENT_NETWORK: ("network_id", "segment_ids", "cad_handle"),
        RelationshipType.ROOM_NETWORK: ("room_id", "network_id"),
        RelationshipType.CAD_ENTITY_ASSIGNMENT: ("cad_handle",),
    }[relationship_type]


def _canonical(value: Any) -> Any:
    """Normalize nested identity values for canonical JSON encoding."""
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise RelationshipContractError("Identity object keys must be strings.")
            result[key] = _canonical(item)
        return result
    if isinstance(value, (list, tuple)):
        return [_canonical(v) for v in value]
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    raise RelationshipContractError("Identity fields must contain finite JSON-compatible values.")


def _freeze_json(value: Any, path: str, active: set[int] | None = None) -> Any:
    """Recursively freeze JSON values, rejecting cycles and non-JSON values."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise RelationshipContractError(f"{path} must not contain NaN or Infinity.")
        return value

    active = set() if active is None else active
    if isinstance(value, Mapping):
        identity = id(value)
        if identity in active:
            raise RelationshipContractError(f"{path} must not contain cyclic values.")
        active.add(identity)
        try:
            frozen: dict[str, Any] = {}
            for key, item in value.items():
                if not isinstance(key, str):
                    raise RelationshipContractError(f"{path} keys must be strings.")
                frozen[key] = _freeze_json(item, f"{path}.{key}", active)
            return MappingProxyType(frozen)
        finally:
            active.remove(identity)

    if isinstance(value, (list, tuple)):
        identity = id(value)
        if identity in active:
            raise RelationshipContractError(f"{path} must not contain cyclic values.")
        active.add(identity)
        try:
            return tuple(
                _freeze_json(item, f"{path}[{index}]", active) for index, item in enumerate(value)
            )
        finally:
            active.remove(identity)

    raise RelationshipContractError(f"{path} must contain JSON-compatible values.")


def _thaw_json(value: Any) -> Any:
    """Return detached, mutable JSON-compatible dictionaries and arrays."""
    if isinstance(value, Mapping):
        return {key: _thaw_json(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw_json(item) for item in value]
    return value


def relationship_semantic_keys(rel: ProjectRelationship) -> tuple[tuple[Any, ...], ...]:
    """Return semantic exclusivity keys for a relationship."""
    t = rel.relationship_type
    keys: list[tuple[Any, ...]] = []
    if t is RelationshipType.ROOM_INDOOR_UNIT:
        keys.append((t, "room_indoor_unit", rel.room_id, rel.indoor_unit_id, rel.system_id))
    elif t is RelationshipType.OUTDOOR_INDOOR_UNIT:
        keys.append((t, "indoor_unit_id", rel.indoor_unit_id))
    elif t is RelationshipType.ROOM_TERMINAL:
        keys.extend(
            (
                (t, "air_terminal", rel.air_terminal_id, rel.air_terminal_kind),
                (t, "terminal_id", rel.terminal_id),
            )
        )
    elif t is RelationshipType.TERMINAL_NETWORK:
        keys.append((t, "terminal_id", rel.terminal_id))
    elif t is RelationshipType.CAD_SEGMENT_NETWORK:
        keys.extend((t, "segment_id", segment) for segment in rel.segment_ids)
        keys.append((t, "cad_handle", rel.cad_handle))
    elif t is RelationshipType.ROOM_NETWORK:
        keys.append((t, "room_network", rel.room_id, rel.network_id))
    elif t is RelationshipType.CAD_ENTITY_ASSIGNMENT:
        keys.append((t, "cad_handle", rel.cad_handle))
    return tuple(keys)


def _enum(enum_type, value, name):
    """Coerce an enum value or raise a contract error."""
    if isinstance(value, enum_type):
        return value
    try:
        return enum_type(value)
    except (TypeError, ValueError) as exc:
        raise RelationshipContractError(f"{name} is invalid.") from exc


def _require_id(value: Any, label: str) -> str:
    """Validate and return a required non-empty identifier."""
    if not isinstance(value, str) or not value.strip():
        raise RelationshipContractError(f"{label} must be a non-empty string.")
    return value


def _optional_id(value: Any, label: str = "identifier") -> str | None:
    """Validate and return an optional non-empty identifier."""
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise RelationshipContractError(f"{label} must be a non-empty string or null.")
    return value


def _index(relationships, key):
    """Build an index from one optional identity value per relationship."""
    values: dict[str, list[ProjectRelationship]] = {}
    for rel in relationships:
        value = key(rel)
        if value is not None:
            values.setdefault(value, []).append(rel)
    return {k: tuple(v) for k, v in values.items()}


def _index_many(relationships, key):
    """Build an index from multiple identity values per relationship."""
    values: dict[str, list[ProjectRelationship]] = {}
    for rel in relationships:
        for value in key(rel):
            values.setdefault(value, []).append(rel)
    return {k: tuple(v) for k, v in values.items()}


__all__ = [
    "PROJECT_RELATIONSHIPS_CONTRACT",
    "AirTerminalKind",
    "ProjectRelationship",
    "ProjectRelationshipRegistry",
    "RelationshipContractError",
    "RelationshipDiagnostic",
    "RelationshipSeverity",
    "RelationshipSource",
    "RelationshipStatus",
    "RelationshipStatusEvent",
    "RelationshipType",
    "derive_relationship_id",
    "relationship_semantic_keys",
]
