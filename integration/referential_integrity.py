"""Read-only validation of project relationships against authoritative entities.

The validator consumes owner-managed room, equipment, CAD, and network data. It
builds temporary indexes for one validation call and never repairs or mutates
those sources. CAD handles are resolved only inside an explicit drawing/session
scope supplied in relationship metadata and a :class:`CadDrawingContext`.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from duct_design.cad.models import CadImport
from duct_design.cad.workflow import geometry_signature
from duct_design.network.models import DuctNetwork, NetworkType
from duct_design.network.validation import validate_network
from integration.project_relationships import (
    AirTerminalKind,
    ProjectRelationship,
    ProjectRelationshipRegistry,
    RelationshipSeverity,
    RelationshipStatus,
    RelationshipType,
)
from integration.project_room_service import ProjectRoom, ProjectRoomService


@dataclass(frozen=True)
class CadDrawingContext:
    """One imported drawing with an explicit identity and optional session scope."""

    drawing_id: str
    cad_import: CadImport
    session_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.drawing_id, str) or not self.drawing_id.strip():
            raise ValueError("drawing_id must be a non-empty string")
        if self.session_id is not None and (
            not isinstance(self.session_id, str) or not self.session_id.strip()
        ):
            raise ValueError("session_id must be a non-empty string or null")
        if not isinstance(self.cad_import, CadImport):
            raise TypeError("cad_import must be a CadImport")


@dataclass(frozen=True)
class IntegrityDiagnostic:
    """Stable, actionable finding returned by project validation."""

    code: str
    severity: RelationshipSeverity
    message: str
    relationship_id: str | None = None
    entity_type: str | None = None
    entity_id: str | None = None
    source_context: str | None = None
    suggested_remediation: str | None = None


@dataclass(frozen=True)
class IntegrityValidationReport:
    """Deterministically ordered findings from one validation snapshot."""

    diagnostics: tuple[IntegrityDiagnostic, ...] = ()

    @property
    def is_valid(self) -> bool:
        return not any(item.severity is RelationshipSeverity.ERROR for item in self.diagnostics)

    @property
    def errors(self) -> tuple[IntegrityDiagnostic, ...]:
        return tuple(
            item for item in self.diagnostics if item.severity is RelationshipSeverity.ERROR
        )

    @property
    def warnings(self) -> tuple[IntegrityDiagnostic, ...]:
        return tuple(
            item for item in self.diagnostics if item.severity is RelationshipSeverity.WARNING
        )

    @property
    def infos(self) -> tuple[IntegrityDiagnostic, ...]:
        return tuple(
            item for item in self.diagnostics if item.severity is RelationshipSeverity.INFO
        )


def validate_project_relationships(
    relationships: ProjectRelationshipRegistry | Iterable[ProjectRelationship],
    *,
    project_key: str | None = None,
    project_rooms: ProjectRoomService | Iterable[ProjectRoom] = (),
    room_layouts_by_system: Mapping[str, Iterable[Any]] | None = None,
    project_components: Mapping[str, Any] | Iterable[Any] = (),
    networks: Iterable[DuctNetwork] = (),
    cad_drawings: Iterable[CadDrawingContext] = (),
    network_system_ids: Mapping[str, str] | None = None,
    relationship_ids: Iterable[str] | None = None,
) -> IntegrityValidationReport:
    """Validate relationship endpoints against current project-owned entities.

    ``project_rooms`` is the canonical ``ProjectRoomService`` (or its immutable
    ``ProjectRoom`` records). ``room_layouts_by_system`` is keyed by the system
    ID that owns each Room Designer layout. Outdoor Units come from the existing
    project-components payload. Each CAD source is paired with an explicit
    drawing ID; relationships with a CAD handle identify that scope in
    ``metadata['cad_drawing_id']`` and may include ``metadata['cad_session_id']``.

    A caller may provide ``relationship_ids`` for focused diagnostics. All
    indexes are local to this call, and the returned report is stable regardless
    of source collection ordering.
    """
    findings: list[IntegrityDiagnostic] = []

    def add(
        code: str,
        severity: RelationshipSeverity,
        message: str,
        *,
        rel: ProjectRelationship | None = None,
        relationship_id: str | None = None,
        entity_type: str | None = None,
        entity_id: str | None = None,
        source_context: str | None = None,
        suggested_remediation: str | None = None,
    ) -> None:
        findings.append(
            IntegrityDiagnostic(
                code=code,
                severity=severity,
                message=message,
                relationship_id=(rel.relationship_id if rel else relationship_id),
                entity_type=entity_type,
                entity_id=entity_id,
                source_context=source_context,
                suggested_remediation=suggested_remediation,
            )
        )

    registry = relationships if isinstance(relationships, ProjectRelationshipRegistry) else None
    if registry is not None:
        raw_relationships = registry.relationships
        if (
            project_key is not None
            and registry.project_key is not None
            and project_key != registry.project_key
        ):
            add(
                "project_scope_mismatch",
                RelationshipSeverity.ERROR,
                f"Relationship registry belongs to project {registry.project_key!r}, not {project_key!r}.",
                entity_type="project",
                entity_id=registry.project_key,
                source_context="relationship registry",
                suggested_remediation="Load or select the matching project relationship registry.",
            )
        for item in registry.diagnostics:
            add(
                item.code,
                item.severity,
                item.message,
                relationship_id=item.relationship_id,
                entity_type="relationship" if item.relationship_id else None,
                entity_id=item.entity_id,
                source_context="relationship registry",
            )
    else:
        try:
            raw_relationships = tuple(relationships)
        except TypeError:
            raw_relationships = ()
            add(
                "invalid_relationship_collection",
                RelationshipSeverity.ERROR,
                "Relationships must be a registry or iterable of relationship records.",
                entity_type="relationship",
                source_context="validator input",
                suggested_remediation="Pass ProjectRelationshipRegistry or an iterable of ProjectRelationship records.",
            )

    selected_ids = None if relationship_ids is None else {str(item) for item in relationship_ids}
    rels: list[ProjectRelationship] = []
    for item in raw_relationships:
        if not isinstance(item, ProjectRelationship):
            add(
                "invalid_relationship_record",
                RelationshipSeverity.ERROR,
                "Relationship collection contains an unsupported record.",
                entity_type="relationship",
                source_context="relationship collection",
                suggested_remediation="Deserialize relationship data through ProjectRelationship.from_dict().",
            )
            continue
        if selected_ids is not None and item.relationship_id not in selected_ids:
            continue
        rels.append(item)
    rels.sort(key=lambda item: item.relationship_id)

    # Duplicate checks mirror ProjectRelationshipRegistry semantics. They are
    # useful when validation is called directly with an iterable of records.
    seen_relationship_ids: dict[str, ProjectRelationship] = {}
    seen_semantics: dict[tuple[Any, ...], ProjectRelationship] = {}
    indoor_unit_systems: dict[str, tuple[str, ProjectRelationship]] = {}
    for rel in rels:
        if rel.relationship_id in seen_relationship_ids:
            add(
                "duplicate_relationship_id",
                RelationshipSeverity.ERROR,
                f"Relationship ID {rel.relationship_id!r} is repeated.",
                rel=rel,
                entity_type="relationship",
                entity_id=rel.relationship_id,
                source_context="relationship collection",
                suggested_remediation="Keep one relationship record for each relationship ID.",
            )
        else:
            seen_relationship_ids[rel.relationship_id] = rel
        for key in _semantic_keys(rel):
            previous = seen_semantics.get(key)
            if previous is not None:
                add(
                    "duplicate_semantic_relationship",
                    RelationshipSeverity.ERROR,
                    f"Relationships {previous.relationship_id!r} and {rel.relationship_id!r} claim the same semantic assignment {key[1:]!r}.",
                    rel=rel,
                    entity_type="relationship",
                    entity_id=rel.relationship_id,
                    source_context="relationship collection",
                    suggested_remediation="Retain one assignment or explicitly replace the prior relationship.",
                )
            else:
                seen_semantics[key] = rel
        if rel.relationship_type is RelationshipType.ROOM_INDOOR_UNIT:
            unit_id = rel.indoor_unit_id
            system_id = rel.system_id
            previous = indoor_unit_systems.get(unit_id)
            if previous is not None and previous[0] != system_id:
                add(
                    "indoor_unit_system_conflict",
                    RelationshipSeverity.ERROR,
                    f"Indoor Unit {unit_id!r} is assigned to systems "
                    f"{previous[0]!r} and {system_id!r}.",
                    rel=rel,
                    entity_type="indoor_unit",
                    entity_id=unit_id,
                    source_context="relationship collection",
                    suggested_remediation=(
                        "Keep all room associations for one Indoor Unit within its "
                        "single owning system, or assign a distinct persisted unit ID."
                    ),
                )
            else:
                indoor_unit_systems[unit_id] = (system_id, rel)

    # Canonical room registry: the only authority for accepted room identity.
    room_values: tuple[Any, ...]
    if isinstance(project_rooms, ProjectRoomService):
        room_values = project_rooms.list_all_rooms()
        canonical_project_key = project_rooms.project_key
        if (
            project_key is not None
            and canonical_project_key is not None
            and project_key != canonical_project_key
        ):
            add(
                "room_registry_project_mismatch",
                RelationshipSeverity.ERROR,
                "Canonical room registry belongs to a different project.",
                entity_type="project",
                entity_id=canonical_project_key,
                source_context="canonical room registry",
                suggested_remediation="Load the room registry from the active project.",
            )
    elif isinstance(project_rooms, Mapping):
        raw_rooms = project_rooms.get("rooms", ())
        room_values = tuple(raw_rooms) if isinstance(raw_rooms, (list, tuple)) else ()
    else:
        try:
            room_values = tuple(project_rooms)
        except TypeError:
            room_values = ()
            add(
                "invalid_room_registry",
                RelationshipSeverity.ERROR,
                "Canonical project rooms must be a room service, registry payload, or iterable of ProjectRoom records.",
                entity_type="room_registry",
                source_context="validator input",
            )

    rooms_by_id: dict[str, list[tuple[str | None, Any]]] = defaultdict(list)
    for room in room_values:
        room_id = _value(room, "project_room_id")
        system_id = _value(room, "system_id")
        if not isinstance(room_id, str) or not room_id.strip():
            add(
                "invalid_canonical_room_id",
                RelationshipSeverity.ERROR,
                "Canonical room record has no non-empty project_room_id.",
                entity_type="room",
                source_context="canonical room registry",
                suggested_remediation="Restore a canonical project room ID from ProjectRoomService.",
            )
            continue
        rooms_by_id[room_id].append((system_id if isinstance(system_id, str) else None, room))
    for room_id, entries in sorted(rooms_by_id.items()):
        if len(entries) > 1:
            add(
                "duplicate_canonical_room_id",
                RelationshipSeverity.ERROR,
                f"Canonical room ID {room_id!r} occurs more than once.",
                entity_type="room",
                entity_id=room_id,
                source_context="canonical room registry",
                suggested_remediation="Assign a unique canonical project room ID to each room.",
            )

    # Read Room Designer layout snapshots without importing its Qt-heavy module.
    layout_present = room_layouts_by_system is not None
    layout_room_counts: dict[str, int] = defaultdict(int)
    terminal_records: dict[str, list[tuple[AirTerminalKind, str | None, str, Any]]] = defaultdict(
        list
    )
    indoor_records: dict[str, list[tuple[str | None, str | None]]] = defaultdict(list)
    if room_layouts_by_system is not None:
        for system_id, supplied in sorted(
            room_layouts_by_system.items(), key=lambda pair: str(pair[0])
        ):
            if not isinstance(system_id, str) or not system_id.strip():
                add(
                    "invalid_room_layout_system_id",
                    RelationshipSeverity.ERROR,
                    "Room Designer layout collection has an invalid system ID.",
                    entity_type="system",
                    entity_id=str(system_id),
                    source_context="Room Designer layouts",
                )
                continue
            if isinstance(supplied, Mapping) or _has(supplied, "canonical_room_id"):
                candidates = (supplied,)
            else:
                try:
                    candidates = tuple(supplied)
                except TypeError:
                    candidates = ()
                    add(
                        "invalid_room_layout_collection",
                        RelationshipSeverity.ERROR,
                        f"Room layouts for system {system_id!r} are not iterable.",
                        entity_type="system",
                        entity_id=system_id,
                        source_context="Room Designer layouts",
                    )
            for supplied_room in candidates:
                room_layout = _unwrap_room_layout(supplied_room)
                room_id = _value(room_layout, "canonical_room_id")
                if not isinstance(room_id, str) or not room_id.strip():
                    add(
                        "room_layout_missing_canonical_id",
                        RelationshipSeverity.WARNING,
                        "Room Designer layout is not linked to a canonical project room.",
                        entity_type="room_layout",
                        entity_id=_value(room_layout, "name"),
                        source_context=f"Room Designer system {system_id}",
                        suggested_remediation="Link the layout to its canonical project room through the existing room workflow.",
                    )
                    layout_room_id = None
                else:
                    layout_room_id = room_id
                if layout_room_id:
                    layout_room_counts[layout_room_id] += 1
                    if layout_room_counts[layout_room_id] == 1:
                        if layout_room_id not in rooms_by_id:
                            add(
                                "layout_canonical_room_missing",
                                RelationshipSeverity.ERROR,
                                f"Room Designer layout references missing canonical room {layout_room_id!r}.",
                                entity_type="room",
                                entity_id=layout_room_id,
                                source_context=f"Room Designer system {system_id}",
                                suggested_remediation="Restore the canonical room or relink the layout through ProjectRoomService.",
                            )
                        elif any(
                            room_system_id is not None and room_system_id != system_id
                            for room_system_id, _ in rooms_by_id[layout_room_id]
                        ):
                            add(
                                "room_layout_system_mismatch",
                                RelationshipSeverity.ERROR,
                                f"Room Designer layout for room {layout_room_id!r} is in system {system_id!r}, which differs from its canonical room system.",
                                entity_type="room",
                                entity_id=layout_room_id,
                                source_context=f"Room Designer system {system_id}",
                                suggested_remediation="Move the layout to the system owned by the canonical room or correct the room link.",
                            )
                    else:
                        add(
                            "duplicate_room_layout_link",
                            RelationshipSeverity.ERROR,
                            f"Canonical room {layout_room_id!r} is linked to more than one Room Designer layout.",
                            entity_type="room",
                            entity_id=layout_room_id,
                            source_context=f"Room Designer system {system_id}",
                            suggested_remediation="Retain one authoritative Room Designer layout per canonical room and system.",
                        )
                for kind, field_name in (
                    (AirTerminalKind.DIFFUSER, "diffusers"),
                    (AirTerminalKind.RETURN_GRILLE, "returns"),
                ):
                    for placement in _as_sequence(_value(room_layout, field_name, ())):
                        terminal_id = _value(placement, "id")
                        if isinstance(terminal_id, str) and terminal_id.strip():
                            terminal_records[terminal_id].append(
                                (kind, layout_room_id, system_id, placement)
                            )
                for unit in _as_sequence(_value(room_layout, "indoor_units", ())):
                    unit_id = _value(unit, "indoor_unit_id")
                    if isinstance(unit_id, str) and unit_id.strip():
                        indoor_records[unit_id].append((layout_room_id, system_id))

    for terminal_id, records in sorted(terminal_records.items()):
        if len(records) > 1:
            add(
                "duplicate_air_terminal_id",
                RelationshipSeverity.ERROR,
                f"Air-terminal ID {terminal_id!r} occurs more than once or has conflicting terminal kinds.",
                entity_type="air_terminal",
                entity_id=terminal_id,
                source_context="Room Designer layouts",
                suggested_remediation="Restore unique diffuser and return placement IDs project-wide.",
            )
    for unit_id, records in sorted(indoor_records.items()):
        # One physical Indoor Unit may intentionally serve several canonical
        # rooms in the same system. Its ID is therefore not globally exclusive
        # across room layouts; only duplicate placement records within one room
        # or reuse across different systems is ambiguous.
        if len(records) != len(set(records)) or len({system for _, system in records}) > 1:
            add(
                "duplicate_indoor_unit_id",
                RelationshipSeverity.ERROR,
                f"Indoor Unit ID {unit_id!r} is duplicated within a room or assigned across systems.",
                entity_type="indoor_unit",
                entity_id=unit_id,
                source_context="Room Designer layouts",
                suggested_remediation=(
                    "Keep one placement record per room and use a consistent system "
                    "for every room served by the Indoor Unit."
                ),
            )

    # Outdoor Unit component IDs remain owned by project_components.
    component_values = (
        project_components.get("outdoor_units", ())
        if isinstance(project_components, Mapping)
        else project_components
    )
    try:
        component_values = tuple(component_values or ())
    except TypeError:
        component_values = ()
        add(
            "invalid_project_components",
            RelationshipSeverity.ERROR,
            "Project components must contain an iterable outdoor_units collection.",
            entity_type="component_registry",
            source_context="validator input",
        )
    components_by_id: dict[str, list[tuple[set[str], Any]]] = defaultdict(list)
    for component in component_values:
        component_id = _value(component, "component_id")
        if not isinstance(component_id, str) or not component_id.strip():
            add(
                "invalid_component_id",
                RelationshipSeverity.ERROR,
                "Outdoor Unit component has no non-empty component_id.",
                entity_type="component",
                source_context="project_components.outdoor_units",
            )
            continue
        connected = {
            str(value)
            for value in _as_sequence(_value(component, "connected_indoor_unit_ids", ()))
            if isinstance(value, str) and value.strip()
        }
        components_by_id[component_id].append((connected, component))
    for component_id, records in sorted(components_by_id.items()):
        if len(records) > 1:
            add(
                "duplicate_component_id",
                RelationshipSeverity.ERROR,
                f"Outdoor Unit component ID {component_id!r} occurs more than once.",
                entity_type="component",
                entity_id=component_id,
                source_context="project_components.outdoor_units",
                suggested_remediation="Assign a unique component_id to each Outdoor Unit.",
            )

    # Network, node, segment, and terminal identities stay network-scoped.
    network_values: tuple[Any, ...]
    try:
        network_values = tuple(networks or ())
    except TypeError:
        network_values = ()
        add(
            "invalid_network_collection",
            RelationshipSeverity.ERROR,
            "Networks must be an iterable of DuctNetwork records.",
            entity_type="network",
            source_context="validator input",
        )
    networks_by_id: dict[str, list[DuctNetwork]] = defaultdict(list)
    network_index: dict[str, dict[str, set[str]]] = {}
    network_systems = dict(network_system_ids or {})
    for network in network_values:
        if not isinstance(network, DuctNetwork):
            add(
                "invalid_network_record",
                RelationshipSeverity.ERROR,
                "Network collection contains a non-DuctNetwork record.",
                entity_type="network",
                source_context="network collection",
            )
            continue
        networks_by_id[network.network_id].append(network)
        node_ids = {node.node_id for node in network.nodes if isinstance(node.node_id, str)}
        segment_ids = {
            segment.segment_id
            for segment in network.segments
            if isinstance(segment.segment_id, str)
        }
        terminal_ids = {
            terminal.terminal_id
            for terminal in network.terminals
            if isinstance(terminal.terminal_id, str)
        }
        network_index.setdefault(network.network_id, {})
        if len(networks_by_id[network.network_id]) == 1:
            network_index[network.network_id] = {
                "nodes": node_ids,
                "segments": segment_ids,
                "terminals": terminal_ids,
            }
        try:
            result = validate_network(network)
        except (AttributeError, TypeError, ValueError) as exc:
            add(
                "network_validation_failed",
                RelationshipSeverity.ERROR,
                f"Network {network.network_id!r} could not be validated: {exc}",
                entity_type="network",
                entity_id=network.network_id,
                source_context=f"duct network {network.network_id}",
                suggested_remediation="Repair the network using the existing duct-network validation workflow.",
            )
        else:
            for diagnostic in result.diagnostics:
                add(
                    f"network_{diagnostic.code}",
                    RelationshipSeverity.ERROR
                    if diagnostic.severity.value == "ERROR"
                    else RelationshipSeverity.WARNING,
                    diagnostic.message,
                    entity_type="network_element",
                    entity_id=diagnostic.element_id or network.network_id,
                    source_context=f"duct network {network.network_id}",
                    suggested_remediation="Review the existing DuctNetwork topology and validation diagnostics.",
                )
    for network_id, records in sorted(networks_by_id.items()):
        if len(records) > 1:
            add(
                "duplicate_network_id",
                RelationshipSeverity.ERROR,
                f"Network ID {network_id!r} occurs more than once; network references are ambiguous.",
                entity_type="network",
                entity_id=network_id,
                source_context="duct network collection",
                suggested_remediation="Keep one authoritative DuctNetwork per network ID.",
            )

    # CAD entity handles are indexed by caller-supplied drawing/session scope.
    cad_contexts: dict[tuple[str, str | None], CadDrawingContext] = {}
    cad_entities: dict[tuple[str, str | None], dict[str, list[Any]]] = {}
    duplicate_cad_scopes: set[tuple[str, str | None]] = set()
    try:
        drawings = tuple(cad_drawings or ())
    except TypeError:
        drawings = ()
        add(
            "invalid_cad_drawing_collection",
            RelationshipSeverity.ERROR,
            "CAD drawings must be an iterable of CadDrawingContext records.",
            entity_type="cad_drawing",
            source_context="validator input",
        )
    for context in drawings:
        if not isinstance(context, CadDrawingContext):
            add(
                "invalid_cad_drawing_context",
                RelationshipSeverity.ERROR,
                "CAD drawing collection contains an unsupported source context.",
                entity_type="cad_drawing",
                source_context="CAD drawing collection",
            )
            continue
        key = (context.drawing_id, context.session_id)
        if key in duplicate_cad_scopes:
            continue
        if key in cad_contexts:
            add(
                "duplicate_cad_drawing_scope",
                RelationshipSeverity.ERROR,
                f"CAD drawing scope {key!r} was supplied more than once.",
                entity_type="cad_drawing",
                entity_id=context.drawing_id,
                source_context=_cad_scope_label(*key),
                suggested_remediation="Supply one current import per drawing and session scope.",
            )
            cad_contexts.pop(key)
            cad_entities.pop(key)
            duplicate_cad_scopes.add(key)
            continue
        cad_contexts[key] = context
        indexed: dict[str, list[Any]] = defaultdict(list)
        for entity in context.cad_import.entities:
            handle = _value(entity, "handle")
            if isinstance(handle, str) and handle.strip():
                indexed[handle].append(entity)
        cad_entities[key] = dict(indexed)
        for handle, matches in sorted(indexed.items()):
            if len(matches) > 1:
                add(
                    "duplicate_cad_entity_handle",
                    RelationshipSeverity.ERROR,
                    f"CAD handle {handle!r} is duplicated within drawing scope {key!r}.",
                    entity_type="cad_entity",
                    entity_id=handle,
                    source_context=_cad_scope_label(*key),
                    suggested_remediation="Resolve duplicate handles in the imported drawing before assigning entities.",
                )

    def room_reference(
        rel: ProjectRelationship, room_id: str | None
    ) -> tuple[str | None, Any | None]:
        if not room_id:
            return None, None
        matches = rooms_by_id.get(room_id, [])
        if not matches:
            add(
                "missing_room_reference",
                RelationshipSeverity.ERROR,
                f"Relationship references canonical room {room_id!r}, which is not present.",
                rel=rel,
                entity_type="room",
                entity_id=room_id,
                source_context="canonical room registry",
                suggested_remediation="Restore the room or review the relationship against the current canonical room registry.",
            )
            return None, None
        if len(matches) > 1:
            add(
                "ambiguous_room_reference",
                RelationshipSeverity.ERROR,
                f"Canonical room ID {room_id!r} is not unique in the project registry.",
                rel=rel,
                entity_type="room",
                entity_id=room_id,
                source_context="canonical room registry",
                suggested_remediation="Resolve duplicate canonical room IDs before relationship review.",
            )
            return None, None
        system_id, room = matches[0]
        if rel.system_id is not None and system_id is not None and rel.system_id != system_id:
            add(
                "room_system_mismatch",
                RelationshipSeverity.ERROR,
                f"Relationship system {rel.system_id!r} does not match room {room_id!r} system {system_id!r}.",
                rel=rel,
                entity_type="room",
                entity_id=room_id,
                source_context="canonical room registry",
                suggested_remediation="Use the system ID owned by the canonical room record.",
            )
        return system_id, room

    def cad_reference(rel: ProjectRelationship) -> None:
        if rel.cad_handle is None:
            return
        metadata = rel.metadata
        drawing_id = metadata.get("cad_drawing_id")
        session_id = metadata.get("cad_session_id")
        if not isinstance(drawing_id, str) or not drawing_id.strip():
            add(
                "cad_drawing_scope_missing",
                RelationshipSeverity.ERROR,
                f"CAD handle {rel.cad_handle!r} has no explicit drawing scope.",
                rel=rel,
                entity_type="cad_entity",
                entity_id=rel.cad_handle,
                source_context="relationship metadata",
                suggested_remediation="Store metadata.cad_drawing_id (and cad_session_id when session-scoped) with the assignment.",
            )
            return
        if session_id is not None and (not isinstance(session_id, str) or not session_id.strip()):
            add(
                "cad_session_scope_invalid",
                RelationshipSeverity.ERROR,
                "CAD session scope must be a non-empty string when supplied.",
                rel=rel,
                entity_type="cad_entity",
                entity_id=rel.cad_handle,
                source_context=f"CAD drawing {drawing_id}",
            )
            return
        key = (drawing_id, session_id)
        if key in duplicate_cad_scopes:
            add(
                "cad_drawing_scope_ambiguous",
                RelationshipSeverity.ERROR,
                f"CAD drawing/session scope {key!r} has multiple validation snapshots.",
                rel=rel,
                entity_type="cad_drawing",
                entity_id=drawing_id,
                source_context=_cad_scope_label(*key),
                suggested_remediation="Load one authoritative import for the referenced drawing/session before validating handles.",
            )
            return
        context = cad_contexts.get(key)
        if context is None:
            add(
                "cad_drawing_reference_unavailable",
                RelationshipSeverity.ERROR,
                f"CAD drawing/session scope {key!r} is not present in the validation snapshot.",
                rel=rel,
                entity_type="cad_drawing",
                entity_id=drawing_id,
                source_context=_cad_scope_label(*key),
                suggested_remediation="Load the referenced drawing/session or explicitly mark the relationship stale.",
            )
            return
        matches = cad_entities.get(key, {}).get(rel.cad_handle, [])
        if not matches:
            add(
                "missing_cad_entity",
                RelationshipSeverity.ERROR,
                f"CAD handle {rel.cad_handle!r} is missing from drawing scope {key!r}.",
                rel=rel,
                entity_type="cad_entity",
                entity_id=rel.cad_handle,
                source_context=_cad_scope_label(*key),
                suggested_remediation="Re-import the drawing and review or replace the stale CAD assignment.",
            )
        elif len(matches) == 1 and rel.geometry_signature:
            entity = matches[0]
            actual_signature = geometry_signature(_cad_signature_payload(entity))
            if actual_signature != rel.geometry_signature:
                add(
                    "stale_cad_geometry_signature",
                    RelationshipSeverity.WARNING,
                    f"CAD handle {rel.cad_handle!r} geometry differs from the saved relationship signature.",
                    rel=rel,
                    entity_type="cad_entity",
                    entity_id=rel.cad_handle,
                    source_context=_cad_scope_label(*key),
                    suggested_remediation="Review the changed CAD entity and explicitly resolve or replace its relationship.",
                )

    terminal_locations: dict[str, list[tuple[str, DuctNetwork, Any]]] = defaultdict(list)
    for network_id, records in networks_by_id.items():
        for network in records:
            for terminal in network.terminals:
                terminal_locations[terminal.terminal_id].append((network_id, network, terminal))

    for rel in sorted(rels, key=lambda item: item.relationship_id):
        if (
            project_key is not None
            and registry is None
            and rel.metadata.get("project_key") not in (None, project_key)
        ):
            add(
                "relationship_project_mismatch",
                RelationshipSeverity.ERROR,
                "Relationship metadata identifies a different project.",
                rel=rel,
                entity_type="project",
                entity_id=str(rel.metadata.get("project_key")),
                source_context="relationship metadata",
                suggested_remediation="Move the relationship to its owning project or correct its project scope.",
            )
        if rel.status is not RelationshipStatus.RESOLVED:
            severity = (
                RelationshipSeverity.ERROR
                if rel.status is RelationshipStatus.INVALID
                else RelationshipSeverity.WARNING
            )
            add(
                f"relationship_{rel.status.value}",
                severity,
                f"Relationship is marked {rel.status.value}.",
                rel=rel,
                entity_type="relationship",
                entity_id=rel.relationship_id,
                source_context="relationship record",
                suggested_remediation="Review the relationship state and resolve it through an explicit workflow.",
            )
        try:
            rel_type = RelationshipType(rel.relationship_type)
        except (TypeError, ValueError):
            add(
                "unsupported_relationship_type",
                RelationshipSeverity.ERROR,
                f"Relationship type {rel.relationship_type!r} is not supported by this validator.",
                rel=rel,
                entity_type="relationship",
                entity_id=rel.relationship_id,
                source_context="relationship record",
                suggested_remediation="Upgrade the validator or migrate the record to a supported relationship type.",
            )
            continue

        if rel.room_id:
            room_reference(rel, rel.room_id)
        if rel.cad_handle:
            cad_reference(rel)

        if rel_type is RelationshipType.ROOM_INDOOR_UNIT:
            records = indoor_records.get(rel.indoor_unit_id or "", [])
            if layout_present and not records:
                add(
                    "missing_indoor_unit",
                    RelationshipSeverity.ERROR,
                    f"Indoor Unit {rel.indoor_unit_id!r} is not present in Room Designer layouts.",
                    rel=rel,
                    entity_type="indoor_unit",
                    entity_id=rel.indoor_unit_id,
                    source_context="Room Designer layouts",
                    suggested_remediation="Restore the referenced Indoor Unit or update the relationship to its persisted ID.",
                )
            elif (
                records
                and rel.room_id
                and not any(room_id == rel.room_id for room_id, _ in records)
            ):
                add(
                    "indoor_unit_room_mismatch",
                    RelationshipSeverity.ERROR,
                    f"Indoor Unit {rel.indoor_unit_id!r} is not placed in canonical room {rel.room_id!r}.",
                    rel=rel,
                    entity_type="indoor_unit",
                    entity_id=rel.indoor_unit_id,
                    source_context="Room Designer layouts",
                    suggested_remediation="Link the Indoor Unit to its actual canonical room or revise the relationship.",
                )
            if records and rel.system_id and any(system != rel.system_id for _, system in records):
                add(
                    "indoor_unit_system_mismatch",
                    RelationshipSeverity.ERROR,
                    f"Indoor Unit {rel.indoor_unit_id!r} is owned by a different system.",
                    rel=rel,
                    entity_type="indoor_unit",
                    entity_id=rel.indoor_unit_id,
                    source_context="Room Designer layouts",
                    suggested_remediation="Use the system ID that owns the Indoor Unit placement.",
                )

        elif rel_type is RelationshipType.OUTDOOR_INDOOR_UNIT:
            components = components_by_id.get(rel.component_id or "", [])
            if not components:
                add(
                    "missing_outdoor_unit_component",
                    RelationshipSeverity.ERROR,
                    f"Outdoor Unit component {rel.component_id!r} does not exist.",
                    rel=rel,
                    entity_type="component",
                    entity_id=rel.component_id,
                    source_context="project_components.outdoor_units",
                    suggested_remediation="Restore the component or revise the relationship to its current component_id.",
                )
            elif len(components) > 1:
                add(
                    "ambiguous_outdoor_unit_component",
                    RelationshipSeverity.ERROR,
                    f"Outdoor Unit component {rel.component_id!r} is not unique.",
                    rel=rel,
                    entity_type="component",
                    entity_id=rel.component_id,
                    source_context="project_components.outdoor_units",
                )
            indoor = indoor_records.get(rel.indoor_unit_id or "", [])
            if layout_present and not indoor:
                add(
                    "missing_indoor_unit",
                    RelationshipSeverity.ERROR,
                    f"Indoor Unit {rel.indoor_unit_id!r} is not present in Room Designer layouts.",
                    rel=rel,
                    entity_type="indoor_unit",
                    entity_id=rel.indoor_unit_id,
                    source_context="Room Designer layouts",
                    suggested_remediation="Restore the Indoor Unit or revise the relationship to its persisted ID.",
                )
            if indoor and rel.system_id and any(system != rel.system_id for _, system in indoor):
                add(
                    "indoor_unit_system_mismatch",
                    RelationshipSeverity.ERROR,
                    f"Indoor Unit {rel.indoor_unit_id!r} is owned by a different system.",
                    rel=rel,
                    entity_type="indoor_unit",
                    entity_id=rel.indoor_unit_id,
                    source_context="Room Designer layouts",
                )
            if len(components) == 1 and rel.indoor_unit_id not in components[0][0]:
                add(
                    "outdoor_indoor_component_link_mismatch",
                    RelationshipSeverity.ERROR,
                    f"Outdoor Unit component {rel.component_id!r} does not declare a connection to Indoor Unit {rel.indoor_unit_id!r}.",
                    rel=rel,
                    entity_type="component",
                    entity_id=rel.component_id,
                    source_context="project_components.outdoor_units",
                    suggested_remediation="Update the authoritative component connection list or review the relationship.",
                )

        elif rel_type is RelationshipType.ROOM_TERMINAL:
            if layout_present:
                records = terminal_records.get(rel.air_terminal_id or "", [])
                if not records:
                    add(
                        "missing_air_terminal",
                        RelationshipSeverity.ERROR,
                        f"Air terminal {rel.air_terminal_id!r} is not present in Room Designer layouts.",
                        rel=rel,
                        entity_type="air_terminal",
                        entity_id=rel.air_terminal_id,
                        source_context="Room Designer layouts",
                        suggested_remediation="Restore the placement or revise the relationship to the persisted placement ID.",
                    )
                else:
                    matches = [
                        item
                        for item in records
                        if item[0] is rel.air_terminal_kind
                        and item[1] == rel.room_id
                        and item[2] == rel.system_id
                    ]
                    if not matches:
                        actual = ", ".join(
                            sorted(
                                {
                                    f"{kind.value} in room {room_id!r}, system {system!r}"
                                    for kind, room_id, system, _ in records
                                }
                            )
                        )
                        code = (
                            "air_terminal_kind_mismatch"
                            if all(item[0] is not rel.air_terminal_kind for item in records)
                            else "air_terminal_room_mismatch"
                        )
                        add(
                            code,
                            RelationshipSeverity.ERROR,
                            f"Air terminal {rel.air_terminal_id!r} does not match the relationship's kind, room, and system; found {actual}.",
                            rel=rel,
                            entity_type="air_terminal",
                            entity_id=rel.air_terminal_id,
                            source_context="Room Designer layouts",
                            suggested_remediation="Use the terminal's actual placement ID, kind, canonical room, and system.",
                        )
            actual_locations = terminal_locations.get(rel.terminal_id or "", [])
            if not actual_locations:
                add(
                    "missing_network_terminal",
                    RelationshipSeverity.ERROR,
                    f"Duct terminal {rel.terminal_id!r} is not present in any supplied network.",
                    rel=rel,
                    entity_type="network_terminal",
                    entity_id=rel.terminal_id,
                    source_context="duct network collection",
                    suggested_remediation="Restore the terminal in its authoritative DuctNetwork or review the relationship ID.",
                )
            elif len(actual_locations) > 1:
                add(
                    "ambiguous_network_terminal",
                    RelationshipSeverity.ERROR,
                    f"Duct terminal ID {rel.terminal_id!r} occurs in multiple networks and cannot be scoped by this room-terminal relationship.",
                    rel=rel,
                    entity_type="network_terminal",
                    entity_id=rel.terminal_id,
                    source_context="duct network collection",
                    suggested_remediation="Use unique terminal IDs across networks or add an explicit network-scoped relationship.",
                )
            elif rel.room_id and actual_locations[0][2].room_id not in (None, rel.room_id):
                add(
                    "network_terminal_room_mismatch",
                    RelationshipSeverity.ERROR,
                    f"Duct terminal {rel.terminal_id!r} references room {actual_locations[0][2].room_id!r}, not {rel.room_id!r}.",
                    rel=rel,
                    entity_type="network_terminal",
                    entity_id=rel.terminal_id,
                    source_context=f"duct network {actual_locations[0][0]}",
                    suggested_remediation="Align the terminal's canonical room reference with the explicit room-terminal relationship.",
                )

        elif rel_type is RelationshipType.TERMINAL_NETWORK:
            networks_for_id = networks_by_id.get(rel.network_id or "", [])
            if not networks_for_id:
                add(
                    "missing_network",
                    RelationshipSeverity.ERROR,
                    f"Network {rel.network_id!r} does not exist.",
                    rel=rel,
                    entity_type="network",
                    entity_id=rel.network_id,
                    source_context="duct network collection",
                    suggested_remediation="Restore the network or revise the relationship to its current network_id.",
                )
            elif len(networks_for_id) == 1:
                network = networks_for_id[0]
                if rel.node_id not in network_index.get(rel.network_id or "", {}).get(
                    "nodes", set()
                ):
                    add(
                        "missing_network_node",
                        RelationshipSeverity.ERROR,
                        f"Node {rel.node_id!r} is not present in network {rel.network_id!r}.",
                        rel=rel,
                        entity_type="network_node",
                        entity_id=rel.node_id,
                        source_context=f"duct network {rel.network_id}",
                        suggested_remediation="Use a node ID owned by the referenced network.",
                    )
                terminal = next(
                    (x for x in network.terminals if x.terminal_id == rel.terminal_id), None
                )
                if terminal is None:
                    add(
                        "missing_network_terminal",
                        RelationshipSeverity.ERROR,
                        f"Terminal {rel.terminal_id!r} is not present in network {rel.network_id!r}.",
                        rel=rel,
                        entity_type="network_terminal",
                        entity_id=rel.terminal_id,
                        source_context=f"duct network {rel.network_id}",
                        suggested_remediation="Use a terminal ID owned by the referenced network.",
                    )
                elif terminal.node_id != rel.node_id:
                    add(
                        "terminal_node_mismatch",
                        RelationshipSeverity.ERROR,
                        f"Terminal {rel.terminal_id!r} is attached to node {terminal.node_id!r}, not {rel.node_id!r}.",
                        rel=rel,
                        entity_type="network_terminal",
                        entity_id=rel.terminal_id,
                        source_context=f"duct network {rel.network_id}",
                        suggested_remediation="Update the relationship to the terminal's actual network node.",
                    )
                expected_system = network_systems.get(rel.network_id)
                if rel.system_id and expected_system and rel.system_id != expected_system:
                    add(
                        "network_system_mismatch",
                        RelationshipSeverity.ERROR,
                        f"Relationship system {rel.system_id!r} does not match network system {expected_system!r}.",
                        rel=rel,
                        entity_type="network",
                        entity_id=rel.network_id,
                        source_context="network system ownership",
                    )
                room_links = [
                    x
                    for x in rels
                    if x.relationship_type is RelationshipType.ROOM_TERMINAL
                    and x.terminal_id == rel.terminal_id
                ]
                for room_link in room_links:
                    room_terminal_kind = room_link.air_terminal_kind
                    expected_network_type = (
                        NetworkType.SUPPLY
                        if room_terminal_kind is AirTerminalKind.DIFFUSER
                        else NetworkType.RETURN
                    )
                    try:
                        actual_network_type = NetworkType(network.network_type)
                    except (TypeError, ValueError):
                        actual_network_type = None
                    if actual_network_type is not expected_network_type:
                        add(
                            "network_terminal_kind_mismatch",
                            RelationshipSeverity.ERROR,
                            f"{room_terminal_kind.value} {room_link.air_terminal_id!r} is assigned to {getattr(actual_network_type, 'value', network.network_type)!r} network {network.network_id!r}.",
                            rel=rel,
                            entity_type="network",
                            entity_id=network.network_id,
                            source_context=f"duct network {network.network_id}",
                            suggested_remediation="Map diffusers to supply networks and return grilles to return networks.",
                        )

        elif rel_type is RelationshipType.CAD_SEGMENT_NETWORK:
            networks_for_id = networks_by_id.get(rel.network_id or "", [])
            if not networks_for_id:
                add(
                    "missing_network",
                    RelationshipSeverity.ERROR,
                    f"Network {rel.network_id!r} does not exist.",
                    rel=rel,
                    entity_type="network",
                    entity_id=rel.network_id,
                    source_context="duct network collection",
                    suggested_remediation="Restore the network or revise the relationship to its current network_id.",
                )
            elif len(networks_for_id) == 1:
                for segment_id in rel.segment_ids:
                    if segment_id not in network_index.get(rel.network_id or "", {}).get(
                        "segments", set()
                    ):
                        add(
                            "missing_network_segment",
                            RelationshipSeverity.ERROR,
                            f"Segment {segment_id!r} is not present in network {rel.network_id!r}.",
                            rel=rel,
                            entity_type="network_segment",
                            entity_id=segment_id,
                            source_context=f"duct network {rel.network_id}",
                            suggested_remediation="Use segment IDs owned by the referenced network.",
                        )

        elif rel_type is RelationshipType.ROOM_NETWORK:
            network_ids = networks_by_id.get(rel.network_id or "", [])
            if not network_ids:
                add(
                    "missing_network",
                    RelationshipSeverity.ERROR,
                    f"Network {rel.network_id!r} does not exist.",
                    rel=rel,
                    entity_type="network",
                    entity_id=rel.network_id,
                    source_context="duct network collection",
                    suggested_remediation="Restore the network or revise the relationship to its current network_id.",
                )
            elif len(network_ids) == 1:
                expected_system = network_systems.get(rel.network_id or "")
                if rel.system_id and expected_system and rel.system_id != expected_system:
                    add(
                        "network_system_mismatch",
                        RelationshipSeverity.ERROR,
                        f"Relationship system {rel.system_id!r} does not match network system {expected_system!r}.",
                        rel=rel,
                        entity_type="network",
                        entity_id=rel.network_id,
                        source_context="network system ownership",
                    )
                if rel.room_id:
                    linked_terminals = {
                        link.terminal_id
                        for link in rels
                        if link.relationship_type is RelationshipType.ROOM_TERMINAL
                        and link.room_id == rel.room_id
                    }
                    network_terminals = {
                        link.terminal_id
                        for link in rels
                        if link.relationship_type is RelationshipType.TERMINAL_NETWORK
                        and link.network_id == rel.network_id
                    }
                    if not linked_terminals.intersection(network_terminals):
                        add(
                            "room_network_without_terminal_path",
                            RelationshipSeverity.WARNING,
                            f"Room {rel.room_id!r} has no explicit terminal path into network {rel.network_id!r}.",
                            rel=rel,
                            entity_type="room_network",
                            entity_id=f"{rel.room_id}:{rel.network_id}",
                            source_context="relationship graph",
                            suggested_remediation="Add explicit room-terminal and terminal-network relationships after review.",
                        )

        elif rel_type is RelationshipType.CAD_ENTITY_ASSIGNMENT:
            if rel.room_id:
                room_reference(rel, rel.room_id)
            network_id = rel.metadata.get("network_id")
            if rel.terminal_id:
                if not isinstance(network_id, str) or not network_id.strip():
                    add(
                        "network_scope_missing",
                        RelationshipSeverity.ERROR,
                        "CAD assignment to a network terminal has no network_id scope.",
                        rel=rel,
                        entity_type="network_terminal",
                        entity_id=rel.terminal_id,
                        source_context="relationship metadata",
                        suggested_remediation="Store metadata.network_id for network-scoped terminal assignments.",
                    )
                elif rel.terminal_id not in network_index.get(network_id, {}).get(
                    "terminals", set()
                ):
                    add(
                        "missing_network_terminal",
                        RelationshipSeverity.ERROR,
                        f"Terminal {rel.terminal_id!r} is not present in network {network_id!r}.",
                        rel=rel,
                        entity_type="network_terminal",
                        entity_id=rel.terminal_id,
                        source_context=f"duct network {network_id}",
                    )
            if rel.node_id or rel.segment_ids:
                if not isinstance(network_id, str) or not network_id.strip():
                    add(
                        "network_scope_missing",
                        RelationshipSeverity.ERROR,
                        "CAD assignment to a network node or segment has no network_id scope.",
                        rel=rel,
                        entity_type="network_element",
                        entity_id=rel.node_id or ",".join(rel.segment_ids),
                        source_context="relationship metadata",
                        suggested_remediation="Store metadata.network_id for network-scoped node and segment assignments.",
                    )
                else:
                    if rel.node_id and rel.node_id not in network_index.get(network_id, {}).get(
                        "nodes", set()
                    ):
                        add(
                            "missing_network_node",
                            RelationshipSeverity.ERROR,
                            f"Node {rel.node_id!r} is not present in network {network_id!r}.",
                            rel=rel,
                            entity_type="network_node",
                            entity_id=rel.node_id,
                            source_context=f"duct network {network_id}",
                        )
                    for segment_id in rel.segment_ids:
                        if segment_id not in network_index.get(network_id, {}).get(
                            "segments", set()
                        ):
                            add(
                                "missing_network_segment",
                                RelationshipSeverity.ERROR,
                                f"Segment {segment_id!r} is not present in network {network_id!r}.",
                                rel=rel,
                                entity_type="network_segment",
                                entity_id=segment_id,
                                source_context=f"duct network {network_id}",
                            )
        else:
            # Keep this branch explicit so a new contract enum cannot silently
            # become a no-op in referential validation.
            add(
                "unsupported_relationship_type",
                RelationshipSeverity.ERROR,
                f"Relationship type {rel_type.value!r} has no validator implementation.",
                rel=rel,
                entity_type="relationship",
                entity_id=rel.relationship_id,
                source_context="relationship validator",
                suggested_remediation="Add explicit endpoint checks for this relationship type.",
            )

    severity_order = {
        RelationshipSeverity.ERROR: 0,
        RelationshipSeverity.WARNING: 1,
        RelationshipSeverity.INFO: 2,
    }
    ordered = tuple(
        sorted(
            set(findings),
            key=lambda item: (
                severity_order[item.severity],
                item.code,
                item.relationship_id or "",
                item.entity_type or "",
                item.entity_id or "",
                item.source_context or "",
                item.message,
            ),
        )
    )
    return IntegrityValidationReport(ordered)


def _semantic_keys(rel: ProjectRelationship) -> tuple[tuple[Any, ...], ...]:
    """Mirror the registry's semantic uniqueness contract for raw iterables."""
    kind = rel.relationship_type
    if kind is RelationshipType.ROOM_INDOOR_UNIT:
        return ((kind, "room_indoor_unit", rel.room_id, rel.indoor_unit_id, rel.system_id),)
    if kind is RelationshipType.OUTDOOR_INDOOR_UNIT:
        return ((kind, "indoor_unit_id", rel.indoor_unit_id),)
    if kind is RelationshipType.ROOM_TERMINAL:
        return (
            (kind, "air_terminal", rel.air_terminal_id, rel.air_terminal_kind),
            (kind, "terminal_id", rel.terminal_id),
        )
    if kind is RelationshipType.TERMINAL_NETWORK:
        return ((kind, "terminal_id", rel.terminal_id),)
    if kind is RelationshipType.CAD_SEGMENT_NETWORK:
        return tuple((kind, "segment_id", value) for value in rel.segment_ids) + (
            (kind, "cad_handle", rel.cad_handle),
        )
    if kind is RelationshipType.ROOM_NETWORK:
        return ((kind, "room_network", rel.room_id, rel.network_id),)
    if kind is RelationshipType.CAD_ENTITY_ASSIGNMENT:
        return ((kind, "cad_handle", rel.cad_handle),)
    return ()


def _value(source: Any, key: str, default: Any = None) -> Any:
    if isinstance(source, Mapping):
        return source.get(key, default)
    return getattr(source, key, default)


def _has(source: Any, key: str) -> bool:
    return key in source if isinstance(source, Mapping) else hasattr(source, key)


def _as_sequence(value: Any) -> tuple[Any, ...]:
    if value is None:
        return ()
    if isinstance(value, (str, bytes, Mapping)):
        return ()
    if isinstance(value, (list, tuple)):
        return tuple(value)
    try:
        return tuple(value)
    except TypeError:
        return ()


def _unwrap_room_layout(value: Any) -> Any:
    if isinstance(value, Mapping):
        if "cad_room_data" in value:
            return value.get("cad_room_data") or {}
        if "room" in value and "canonical_room_id" not in value:
            return value.get("room") or {}
    return value


def _cad_signature_payload(entity: Any) -> dict[str, Any]:
    kind = _value(entity, "kind")
    return {
        "handle": _value(entity, "handle"),
        "kind": getattr(kind, "value", kind),
        "layer": _value(entity, "layer"),
        "geometry": _value(entity, "geometry", ()),
        "closed": _value(entity, "closed", False),
        "text": _value(entity, "text"),
        "block_name": _value(entity, "block_name"),
    }


def _cad_scope_label(drawing_id: str, session_id: str | None) -> str:
    return f"CAD drawing {drawing_id}" + (f" / session {session_id}" if session_id else "")


__all__ = [
    "CadDrawingContext",
    "IntegrityDiagnostic",
    "IntegrityValidationReport",
    "validate_project_relationships",
]
