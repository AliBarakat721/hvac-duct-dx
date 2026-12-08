"""Typed project relationships shared by CAD, rooms, equipment, and networks.

This module is the first P2 integration slice.  It defines the relationship
contract and deterministic in-memory indexes only; CAD conversion, network
validation, and project persistence adapters consume this contract in later
slices.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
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


class RelationshipStatus(StrEnum):
    """Review state of a persisted relationship."""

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
    """Raised when a relationship payload violates the P2 contract."""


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
        if not str(self.code).strip():
            raise RelationshipContractError("Diagnostic code must be non-empty.")
        if not str(self.message).strip():
            raise RelationshipContractError("Diagnostic message must be non-empty.")
        if not isinstance(self.requires_review, bool):
            raise RelationshipContractError("Diagnostic requires_review must be boolean.")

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
            severity = RelationshipSeverity(str(payload["severity"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise RelationshipContractError("Relationship diagnostic severity is invalid.") from exc
        try:
            return cls(
                code=str(payload["code"]),
                severity=severity,
                message=str(payload["message"]),
                relationship_id=_optional_id(payload.get("relationship_id")),
                entity_id=_optional_id(payload.get("entity_id")),
                requires_review=payload.get("requires_review", True),
            )
        except KeyError as exc:
            raise RelationshipContractError("Relationship diagnostic is missing a required field.") from exc


@dataclass(frozen=True)
class ProjectRelationship:
    """One explicit relationship between canonical and source entities.

    Identifiers are intentionally optional at the dataclass level because each
    relationship type has a different required subset.  ``validate`` applies
    the type-specific contract and is called by construction and deserialization.
    """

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
    network_id: str | None = None
    terminal_id: str | None = None
    node_id: str | None = None
    segment_ids: tuple[str, ...] = ()
    geometry_signature: str | None = None
    room_geometry_revision: int | None = None
    mapping_revision: int | None = None
    import_fingerprint: str | None = None
    actor: str | None = None
    reason: str | None = None
    stale_reasons: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "segment_ids", tuple(str(item) for item in self.segment_ids))
        object.__setattr__(self, "stale_reasons", tuple(str(item) for item in self.stale_reasons))
        object.__setattr__(self, "metadata", dict(self.metadata))
        self.validate()

    def validate(self) -> None:
        """Validate identifier shape and relationship-type requirements."""
        _require_id(self.relationship_id, "relationship_id")
        if not isinstance(self.relationship_type, RelationshipType):
            raise RelationshipContractError("relationship_type must be a supported RelationshipType.")
        if not isinstance(self.status, RelationshipStatus):
            raise RelationshipContractError("status must be a supported RelationshipStatus.")
        if not isinstance(self.source, RelationshipSource):
            raise RelationshipContractError("source must be a supported RelationshipSource.")
        for name in (
            "room_id", "indoor_unit_id", "component_id", "cad_handle", "imported_room_id",
            "source_system_id", "network_id", "terminal_id", "node_id", "geometry_signature",
            "import_fingerprint", "actor", "reason",
        ):
            _optional_id(getattr(self, name), name)
        if len(self.segment_ids) != len(set(self.segment_ids)):
            raise RelationshipContractError("segment_ids must be unique within a relationship.")
        for segment_id in self.segment_ids:
            _require_id(segment_id, "segment_ids entry")
        for name in ("room_geometry_revision", "mapping_revision"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
                raise RelationshipContractError(f"{name} must be a non-negative integer or null.")
        if self.status is RelationshipStatus.STALE and not self.stale_reasons:
            raise RelationshipContractError("Stale relationships require at least one stale reason.")
        if any(not item.strip() for item in self.stale_reasons):
            raise RelationshipContractError("stale_reasons must contain non-empty strings.")
        if self.status is RelationshipStatus.RESOLVED and self.stale_reasons:
            raise RelationshipContractError("Resolved relationships cannot contain stale reasons.")

        required: dict[RelationshipType, tuple[str, ...]] = {
            RelationshipType.ROOM_INDOOR_UNIT: ("room_id", "indoor_unit_id"),
            RelationshipType.OUTDOOR_INDOOR_UNIT: ("component_id", "indoor_unit_id"),
            RelationshipType.ROOM_TERMINAL: ("room_id", "terminal_id", "cad_handle"),
            RelationshipType.TERMINAL_NETWORK: ("terminal_id", "network_id", "node_id"),
            RelationshipType.CAD_SEGMENT_NETWORK: ("network_id", "cad_handle"),
            RelationshipType.ROOM_NETWORK: ("room_id", "network_id"),
        }
        for field_name in required.get(self.relationship_type, ()):
            _require_id(getattr(self, field_name), field_name)
        if self.relationship_type is RelationshipType.CAD_SEGMENT_NETWORK and not self.segment_ids:
            raise RelationshipContractError(
                "cad_segment_network relationships require at least one segment_id."
            )
        if self.relationship_type is RelationshipType.CAD_ENTITY_ASSIGNMENT:
            targets = [self.room_id, self.terminal_id, self.node_id, *self.segment_ids]
            if not self.cad_handle:
                raise RelationshipContractError(
                    "cad_entity_assignment relationships require cad_handle."
                )
            if sum(value is not None for value in (self.room_id, self.terminal_id, self.node_id)) + bool(
                self.segment_ids
            ) != 1:
                raise RelationshipContractError(
                    "cad_entity_assignment relationships require exactly one target entity."
                )
            del targets

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-compatible canonical payload."""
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
            "network_id": self.network_id,
            "terminal_id": self.terminal_id,
            "node_id": self.node_id,
            "segment_ids": list(self.segment_ids),
            "geometry_signature": self.geometry_signature,
            "room_geometry_revision": self.room_geometry_revision,
            "mapping_revision": self.mapping_revision,
            "import_fingerprint": self.import_fingerprint,
            "actor": self.actor,
            "reason": self.reason,
            "stale_reasons": list(self.stale_reasons),
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ProjectRelationship":
        """Construct and validate a relationship from persisted JSON data."""
        if not isinstance(payload, Mapping):
            raise RelationshipContractError("Project relationship must be an object.")
        try:
            relationship_type = RelationshipType(str(payload["relationship_type"]))
            status = RelationshipStatus(str(payload.get("status", RelationshipStatus.RESOLVED.value)))
            source = RelationshipSource(str(payload.get("source", RelationshipSource.MANUAL.value)))
            segment_ids = payload.get("segment_ids", ())
            stale_reasons = payload.get("stale_reasons", ())
            if not isinstance(segment_ids, (list, tuple)) or not isinstance(stale_reasons, (list, tuple)):
                raise RelationshipContractError("segment_ids and stale_reasons must be arrays.")
            return cls(
                relationship_id=str(payload["relationship_id"]),
                relationship_type=relationship_type,
                status=status,
                source=source,
                room_id=_optional_id(payload.get("room_id")),
                indoor_unit_id=_optional_id(payload.get("indoor_unit_id")),
                component_id=_optional_id(payload.get("component_id")),
                cad_handle=_optional_id(payload.get("cad_handle")),
                imported_room_id=_optional_id(payload.get("imported_room_id")),
                source_system_id=_optional_id(payload.get("source_system_id")),
                network_id=_optional_id(payload.get("network_id")),
                terminal_id=_optional_id(payload.get("terminal_id")),
                node_id=_optional_id(payload.get("node_id")),
                segment_ids=tuple(str(item) for item in segment_ids),
                geometry_signature=_optional_id(payload.get("geometry_signature")),
                room_geometry_revision=payload.get("room_geometry_revision"),
                mapping_revision=payload.get("mapping_revision"),
                import_fingerprint=_optional_id(payload.get("import_fingerprint")),
                actor=_optional_id(payload.get("actor")),
                reason=_optional_id(payload.get("reason")),
                stale_reasons=tuple(str(item) for item in stale_reasons),
                metadata=payload.get("metadata", {}),
            )
        except KeyError as exc:
            raise RelationshipContractError("Project relationship is missing a required field.") from exc
        except (TypeError, ValueError) as exc:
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
        self._by_id = {item.relationship_id: item for item in normalized}
        self._by_room = _index(normalized, lambda item: item.room_id)
        self._by_indoor_unit = _index(normalized, lambda item: item.indoor_unit_id)
        self._by_component = _index(normalized, lambda item: item.component_id)
        self._by_cad_handle = _index(normalized, lambda item: item.cad_handle)
        self._by_network = _index(normalized, lambda item: item.network_id)
        self._by_terminal = _index(normalized, lambda item: item.terminal_id)
        self._by_node = _index(normalized, lambda item: item.node_id)
        self._by_segment = _index_many(normalized, lambda item: item.segment_ids)
        self._project_key = str(project_key).strip() if project_key is not None else None
        if self._project_key == "":
            raise RelationshipContractError("project_key must be non-empty when supplied.")
        self._diagnostics = tuple(sorted(
            diagnostics,
            key=lambda item: (item.severity.value, item.code, item.relationship_id or "", item.entity_id or ""),
        ))

    @staticmethod
    def _validate_unique(relationships: tuple[ProjectRelationship, ...]) -> None:
        seen: set[str] = set()
        for relationship in relationships:
            if relationship.relationship_id in seen:
                raise RelationshipContractError(
                    f"Duplicate relationship ID {relationship.relationship_id!r}."
                )
            seen.add(relationship.relationship_id)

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

    def for_room(self, room_id: str) -> tuple[ProjectRelationship, ...]:
        return self._by_room.get(str(room_id), ())

    def for_indoor_unit(self, indoor_unit_id: str) -> tuple[ProjectRelationship, ...]:
        return self._by_indoor_unit.get(str(indoor_unit_id), ())

    def for_component(self, component_id: str) -> tuple[ProjectRelationship, ...]:
        return self._by_component.get(str(component_id), ())

    def for_cad_handle(self, cad_handle: str) -> tuple[ProjectRelationship, ...]:
        return self._by_cad_handle.get(str(cad_handle), ())

    def for_network(self, network_id: str) -> tuple[ProjectRelationship, ...]:
        return self._by_network.get(str(network_id), ())

    def for_terminal(self, terminal_id: str) -> tuple[ProjectRelationship, ...]:
        return self._by_terminal.get(str(terminal_id), ())

    def for_node(self, node_id: str) -> tuple[ProjectRelationship, ...]:
        return self._by_node.get(str(node_id), ())

    def for_segment(self, segment_id: str) -> tuple[ProjectRelationship, ...]:
        return self._by_segment.get(str(segment_id), ())

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract": PROJECT_RELATIONSHIPS_CONTRACT,
            "project_key": self._project_key,
            "relationships": [item.to_dict() for item in self._relationships],
            "diagnostics": [item.to_dict() for item in self._diagnostics],
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ProjectRelationshipRegistry":
        if not isinstance(payload, Mapping):
            raise RelationshipContractError("Project relationship registry must be an object.")
        if payload.get("contract") != PROJECT_RELATIONSHIPS_CONTRACT:
            raise RelationshipContractError("Unsupported project relationship contract.")
        raw_relationships = payload.get("relationships", [])
        raw_diagnostics = payload.get("diagnostics", [])
        if not isinstance(raw_relationships, list) or not isinstance(raw_diagnostics, list):
            raise RelationshipContractError("relationships and diagnostics must be arrays.")
        try:
            relationships = tuple(ProjectRelationship.from_dict(item) for item in raw_relationships)
            diagnostics = tuple(RelationshipDiagnostic.from_dict(item) for item in raw_diagnostics)
        except RelationshipContractError:
            raise
        except (TypeError, ValueError) as exc:
            raise RelationshipContractError(f"Invalid relationship registry: {exc}") from exc
        return cls(
            relationships,
            project_key=payload.get("project_key"),
            diagnostics=diagnostics,
        )

    @classmethod
    def empty(cls, *, project_key: str | None = None) -> "ProjectRelationshipRegistry":
        return cls(project_key=project_key)


def _require_id(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RelationshipContractError(f"{label} must be a non-empty string.")
    return value


def _optional_id(value: Any, label: str = "identifier") -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise RelationshipContractError(f"{label} must be a non-empty string or null.")
    return value


def _index(
    relationships: tuple[ProjectRelationship, ...],
    key,
) -> dict[str, tuple[ProjectRelationship, ...]]:
    values: dict[str, list[ProjectRelationship]] = {}
    for relationship in relationships:
        value = key(relationship)
        if value is not None:
            values.setdefault(value, []).append(relationship)
    return {name: tuple(items) for name, items in values.items()}


def _index_many(
    relationships: tuple[ProjectRelationship, ...],
    key,
) -> dict[str, tuple[ProjectRelationship, ...]]:
    values: dict[str, list[ProjectRelationship]] = {}
    for relationship in relationships:
        for value in key(relationship):
            values.setdefault(value, []).append(relationship)
    return {name: tuple(items) for name, items in values.items()}


__all__ = [
    "PROJECT_RELATIONSHIPS_CONTRACT",
    "ProjectRelationship",
    "ProjectRelationshipRegistry",
    "RelationshipContractError",
    "RelationshipDiagnostic",
    "RelationshipSeverity",
    "RelationshipSource",
    "RelationshipStatus",
    "RelationshipType",
]
