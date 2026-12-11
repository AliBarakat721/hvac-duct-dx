"""Adapters from explicit CAD mappings to the canonical relationship registry.

This module deliberately owns no CAD entities, rooms, or network state.  It
validates an explicit import envelope, delegates network construction to the
existing CAD mapping service, and returns a new relationship registry only when
the complete import is valid.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from duct_design.cad.mapping import build_network_from_cad
from duct_design.cad.models import CadImport, CadNetworkMapping, LayerMapping
from duct_design.cad.workflow import geometry_signature
from duct_design.network.models import DuctNetwork
from integration.project_relationships import (
    AirTerminalKind,
    ProjectRelationship,
    ProjectRelationshipRegistry,
    RelationshipDiagnostic,
    RelationshipSource,
    RelationshipStatus,
    RelationshipType,
)


class CadRelationshipAdapterError(ValueError):
    """Raised when an explicit CAD relationship import cannot be accepted."""


@dataclass(frozen=True)
class CadDrawingIdentity:
    """Durable identity and revision for one imported drawing/session."""

    drawing_id: str
    session_id: str
    revision: str
    import_fingerprint: str | None = None

    def __post_init__(self) -> None:
        for name in ("drawing_id", "session_id", "revision"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise CadRelationshipAdapterError(f"{name} must be a non-empty string.")
        if self.import_fingerprint is not None and (
            not isinstance(self.import_fingerprint, str) or not self.import_fingerprint.strip()
        ):
            raise CadRelationshipAdapterError(
                "import_fingerprint must be a non-empty string or null."
            )


@dataclass(frozen=True)
class CadTerminalPlacement:
    """Explicit canonical placement identity for one CAD terminal."""

    placement_id: str
    room_id: str
    terminal_id: str
    air_terminal_kind: AirTerminalKind
    entity_handle: str
    node_id: str | None = None
    geometry_signature: str | None = None

    def __post_init__(self) -> None:
        for name in ("placement_id", "room_id", "terminal_id", "entity_handle"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise CadRelationshipAdapterError(f"{name} must be a non-empty string.")
        if not isinstance(self.air_terminal_kind, AirTerminalKind):
            raise CadRelationshipAdapterError(
                "air_terminal_kind must be diffuser or return_grille."
            )
        if self.node_id is not None and (
            not isinstance(self.node_id, str) or not self.node_id.strip()
        ):
            raise CadRelationshipAdapterError("node_id must be a non-empty string or null.")


@dataclass(frozen=True)
class CadRelationshipImport:
    """All explicit inputs required for one atomic CAD relationship import."""

    identity: CadDrawingIdentity
    cad_import: CadImport
    mapping: CadNetworkMapping
    layer_mapping: LayerMapping
    placements: tuple[CadTerminalPlacement, ...]
    system_id: str
    network: DuctNetwork | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.system_id, str) or not self.system_id.strip():
            raise CadRelationshipAdapterError("system_id must be a non-empty string.")
        if not isinstance(self.cad_import, CadImport):
            raise TypeError("cad_import must be a CadImport.")
        if not isinstance(self.mapping, CadNetworkMapping):
            raise TypeError("mapping must be a CadNetworkMapping.")
        if not isinstance(self.layer_mapping, LayerMapping):
            raise TypeError("layer_mapping must be a LayerMapping.")
        if not self.placements:
            raise CadRelationshipAdapterError(
                "At least one explicit terminal placement is required."
            )
        ids = [item.placement_id for item in self.placements]
        if len(ids) != len(set(ids)):
            raise CadRelationshipAdapterError("Terminal placement IDs must be unique.")
        handles = [item.entity_handle for item in self.placements]
        if len(handles) != len(set(handles)):
            raise CadRelationshipAdapterError("Terminal placement source handles must be unique.")


@dataclass(frozen=True)
class CadRelationshipImportResult:
    registry: ProjectRelationshipRegistry
    network: DuctNetwork
    diagnostics: tuple[RelationshipDiagnostic, ...] = ()


def _entity_by_handle(cad_import: CadImport) -> dict[str, Any]:
    entities = {entity.handle: entity for entity in cad_import.entities}
    if len(entities) != len(cad_import.entities):
        raise CadRelationshipAdapterError("CAD import contains duplicate entity handles.")
    return entities


def _mapping_terminal_by_handle(mapping: CadNetworkMapping) -> dict[str, Any]:
    rows = {row.handle: row for row in mapping.terminal_mappings}
    if len(rows) != len(mapping.terminal_mappings):
        raise CadRelationshipAdapterError("CAD mapping contains duplicate terminal handles.")
    return rows


def _metadata(identity: CadDrawingIdentity) -> dict[str, str]:
    result = {
        "cad_drawing_id": identity.drawing_id,
        "cad_session_id": identity.session_id,
        "cad_revision": identity.revision,
    }
    if identity.import_fingerprint is not None:
        result["cad_import_fingerprint"] = identity.import_fingerprint
    return result


def _relationship_source(placement_id: str, source: str | None) -> RelationshipSource:
    if source is None:
        return RelationshipSource.IMPORTED
    try:
        return RelationshipSource(source)
    except ValueError as exc:
        raise CadRelationshipAdapterError(
            f"Invalid relationship source for {placement_id!r}."
        ) from exc


def import_cad_relationships(
    request: CadRelationshipImport,
    *,
    existing: ProjectRelationshipRegistry | None = None,
    project_key: str | None = None,
    source: str | None = None,
) -> CadRelationshipImportResult:
    """Build a complete CAD relationship set without partially mutating state.

    Every source scope and canonical terminal placement is explicit.  The
    function first validates and builds all records in detached memory, then
    merges them into a new registry.  A failed request raises before the caller
    can observe a changed registry.
    """
    entities = _entity_by_handle(request.cad_import)
    mapped_terminals = _mapping_terminal_by_handle(request.mapping)
    network = request.network
    if network is None:
        network, cad_diagnostics = build_network_from_cad(
            request.cad_import, request.mapping, request.layer_mapping
        )
        if network is None:
            message = "; ".join(item.message for item in cad_diagnostics)
            raise CadRelationshipAdapterError(f"CAD network mapping is invalid: {message}")
    if network.network_id != request.mapping.network_id:
        raise CadRelationshipAdapterError(
            "Generated network identity does not match the CAD mapping."
        )
    by_terminal_id = {item.terminal_id: item for item in network.terminals}
    if len(by_terminal_id) != len(network.terminals):
        raise CadRelationshipAdapterError("Generated network contains duplicate terminal IDs.")

    metadata = _metadata(request.identity)
    if project_key is not None:
        metadata["project_key"] = project_key
    relationship_rows: list[ProjectRelationship] = []
    for placement in sorted(request.placements, key=lambda item: item.placement_id):
        entity = entities.get(placement.entity_handle)
        mapping_row = mapped_terminals.get(placement.entity_handle)
        generated_terminal = by_terminal_id.get(placement.terminal_id)
        if entity is None or mapping_row is None:
            raise CadRelationshipAdapterError(
                f"Placement {placement.placement_id!r} does not identify a mapped CAD entity."
            )
        if generated_terminal is None:
            raise CadRelationshipAdapterError(
                f"Placement {placement.placement_id!r} does not identify a generated terminal."
            )
        if placement.node_id is not None and generated_terminal.node_id != placement.node_id:
            raise CadRelationshipAdapterError(
                f"Placement {placement.placement_id!r} does not identify the generated terminal/node explicitly."
            )
        expected_kind = (
            AirTerminalKind.DIFFUSER
            if mapping_row.category.value == "diffuser"
            else AirTerminalKind.RETURN_GRILLE
        )
        if expected_kind is not placement.air_terminal_kind:
            raise CadRelationshipAdapterError(
                f"Placement {placement.placement_id!r} has an invalid terminal kind for its CAD mapping."
            )
        signature = placement.geometry_signature or geometry_signature(
            {
                "handle": entity.handle,
                "kind": entity.kind.value,
                "layer": entity.layer,
                "geometry": entity.geometry,
                "closed": entity.closed,
                "text": entity.text,
                "block_name": entity.block_name,
            }
        )
        rel = ProjectRelationship.create(
            RelationshipType.ROOM_TERMINAL,
            status=RelationshipStatus.RESOLVED,
            source=_relationship_source(placement.placement_id, source),
            room_id=placement.room_id,
            system_id=request.system_id,
            terminal_id=placement.terminal_id,
            air_terminal_id=placement.placement_id,
            air_terminal_kind=placement.air_terminal_kind,
            cad_handle=placement.entity_handle,
            geometry_signature=signature,
            import_fingerprint=request.identity.import_fingerprint,
            metadata={**metadata, "cad_terminal_placement_id": placement.placement_id},
        )
        relationship_rows.append(rel)
        relationship_rows.append(
            ProjectRelationship.create(
                RelationshipType.TERMINAL_NETWORK,
                status=RelationshipStatus.RESOLVED,
                source=_relationship_source(placement.placement_id, source),
                system_id=request.system_id,
                terminal_id=placement.terminal_id,
                network_id=network.network_id,
                node_id=generated_terminal.node_id,
                import_fingerprint=request.identity.import_fingerprint,
                metadata={**metadata, "cad_terminal_placement_id": placement.placement_id},
            )
        )

    # The P4 relationship contract also requires the canonical room-to-network
    # edge. Emit one stable edge per room/network pair, not one per terminal.
    room_network_pairs = sorted({
        (placement.room_id, request.system_id)
        for placement in request.placements
    })
    for room_id, mapped_system_id in room_network_pairs:
        relationship_rows.append(
            ProjectRelationship.create(
                RelationshipType.ROOM_NETWORK,
                status=RelationshipStatus.RESOLVED,
                source=_relationship_source(
                    f"{request.identity.drawing_id}:{room_id}:{network.network_id}",
                    source,
                ),
                room_id=room_id,
                system_id=mapped_system_id,
                network_id=network.network_id,
                import_fingerprint=request.identity.import_fingerprint,
                metadata=metadata,
            )
        )

    for handle in sorted(set(request.mapping.segment_handles)):
        if handle not in entities:
            raise CadRelationshipAdapterError(
                f"Mapped segment handle {handle!r} is missing from the drawing."
            )
        relationship_rows.append(
            ProjectRelationship.create(
                RelationshipType.CAD_SEGMENT_NETWORK,
                status=RelationshipStatus.RESOLVED,
                source=_relationship_source(handle, source),
                network_id=network.network_id,
                cad_handle=handle,
                segment_ids=(handle,),
                import_fingerprint=request.identity.import_fingerprint,
                metadata=metadata,
            )
        )

    previous = existing or ProjectRelationshipRegistry.empty(project_key=project_key)
    if project_key is not None and previous.project_key not in (None, project_key):
        raise CadRelationshipAdapterError(
            "Existing relationship registry belongs to another project."
        )
    incoming_ids = {row.relationship_id for row in relationship_rows}
    candidate = previous
    for row in relationship_rows:
        old = candidate.get(row.relationship_id)
        if old is None:
            candidate = candidate.with_relationship(row)
            continue
        if old.status is RelationshipStatus.STALE:
            continue
        if old.to_dict() == row.to_dict():
            continue
        changed_fields = []
        if old.geometry_signature != row.geometry_signature:
            changed_fields.append("source_entity_geometry_changed")
        if old.import_fingerprint != row.import_fingerprint:
            changed_fields.append("source_drawing_revision_changed")

        # Keep the prior lifecycle state and audit chain while refreshing the
        # imported CAD fields. The stale transition must be appended to that
        # chain, not created on a fresh row with an empty history.
        replacement = replace(
            row,
            status=old.status,
            stale_reasons=old.stale_reasons,
            status_history=old.status_history,
        )
        candidate = candidate.with_replaced(replacement)
        if changed_fields:
            candidate = candidate.with_status(
                row.relationship_id,
                RelationshipStatus.STALE,
                stale_reasons=tuple(changed_fields),
                actor="cad-import",
                reason="The CAD source revision changed; explicit review is required.",
            )

    scope = {request.identity.drawing_id, request.identity.session_id}
    for old in previous.relationships:
        old_meta = old.metadata
        if not isinstance(old_meta, Mapping):
            continue
        if {old_meta.get("cad_drawing_id"), old_meta.get("cad_session_id")} != scope:
            continue
        if old.relationship_id in incoming_ids:
            continue
        candidate = candidate.with_status(
            old.relationship_id,
            RelationshipStatus.STALE,
            stale_reasons=("source_entity_missing_from_revision",),
            actor="cad-import",
            reason="The explicit source mapping is absent from the current drawing revision.",
        )
    return CadRelationshipImportResult(candidate, network)


__all__ = [
    "CadDrawingIdentity",
    "CadRelationshipAdapterError",
    "CadRelationshipImport",
    "CadRelationshipImportResult",
    "CadTerminalPlacement",
    "import_cad_relationships",
]
