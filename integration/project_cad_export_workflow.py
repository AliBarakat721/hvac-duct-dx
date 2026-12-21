"""Snapshot validation and capability readiness for Unified Project CAD Export."""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Mapping, Sequence

from integration.project_cad_export import (
    CadSpatialGeometryRef,
    DataAvailability,
    ExportReadiness,
    ExportValidationCode,
    ExportValidationFinding,
    ExportValidationSeverity,
    ProjectCadExportRequest,
    ProjectCadExportResult,
    ProjectCadExportSnapshot,
    SpatialPlacement,
    _relationship_matches_cad_ref,
    _supported_cad_geometry,
    build_project_cad_export_snapshot,
)
from integration.project_cad_export_validation import validate_project_cad_export_snapshot


@dataclass(frozen=True)
class ExportObjectReadiness:
    """Whether one canonical project object can contribute verified DXF geometry."""

    entity_type: str
    entity_id: str | None
    exportable: bool
    reason: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.entity_type, str) or not self.entity_type.strip():
            raise ValueError("entity_type must be non-empty text.")
        if self.entity_id is not None and (
            not isinstance(self.entity_id, str) or not self.entity_id.strip()
        ):
            raise ValueError("entity_id must be non-empty text or None.")
        if not isinstance(self.exportable, bool):
            raise TypeError("exportable must be a bool.")
        if self.reason is not None and not isinstance(self.reason, str):
            raise TypeError("reason must be text or None.")
        if self.exportable and self.reason is not None:
            raise ValueError("Exportable objects must not have an unavailable reason.")
        if not self.exportable and not self.reason:
            raise ValueError("Unavailable objects require an explicit reason.")


@dataclass(frozen=True)
class ProjectCadExportReadiness:
    """Capability report that distinguishes valid snapshots from spatial coverage."""

    state: ExportReadiness
    snapshot_built: bool
    structurally_valid: bool
    dxf_export_possible: bool
    full_spatial_coverage: bool
    objects: tuple[ExportObjectReadiness, ...]
    findings: tuple[ExportValidationFinding, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.state, ExportReadiness):
            raise TypeError("state must be an ExportReadiness.")
        for name in (
            "snapshot_built",
            "structurally_valid",
            "dxf_export_possible",
            "full_spatial_coverage",
        ):
            if not isinstance(getattr(self, name), bool):
                raise TypeError(f"{name} must be a bool.")
        objects = tuple(self.objects)
        if any(not isinstance(item, ExportObjectReadiness) for item in objects):
            raise TypeError("objects must contain ExportObjectReadiness values.")
        findings = tuple(self.findings)
        if any(not isinstance(item, ExportValidationFinding) for item in findings):
            raise TypeError("findings must contain ExportValidationFinding values.")
        if self.dxf_export_possible and (
            not self.snapshot_built or not self.structurally_valid
        ):
            raise ValueError("DXF export cannot be possible for an invalid or absent snapshot.")
        if self.full_spatial_coverage and (
            not self.dxf_export_possible or any(not item.exportable for item in objects)
        ):
            raise ValueError("Full spatial coverage requires every object to be exportable.")
        if self.dxf_export_possible != (self.state is not ExportReadiness.NOT_READY):
            raise ValueError("Readiness state must agree with DXF export capability.")
        if self.state is ExportReadiness.READY and any(
            item.severity is not ExportValidationSeverity.INFO for item in findings
        ):
            raise ValueError("READY state cannot contain error or warning findings.")
        if self.state is ExportReadiness.READY_WITH_WARNINGS and not any(
            item.severity is ExportValidationSeverity.WARNING for item in findings
        ):
            raise ValueError("READY_WITH_WARNINGS requires at least one warning.")
        object.__setattr__(self, "objects", objects)
        object.__setattr__(self, "findings", findings)

    @property
    def exportable_objects(self) -> tuple[ExportObjectReadiness, ...]:
        return tuple(item for item in self.objects if item.exportable)

    @property
    def unavailable_objects(self) -> tuple[ExportObjectReadiness, ...]:
        return tuple(item for item in self.objects if not item.exportable)


@dataclass(frozen=True)
class ProjectCadExportWorkflowResult:
    """Immutable snapshot, validation, and readiness result for one export request."""

    result: ProjectCadExportResult
    readiness: ProjectCadExportReadiness

    def __post_init__(self) -> None:
        if not isinstance(self.result, ProjectCadExportResult):
            raise TypeError("result must be a ProjectCadExportResult.")
        if not isinstance(self.readiness, ProjectCadExportReadiness):
            raise TypeError("readiness must be a ProjectCadExportReadiness.")
        if self.result.snapshot is None or not self.readiness.snapshot_built:
            raise ValueError("Workflow result requires a built snapshot.")
        if self.result.findings != self.readiness.findings:
            raise ValueError("Validation and readiness findings must be identical.")
        if self.result.readiness is not self.readiness.state:
            raise ValueError("Result and capability readiness states must agree.")

    @property
    def snapshot(self) -> ProjectCadExportSnapshot:
        snapshot = self.result.snapshot
        if snapshot is None:
            raise RuntimeError("Validated export workflow has no snapshot.")
        return snapshot


def _placement_available(placement: SpatialPlacement) -> bool:
    return placement.availability is DataAvailability.AVAILABLE and placement.has_coordinates


def _cad_ref_available(
    snapshot: ProjectCadExportSnapshot,
    ref: CadSpatialGeometryRef | None,
) -> bool:
    if ref is None or not _supported_cad_geometry(ref):
        return False
    if not any(
        _relationship_matches_cad_ref(relationship, ref)
        for relationship in snapshot.relationships
    ):
        return False
    return True


def _object_readiness(snapshot: ProjectCadExportSnapshot) -> tuple[ExportObjectReadiness, ...]:
    objects: list[ExportObjectReadiness] = []
    for room in snapshot.rooms:
        is_valid = (
            room.geometry_availability is DataAvailability.AVAILABLE
            and len(room.exterior_polygon_m) >= 3
        )
        objects.append(ExportObjectReadiness(
            "room",
            room.project_room_id,
            is_valid,
            None if is_valid else "Canonical exterior boundary geometry is unavailable.",
        ))
    for equipment in snapshot.equipment:
        identity = equipment.persistent_id
        cad_relationships = [
            relationship
            for relationship in snapshot.relationships
            if identity is not None
            and _cad_ref_available(snapshot, equipment.cad_ref)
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
            and equipment.cad_ref is not None
            and _relationship_matches_cad_ref(relationship, equipment.cad_ref)
        ]
        is_valid = (
            identity is not None
            and (
                _placement_available(equipment.placement)
                or bool(cad_relationships)
            )
        )
        reason = (
            None if is_valid
            else "No verified physical placement or supported CAD geometry is available."
        )
        objects.append(ExportObjectReadiness(
            equipment.equipment_role,
            equipment.persistent_id,
            is_valid,
            reason,
        ))
    for terminal in snapshot.terminals:
        relationship_id = terminal.metadata.get("relationship_id")
        cad_relationship = next((
            relationship
            for relationship in snapshot.relationships
            if relationship.relationship_id == relationship_id
            and relationship.relationship_type == "room_terminal"
            and relationship.air_terminal_id == terminal.air_terminal_id
            and _cad_ref_available(snapshot, terminal.cad_ref)
            and terminal.cad_ref is not None
            and _relationship_matches_cad_ref(relationship, terminal.cad_ref)
        ), None)
        is_valid = (
            terminal.air_terminal_id is not None
            and (
                _placement_available(terminal.placement)
                or cad_relationship is not None
            )
        )
        reason = (
            None if is_valid
            else "Terminal identity or verified physical placement is unavailable."
        )
        objects.append(ExportObjectReadiness(
            "air_terminal",
            terminal.air_terminal_id or terminal.terminal_id,
            is_valid,
            reason,
        ))
    for network in snapshot.networks:
        if not network.segments:
            objects.append(ExportObjectReadiness(
                "duct_network",
                network.network_id,
                False,
                "Network topology has no verified spatial route segments.",
            ))
        for segment in network.segments:
            is_valid = (
                segment.geometry_availability is DataAvailability.AVAILABLE
                and segment.cad_ref is not None
                and _cad_ref_available(snapshot, segment.cad_ref)
                and _supported_cad_geometry(
                    segment.cad_ref, polyline_only=True)
                and any(
                    relationship.relationship_type == "cad_segment_network"
                    and relationship.network_id == network.network_id
                    and segment.segment_id in relationship.segment_ids
                    and _relationship_matches_cad_ref(relationship, segment.cad_ref)
                    for relationship in snapshot.relationships
                )
            )
            objects.append(ExportObjectReadiness(
                "duct_segment",
                segment.segment_id,
                is_valid,
                None if is_valid else (
                    "Duct route geometry requires a supported POLYLINE or "
                    "LWPOLYLINE; LINE entities are not accepted."
                    if segment.cad_ref is not None
                    and segment.cad_ref.entity_kind == "LINE"
                    else "P4 topology does not establish a spatial CAD route."
                ),
            ))
    attached_refs = {
        (ref.drawing_id, ref.cad_handle)
        for item in (
            *snapshot.equipment,
            *snapshot.terminals,
        )
        for ref in (item.cad_ref,)
        if ref is not None
    }
    attached_refs.update(
        (segment.cad_ref.drawing_id, segment.cad_ref.cad_handle)
        for network in snapshot.networks
        for segment in network.segments
        if segment.cad_ref is not None
    )
    for ref in snapshot.cad_references:
        if (ref.drawing_id, ref.cad_handle) not in attached_refs:
            objects.append(ExportObjectReadiness(
                "cad_entity",
                f"{ref.drawing_id or ''}:{ref.cad_handle}",
                _cad_ref_available(snapshot, ref),
                None if _cad_ref_available(snapshot, ref) else "CAD geometry is unavailable or unsupported.",
            ))
    for unsupported in snapshot.unsupported_items:
        objects.append(ExportObjectReadiness(
            unsupported.entity_type,
            unsupported.entity_id,
            False,
            f"{unsupported.field_name}: {unsupported.reason}",
        ))
    return tuple(sorted(objects, key=lambda item: (
        item.entity_type, item.entity_id or "", item.exportable, item.reason or ""
    )))


def build_project_cad_export_workflow(
    request: ProjectCadExportRequest,
    *,
    project_room_service: object,
    project_relationships: object,
    confirmed_selections: Mapping[tuple[str, str], object] | None = None,
    cart: Mapping[str, Mapping[str, object]] | None = None,
    project_components: Mapping[str, object] | None = None,
    p4_state: Mapping[str, object] | None = None,
    unified_dependencies: Mapping[str, Mapping[str, object]] | None = None,
    project_name: str | None = None,
    schema_version: int | None = None,
    units: str = "meters",
    cad_drawings: Sequence[object] = (),
    verified_placements: Sequence[object] = (),
    cad_layer_categories: Mapping[str, Mapping[str, str]] | None = None,
    metadata: Mapping[str, object] | None = None,
    source_diagnostics: Sequence[str] = (),
) -> ProjectCadExportWorkflowResult:
    """Build, validate, and assess one immutable export snapshot."""
    if not isinstance(request, ProjectCadExportRequest):
        raise TypeError("request must be a ProjectCadExportRequest.")
    snapshot = build_project_cad_export_snapshot(
        project_room_service=project_room_service,
        project_relationships=project_relationships,
        confirmed_selections=confirmed_selections,
        cart=cart,
        project_components=project_components,
        p4_state=p4_state,
        unified_dependencies=unified_dependencies,
        project_key=request.project_key,
        project_name=project_name,
        schema_version=schema_version,
        units=units,
        cad_drawings=cad_drawings,
        verified_placements=verified_placements,
        cad_layer_categories=cad_layer_categories,
        metadata=metadata,
    )
    findings = validate_project_cad_export_snapshot(snapshot)
    diagnostics = tuple(source_diagnostics)
    if any(not isinstance(item, str) or not item.strip() for item in diagnostics):
        raise ValueError("source_diagnostics must contain non-empty strings.")
    findings += tuple(
        ExportValidationFinding(
            ExportValidationCode.UNSUPPORTED_EXPORT_METADATA,
            ExportValidationSeverity.WARNING,
            "source_evidence",
            f"source-{index + 1}",
            message.strip(),
        )
        for index, message in enumerate(sorted(set(diagnostics)))
    )
    structural_errors = any(
        item.severity is ExportValidationSeverity.ERROR for item in findings
    )
    objects = _object_readiness(snapshot)
    has_exportable_geometry = any(item.exportable for item in objects)
    if not has_exportable_geometry:
        findings += (
            ExportValidationFinding(
                ExportValidationCode.MISSING_EXPORT_GEOMETRY,
                ExportValidationSeverity.WARNING,
                "project",
                snapshot.project_key,
                "No supported verified geometry is available for DXF export.",
            ),
        )
    for obj in objects:
        if not obj.exportable and not any(
            item.entity_type == obj.entity_type
            and item.entity_id == obj.entity_id
            and item.severity is ExportValidationSeverity.WARNING
            for item in findings
        ):
            findings += (
                ExportValidationFinding(
                    ExportValidationCode.UNSUPPORTED_EXPORT_METADATA,
                    ExportValidationSeverity.WARNING,
                    obj.entity_type,
                    obj.entity_id,
                    obj.reason or "Object geometry is unavailable.",
                ),
            )
    findings = tuple(sorted(findings, key=lambda item: (
        item.severity.value,
        item.code.value,
        item.entity_type,
        item.entity_id or "",
        item.message,
    )))
    export_possible = not structural_errors and has_exportable_geometry
    full_coverage = (
        export_possible
        and all(item.exportable for item in objects)
        and not any(
            item.severity is ExportValidationSeverity.WARNING
            for item in findings
        )
    )
    has_warnings = any(
        item.severity is ExportValidationSeverity.WARNING for item in findings
    )
    if not export_possible:
        state = ExportReadiness.NOT_READY
    elif has_warnings or not full_coverage:
        state = ExportReadiness.READY_WITH_WARNINGS
    else:
        state = ExportReadiness.READY
    result = ProjectCadExportResult(
        request=request,
        snapshot=snapshot,
        findings=findings,
        readiness=state,
    )
    readiness = ProjectCadExportReadiness(
        state=state,
        snapshot_built=True,
        structurally_valid=not structural_errors,
        dxf_export_possible=export_possible,
        full_spatial_coverage=full_coverage,
        objects=objects,
        findings=findings,
    )
    return ProjectCadExportWorkflowResult(result=result, readiness=readiness)


__all__ = [
    "ExportObjectReadiness",
    "ProjectCadExportReadiness",
    "ProjectCadExportWorkflowResult",
    "build_project_cad_export_workflow",
]
