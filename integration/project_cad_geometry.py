"""Traceable CAD geometry generation from validated project snapshots."""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import TypeAlias

from integration.project_cad_export import (
    CadSpatialGeometryRef,
    DataAvailability,
    ExportUnsupportedEntry,
    ExportValidationFinding,
    ExportValidationSeverity,
    ProjectCadExportSnapshot,
    _relationship_matches_cad_ref,
    _supported_cad_geometry,
)
from integration.project_cad_export_validation import validate_project_cad_export_snapshot

GeometryKey: TypeAlias = tuple[str, str, str]

LAYER_ROOM_BOUNDARY = "P5_ROOM_BOUNDARY"
LAYER_ROOM_HOLE = "P5_ROOM_HOLE"
LAYER_EQUIPMENT_POINT = "P5_EQUIPMENT_POINT"
LAYER_TERMINAL_POINT = "P5_TERMINAL_POINT"
LAYER_DUCT_ROUTE = "P5_DUCT_ROUTE"
LAYER_VERIFIED_CAD = "P5_VERIFIED_CAD"


@dataclass(frozen=True)
class GeometrySourceReference:
    """Canonical source identity and role for one generated DXF entity."""

    entity_type: str
    entity_id: str
    role: str
    relationship_id: str | None = None
    source_provenance: str | None = None
    source_drawing: str | None = None
    source_identifiers: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        for field_name in ("entity_type", "entity_id", "role"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must be non-empty text.")
        if self.relationship_id is not None and (
            not isinstance(self.relationship_id, str) or not self.relationship_id.strip()
        ):
            raise ValueError("relationship_id must be non-empty text or None.")
        for field_name in ("source_provenance", "source_drawing"):
            value = getattr(self, field_name)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"{field_name} must be non-empty text or None.")
        identifiers = tuple(self.source_identifiers)
        if any(
            not isinstance(item, tuple)
            or len(item) != 2
            or any(not isinstance(value, str) or not value.strip() for value in item)
            for item in identifiers
        ):
            raise ValueError("source_identifiers must contain non-empty string pairs.")
        object.__setattr__(self, "source_identifiers", tuple(sorted(set(identifiers))))


@dataclass(frozen=True)
class GeneratedCadGeometry:
    """Supported metre-coordinate CAD primitive with stable source traceability."""

    key: GeometryKey
    geometry_kind: str
    layer: str
    points_m: tuple[tuple[float, float], ...]
    sources: tuple[GeometrySourceReference, ...]
    closed: bool = False
    bulges: tuple[float, ...] = ()
    drawing_id: str | None = None
    drawing_session_id: str | None = None
    drawing_revision: str | None = None
    import_fingerprint: str | None = None
    cad_handle: str | None = None
    source_units: str | None = None
    source_to_m_scale: float | None = None
    geometry_signature: str | None = None
    rotation_deg: float | None = None
    text: str | None = None
    text_height_m: float | None = None

    def __post_init__(self) -> None:
        if (
            not isinstance(self.key, tuple)
            or len(self.key) != 3
            or any(not isinstance(value, str) or not value for value in self.key)
        ):
            raise ValueError("key must be a three-part non-empty string tuple.")
        if self.geometry_kind not in {"POINT", "LINE", "LWPOLYLINE", "TEXT"}:
            raise ValueError("geometry_kind must be POINT, LINE, LWPOLYLINE, or TEXT.")
        if not isinstance(self.layer, str) or not self.layer.strip():
            raise ValueError("layer must be non-empty text.")
        points = tuple(tuple(point) for point in self.points_m)
        minimum = 1 if self.geometry_kind in {"POINT", "TEXT"} else 2
        if len(points) < minimum:
            raise ValueError("Generated geometry has too few vertices.")
        if self.geometry_kind == "LINE" and len(points) != 2:
            raise ValueError("LINE geometry requires exactly two vertices.")
        if self.geometry_kind in {"POINT", "TEXT"} and len(points) != 1:
            raise ValueError(f"{self.geometry_kind} geometry requires exactly one vertex.")
        if self.rotation_deg is not None and self.geometry_kind not in {"POINT", "TEXT"}:
            raise ValueError("Rotation metadata is supported only for point and text entities.")
        if self.geometry_kind == "TEXT":
            if not isinstance(self.text, str) or not self.text.strip():
                raise ValueError("TEXT geometry requires non-empty text.")
            if (
                isinstance(self.text_height_m, bool)
                or not isinstance(self.text_height_m, (int, float))
                or not math.isfinite(self.text_height_m)
                or self.text_height_m <= 0
            ):
                raise ValueError("TEXT geometry requires a positive finite text_height_m.")
        elif self.text is not None or self.text_height_m is not None:
            raise ValueError("text and text_height_m are supported only for TEXT geometry.")
        if self.rotation_deg is not None and not math.isfinite(float(self.rotation_deg)):
            raise ValueError("Rotation metadata must be finite.")
        if self.geometry_kind != "LWPOLYLINE" and self.bulges:
            raise ValueError("Bulges are supported only by LWPOLYLINE geometry.")
        if self.closed and (
            self.geometry_kind != "LWPOLYLINE" or len(points) < 3
        ):
            raise ValueError("Only a three-or-more-vertex LWPOLYLINE can be closed.")
        if any(
            len(point) != 2 or not all(math.isfinite(value) for value in point)
            for point in points
        ):
            raise ValueError("Generated geometry coordinates must be finite 2D points.")
        bulges = tuple(float(value) for value in self.bulges)
        if any(not math.isfinite(value) for value in bulges):
            raise ValueError("Bulge values must be finite.")
        if bulges and len(bulges) != len(points):
            raise ValueError("Bulge count must match the vertex count.")
        if any(value != 0.0 for value in bulges) and (
            self.drawing_revision is None and self.import_fingerprint is None
        ):
            raise ValueError(
                "Non-zero CAD bulges require a verified drawing revision or fingerprint."
            )
        sources = tuple(self.sources)
        if not sources or any(not isinstance(item, GeometrySourceReference) for item in sources):
            raise ValueError("sources must contain at least one source reference.")
        if not isinstance(self.closed, bool):
            raise TypeError("closed must be a bool.")
        object.__setattr__(self, "points_m", points)
        object.__setattr__(self, "bulges", bulges)
        if self.rotation_deg is not None:
            object.__setattr__(self, "rotation_deg", float(self.rotation_deg))
        object.__setattr__(self, "sources", tuple(sorted(
            set(sources),
            key=lambda item: (
                item.entity_type,
                item.entity_id,
                item.role,
                item.relationship_id or "",
                item.source_provenance or "",
                item.source_drawing or "",
                item.source_identifiers,
            ),
        )))
        for field_name in (
            "drawing_id",
            "drawing_session_id",
            "drawing_revision",
            "import_fingerprint",
            "cad_handle",
            "source_units",
            "geometry_signature",
        ):
            value = getattr(self, field_name)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"{field_name} must be non-empty text or None.")
        if self.source_to_m_scale is not None and (
            isinstance(self.source_to_m_scale, bool)
            or not math.isfinite(float(self.source_to_m_scale))
            or self.source_to_m_scale <= 0
        ):
            raise ValueError("source_to_m_scale must be positive and finite or None.")


@dataclass(frozen=True)
class ProjectCadGeometry:
    """Generated supported geometry plus explicit unavailable-object records."""

    project_key: str | None
    units: str
    entities: tuple[GeneratedCadGeometry, ...]
    unavailable: tuple[ExportUnsupportedEntry, ...]
    findings: tuple[ExportValidationFinding, ...]

    def __post_init__(self) -> None:
        if self.units != "meters":
            raise ValueError("ProjectCadGeometry output units must be meters.")
        if self.project_key is not None and not self.project_key.strip():
            raise ValueError("project_key must be non-empty text or None.")
        entities = tuple(self.entities)
        if any(not isinstance(item, GeneratedCadGeometry) for item in entities):
            raise TypeError("entities must contain GeneratedCadGeometry values.")
        if len({item.key for item in entities}) != len(entities):
            raise ValueError("Generated geometry keys must be unique.")
        cad_sources = [
            (item.drawing_id, item.cad_handle)
            for item in entities
            if item.cad_handle is not None
        ]
        if len(set(cad_sources)) != len(cad_sources):
            raise ValueError("A scoped source CAD entity cannot be written more than once.")
        unavailable = tuple(self.unavailable)
        if any(not isinstance(item, ExportUnsupportedEntry) for item in unavailable):
            raise TypeError("unavailable must contain ExportUnsupportedEntry values.")
        findings = tuple(self.findings)
        if any(not isinstance(item, ExportValidationFinding) for item in findings):
            raise TypeError("findings must contain ExportValidationFinding values.")
        object.__setattr__(self, "entities", tuple(sorted(entities, key=lambda item: item.key)))
        object.__setattr__(self, "unavailable", tuple(sorted(
            unavailable,
            key=lambda item: (
                item.entity_type,
                item.entity_id or "",
                item.field_name,
                item.reason,
            ),
        )))
        object.__setattr__(self, "findings", tuple(sorted(
            findings,
            key=lambda item: (
                item.severity.value,
                item.code.value,
                item.entity_type,
                item.entity_id or "",
                item.message,
            ),
        )))


class ProjectCadGeometryError(ValueError):
    """Raised when critical snapshot findings prevent geometry generation."""

    def __init__(self, findings: tuple[ExportValidationFinding, ...]):
        self.findings = tuple(findings)
        details = "; ".join(
            f"{item.code.value}: {item.message}"
            for item in self.findings
            if item.severity is ExportValidationSeverity.ERROR
        )
        super().__init__(details or "Project snapshot is not valid for geometry generation.")


def _available_cad_entity(
    ref: CadSpatialGeometryRef,
    *,
    key: GeometryKey,
    layer: str,
    sources: tuple[GeometrySourceReference, ...],
) -> GeneratedCadGeometry | None:
    if ref.availability is not DataAvailability.AVAILABLE:
        return None
    if any(value != 0.0 for value in ref.bulges) and (
        ref.drawing_revision is None and ref.import_fingerprint is None
    ):
        return None
    if any(
        len(point) > 2 and any(value != 0.0 for value in point[2:])
        for point in ref.points_m
    ):
        return None
    points = tuple((point[0], point[1]) for point in ref.points_m)
    if ref.entity_kind == "LINE" and len(points) == 2 and not ref.bulges:
        kind = "LINE"
        closed = False
    elif ref.entity_kind in {"LWPOLYLINE", "POLYLINE"} and len(points) >= (
        3 if ref.closed else 2
    ):
        kind = "LWPOLYLINE"
        closed = ref.closed
    else:
        return None
    bulges = ref.bulges
    if bulges and len(bulges) != len(points):
        return None
    return GeneratedCadGeometry(
        key=key,
        geometry_kind=kind,
        layer=layer,
        points_m=points,
        sources=sources,
        closed=closed,
        bulges=bulges,
        drawing_id=ref.drawing_id,
        drawing_session_id=ref.drawing_session_id,
        drawing_revision=ref.drawing_revision,
        import_fingerprint=ref.import_fingerprint,
        cad_handle=ref.cad_handle,
        source_units=ref.source_units,
        source_to_m_scale=ref.source_to_m_scale,
        geometry_signature=ref.geometry_signature,
    )


def _cad_unavailability(ref: CadSpatialGeometryRef) -> DataAvailability:
    if ref.availability is DataAvailability.AVAILABLE:
        return DataAvailability.UNSUPPORTED_GEOMETRY
    if ref.source_to_m_scale is None:
        return DataAvailability.UNIT_CONVERSION_UNVERIFIED
    return DataAvailability.CAD_GEOMETRY_UNAVAILABLE


def generate_project_cad_geometry(
    snapshot: ProjectCadExportSnapshot,
) -> ProjectCadGeometry:
    """Generate only supported geometry explicitly carried by a validated snapshot."""
    findings = validate_project_cad_export_snapshot(snapshot)
    errors = tuple(
        finding
        for finding in findings
        if finding.severity is ExportValidationSeverity.ERROR
    )
    if errors:
        raise ProjectCadGeometryError(errors)

    entities_by_key: dict[GeometryKey, GeneratedCadGeometry] = {}
    unavailable: list[ExportUnsupportedEntry] = list(snapshot.unsupported_items)
    consumed_cad_refs: set[tuple[str | None, str]] = set()

    def record_unavailable(
        entity_type: str,
        entity_id: str | None,
        field_name: str,
        reason: str,
        availability: DataAvailability = DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
    ) -> None:
        unavailable.append(ExportUnsupportedEntry(
            entity_type=entity_type,
            entity_id=entity_id,
            field_name=field_name,
            reason=reason,
            availability=availability,
        ))

    def record_cad_unavailable(
        ref: CadSpatialGeometryRef,
        entity_type: str,
        entity_id: str,
        reason: str,
        availability: DataAvailability,
    ) -> None:
        record_unavailable(
            entity_type, entity_id, "cad_geometry", reason, availability
        )
        record_unavailable(
            "cad_entity", ref.cad_handle, "geometry", reason, availability
        )

    def add_entity(entity: GeneratedCadGeometry) -> None:
        existing = entities_by_key.get(entity.key)
        if existing is None:
            entities_by_key[entity.key] = entity
            return
        if (
            existing.geometry_kind != entity.geometry_kind
            or existing.points_m != entity.points_m
            or existing.closed != entity.closed
            or existing.bulges != entity.bulges
            or existing.drawing_id != entity.drawing_id
            or existing.drawing_session_id != entity.drawing_session_id
            or existing.drawing_revision != entity.drawing_revision
            or existing.import_fingerprint != entity.import_fingerprint
            or existing.cad_handle != entity.cad_handle
            or existing.geometry_signature != entity.geometry_signature
        ):
            raise ValueError(f"Conflicting geometry shares export key {entity.key!r}.")
        entities_by_key[entity.key] = GeneratedCadGeometry(
            key=existing.key,
            geometry_kind=existing.geometry_kind,
            layer=existing.layer,
            points_m=existing.points_m,
            sources=existing.sources + entity.sources,
            closed=existing.closed,
            bulges=existing.bulges,
            drawing_id=existing.drawing_id,
            drawing_session_id=existing.drawing_session_id,
            drawing_revision=existing.drawing_revision,
            import_fingerprint=existing.import_fingerprint,
            cad_handle=existing.cad_handle,
            source_units=existing.source_units,
            source_to_m_scale=existing.source_to_m_scale,
            geometry_signature=existing.geometry_signature,
        )

    for room in snapshot.rooms:
        if (
            room.geometry_availability is not DataAvailability.AVAILABLE
            or len(room.exterior_polygon_m) < 3
        ):
            record_unavailable(
                "room",
                room.project_room_id,
                "exterior_polygon",
                "Canonical room exterior boundary is unavailable.",
            )
            continue
        add_entity(GeneratedCadGeometry(
            key=("room", room.project_room_id, "boundary"),
            geometry_kind="LWPOLYLINE",
            layer=LAYER_ROOM_BOUNDARY,
            points_m=room.exterior_polygon_m,
            sources=(GeometrySourceReference(
                "room",
                room.project_room_id,
                "canonical_exterior_boundary",
                source_drawing=room.source_drawing,
                source_identifiers=tuple(room.source_identifiers.items()),
            ),),
            closed=True,
        ))
        for index, hole in enumerate(room.interior_holes_m):
            if len(hole) < 3:
                record_unavailable(
                    "room",
                    room.project_room_id,
                    f"interior_hole:{index}",
                    "Canonical room interior hole has fewer than three vertices.",
                )
                continue
            add_entity(GeneratedCadGeometry(
                key=("room", room.project_room_id, f"hole:{index}"),
                geometry_kind="LWPOLYLINE",
                layer=LAYER_ROOM_HOLE,
                points_m=hole,
                sources=(GeometrySourceReference(
                    "room",
                    room.project_room_id,
                    f"canonical_interior_hole:{index}",
                    source_drawing=room.source_drawing,
                    source_identifiers=tuple(room.source_identifiers.items()),
                ),),
                closed=True,
            ))

    for equipment in snapshot.equipment:
        identity = equipment.persistent_id
        ref = equipment.cad_ref
        equipment_relationships = [
            relationship
            for relationship in snapshot.relationships
            if identity is not None
            and _relationship_matches_cad_ref(relationship, ref)
            and relationship.relationship_type == (
                "room_indoor_unit"
                if equipment.equipment_role == "indoor_unit"
                else "outdoor_indoor_unit"
            )
            and (
                (
                    equipment.equipment_role == "indoor_unit"
                    and relationship.indoor_unit_id == identity
                )
                or (
                    equipment.equipment_role == "outdoor_unit"
                    and relationship.component_id == identity
                )
            )
        ] if ref is not None else []
        if ref is not None and equipment_relationships:
            consumed_cad_refs.add((ref.drawing_id, ref.cad_handle))
        verified_ref = ref if equipment_relationships else None
        if equipment.placement.has_coordinates and identity is not None:
            add_entity(GeneratedCadGeometry(
                key=("equipment", identity, "placement"),
                geometry_kind="POINT",
                layer=LAYER_EQUIPMENT_POINT,
                points_m=((equipment.placement.x_m, equipment.placement.y_m),),
                rotation_deg=equipment.placement.rotation_deg,
                sources=(GeometrySourceReference(
                    equipment.equipment_role,
                    identity,
                    "verified_physical_placement",
                    relationship_id=(
                        equipment_relationships[0].relationship_id
                        if len(equipment_relationships) == 1
                        else None
                    ),
                    source_provenance=equipment.placement.source,
                ),),
                drawing_id=verified_ref.drawing_id if verified_ref is not None else None,
                drawing_session_id=(
                    verified_ref.drawing_session_id
                    if verified_ref is not None
                    else None
                ),
                drawing_revision=(
                    verified_ref.drawing_revision if verified_ref is not None else None
                ),
                import_fingerprint=(
                    verified_ref.import_fingerprint if verified_ref is not None else None
                ),
                cad_handle=verified_ref.cad_handle if verified_ref is not None else None,
                source_units=verified_ref.source_units if verified_ref is not None else None,
                source_to_m_scale=(
                    verified_ref.source_to_m_scale if verified_ref is not None else None
                ),
                geometry_signature=(
                    verified_ref.geometry_signature if verified_ref is not None else None
                ),
            ))
        elif identity is not None and ref is not None:
            if not equipment_relationships:
                record_unavailable(
                    equipment.equipment_role,
                    identity,
                    "cad_relationship",
                    "No resolved P2 relationship verifies this equipment CAD reference.",
                    DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
                )
                continue
            entity = (
                _available_cad_entity(
                    ref,
                    key=("cad_entity", ref.drawing_id or "", ref.cad_handle),
                    layer=LAYER_VERIFIED_CAD,
                    sources=tuple(
                        GeometrySourceReference(
                            equipment.equipment_role,
                            identity,
                            "explicit_cad_relationship",
                            relationship_id=relationship.relationship_id,
                        )
                        for relationship in equipment_relationships
                    ),
                )
            )
            if entity is not None:
                add_entity(entity)
            else:
                record_cad_unavailable(
                    ref,
                    equipment.equipment_role,
                    identity,
                    "Equipment CAD reference is unavailable or unsupported.",
                    _cad_unavailability(ref),
                )
        else:
            record_unavailable(
                equipment.equipment_role,
                identity,
                "placement",
                "Equipment has no verified physical placement.",
                DataAvailability.COORDINATE_UNAVAILABLE,
            )

    for terminal in snapshot.terminals:
        ref = terminal.cad_ref
        relationship_id = terminal.metadata.get("relationship_id")
        terminal_relationship = next((
            relationship
            for relationship in snapshot.relationships
            if relationship.relationship_id == relationship_id
            and relationship.relationship_type == "room_terminal"
            and relationship.status == "resolved"
            and relationship.air_terminal_id == terminal.air_terminal_id
            and relationship.room_id == terminal.project_room_id
            and relationship.system_id == terminal.system_id
        ), None)
        cad_relationship = (
            terminal_relationship
            if ref is not None
            and terminal_relationship is not None
            and _relationship_matches_cad_ref(terminal_relationship, ref)
            else None
        )
        if ref is not None and cad_relationship is not None:
            consumed_cad_refs.add((ref.drawing_id, ref.cad_handle))
        verified_ref = ref if cad_relationship is not None else None
        if terminal.placement.has_coordinates and terminal.air_terminal_id is not None:
            add_entity(GeneratedCadGeometry(
                key=("air_terminal", terminal.air_terminal_id, "placement"),
                geometry_kind="POINT",
                layer=LAYER_TERMINAL_POINT,
                points_m=((terminal.placement.x_m, terminal.placement.y_m),),
                rotation_deg=terminal.placement.rotation_deg,
                sources=(GeometrySourceReference(
                    "air_terminal",
                    terminal.air_terminal_id,
                    "verified_physical_placement",
                    relationship_id=(
                        terminal_relationship.relationship_id
                        if terminal_relationship is not None
                        else None
                    ),
                    source_provenance=terminal.placement.source,
                ),),
                drawing_id=verified_ref.drawing_id if verified_ref is not None else None,
                drawing_session_id=(
                    verified_ref.drawing_session_id
                    if verified_ref is not None
                    else None
                ),
                drawing_revision=(
                    verified_ref.drawing_revision if verified_ref is not None else None
                ),
                import_fingerprint=(
                    verified_ref.import_fingerprint if verified_ref is not None else None
                ),
                cad_handle=verified_ref.cad_handle if verified_ref is not None else None,
                source_units=verified_ref.source_units if verified_ref is not None else None,
                source_to_m_scale=(
                    verified_ref.source_to_m_scale if verified_ref is not None else None
                ),
                geometry_signature=(
                    verified_ref.geometry_signature if verified_ref is not None else None
                ),
            ))
        elif (
            terminal.air_terminal_id is not None
            and ref is not None
            and terminal_relationship is not None
        ):
            entity = _available_cad_entity(
                ref,
                key=("cad_entity", ref.drawing_id or "", ref.cad_handle),
                layer=LAYER_VERIFIED_CAD,
                sources=(GeometrySourceReference(
                    "air_terminal",
                    terminal.air_terminal_id,
                    "explicit_cad_relationship",
                    relationship_id=terminal_relationship.relationship_id,
                ),),
            )
            if entity is not None:
                add_entity(entity)
            else:
                record_cad_unavailable(
                    ref,
                    "air_terminal",
                    terminal.air_terminal_id,
                    "Terminal CAD reference is unavailable or unsupported.",
                    _cad_unavailability(ref),
                )
        else:
            record_unavailable(
                "air_terminal",
                terminal.air_terminal_id or terminal.terminal_id,
                "placement",
                "Terminal identity or verified physical placement is unavailable.",
                DataAvailability.COORDINATE_UNAVAILABLE,
            )

    for network in snapshot.networks:
        for node in network.nodes:
            ref = node.cad_ref
            node_relationships = [
                relationship
                for relationship in snapshot.relationships
                if relationship.relationship_type == "cad_entity_assignment"
                and relationship.node_id == node.node_id
                and ref is not None
                and _relationship_matches_cad_ref(relationship, ref)
            ]
            if ref is not None and node_relationships:
                consumed_cad_refs.add((ref.drawing_id, ref.cad_handle))
            verified_ref = ref if node_relationships else None
            if node.placement.has_coordinates:
                add_entity(GeneratedCadGeometry(
                    key=("duct_node", node.node_id, "placement"),
                    geometry_kind="POINT",
                    layer=LAYER_DUCT_ROUTE,
                    points_m=((node.placement.x_m, node.placement.y_m),),
                    sources=(GeometrySourceReference(
                        "duct_node",
                        node.node_id,
                        "verified_node_placement",
                        relationship_id=(
                            node_relationships[0].relationship_id
                            if len(node_relationships) == 1
                            else None
                        ),
                        source_provenance=node.placement.source,
                    ),),
                    drawing_id=verified_ref.drawing_id if verified_ref is not None else None,
                    drawing_session_id=(
                        verified_ref.drawing_session_id
                        if verified_ref is not None
                        else None
                    ),
                    drawing_revision=(
                        verified_ref.drawing_revision if verified_ref is not None else None
                    ),
                    import_fingerprint=(
                        verified_ref.import_fingerprint
                        if verified_ref is not None
                        else None
                    ),
                    cad_handle=verified_ref.cad_handle if verified_ref is not None else None,
                    source_units=verified_ref.source_units if verified_ref is not None else None,
                    source_to_m_scale=(
                        verified_ref.source_to_m_scale if verified_ref is not None else None
                    ),
                    geometry_signature=(
                        verified_ref.geometry_signature if verified_ref is not None else None
                    ),
                ))
            elif ref is not None and node_relationships:
                entity = _available_cad_entity(
                    ref,
                    key=("cad_entity", ref.drawing_id or "", ref.cad_handle),
                    layer=LAYER_VERIFIED_CAD,
                    sources=(GeometrySourceReference(
                        "duct_node",
                        node.node_id,
                        "explicit_cad_relationship",
                        relationship_id=(
                            node_relationships[0].relationship_id
                            if len(node_relationships) == 1
                            else None
                        ),
                    ),),
                )
                if entity is not None:
                    add_entity(entity)
                else:
                    record_cad_unavailable(
                        ref,
                        "duct_node",
                        node.node_id,
                        "Node CAD reference is unavailable or unsupported.",
                        _cad_unavailability(ref),
                    )
            else:
                record_unavailable(
                    "duct_node",
                    node.node_id,
                    "placement",
                    "Node has no verified physical placement or resolved CAD relationship.",
                    DataAvailability.COORDINATE_UNAVAILABLE,
                )
        for segment in network.segments:
            ref = segment.cad_ref
            route_relationships = [
                relation
                for relation in snapshot.relationships
                if relation.relationship_type == "cad_segment_network"
                and relation.network_id == network.network_id
                and segment.segment_id in relation.segment_ids
                and ref is not None
                and _relationship_matches_cad_ref(relation, ref)
            ]
            if ref is not None and route_relationships:
                consumed_cad_refs.add((ref.drawing_id, ref.cad_handle))
            if (
                segment.geometry_availability is DataAvailability.AVAILABLE
                and ref is not None
                and _supported_cad_geometry(ref, polyline_only=True)
            ):
                route_sources = tuple(
                    GeometrySourceReference(
                        "duct_segment",
                        segment.segment_id,
                        "verified_spatial_route",
                        relationship_id=relation.relationship_id,
                    )
                    for relation in route_relationships
                )
                entity = (
                    _available_cad_entity(
                        ref,
                        key=("cad_entity", ref.drawing_id or "", ref.cad_handle),
                        layer=LAYER_DUCT_ROUTE,
                        sources=route_sources,
                    )
                    if route_relationships
                    else None
                )
                if entity is not None:
                    add_entity(entity)
                    continue
            route_availability = (
                DataAvailability.UNSUPPORTED_GEOMETRY
                if ref is not None and ref.entity_kind == "LINE"
                else (
                    _cad_unavailability(ref)
                    if ref is not None
                    else DataAvailability.CAD_GEOMETRY_UNAVAILABLE
                )
            )
            record_unavailable(
                "duct_segment",
                segment.segment_id,
                "spatial_route",
                (
                    "Duct route geometry requires a supported POLYLINE or "
                    "LWPOLYLINE; LINE entities are not accepted."
                    if ref is not None and ref.entity_kind == "LINE"
                    else "P4 topology and engineering lengths do not establish CAD route geometry."
                ),
                route_availability,
            )
            if ref is not None and route_relationships:
                record_unavailable(
                    "cad_entity",
                    ref.cad_handle,
                    "geometry",
                    "CAD route reference is unavailable or unsupported.",
                    route_availability,
                )

    for ref in snapshot.cad_references:
        key = (ref.drawing_id, ref.cad_handle)
        if key in consumed_cad_refs:
            continue
        related_records = [
            relationship
            for relationship in snapshot.relationships
            if _relationship_matches_cad_ref(relationship, ref)
        ]
        if not related_records:
            record_unavailable(
                "cad_entity",
                ref.cad_handle,
                "geometry",
                "No resolved P2 relationship verifies this CAD entity for export.",
                DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
            )
            continue
        cad_sources = tuple(
            GeometrySourceReference(
                "relationship",
                relationship.relationship_id,
                relationship.relationship_type,
                relationship_id=relationship.relationship_id,
            )
            for relationship in related_records
        )
        entity = _available_cad_entity(
            ref,
            key=("cad_entity", ref.drawing_id or "", ref.cad_handle),
            layer=LAYER_VERIFIED_CAD,
            sources=cad_sources,
        )
        if entity is not None:
            add_entity(entity)
        else:
            record_unavailable(
                "cad_entity",
                ref.cad_handle,
                "geometry",
                "CAD reference is unverified or uses unsupported geometry.",
                _cad_unavailability(ref),
            )

    return ProjectCadGeometry(
        project_key=snapshot.project_key,
        units="meters",
        entities=tuple(entities_by_key.values()),
        unavailable=tuple(unavailable),
        findings=findings,
    )


__all__ = [
    "GeneratedCadGeometry",
    "GeometrySourceReference",
    "ProjectCadGeometry",
    "ProjectCadGeometryError",
    "generate_project_cad_geometry",
]
