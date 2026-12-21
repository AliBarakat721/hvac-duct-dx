"""Application service coordinating project snapshot, readiness, geometry and DXF."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from integration.project_cad_dxf import ProjectCadDxfWriteResult, write_project_cad_dxf
from integration.project_cad_export import (
    ExportValidationSeverity,
    ProjectCadExportRequest,
)
from integration.project_cad_export_workflow import (
    ProjectCadExportWorkflowResult,
    build_project_cad_export_workflow,
)
from integration.project_cad_geometry import ProjectCadGeometry, generate_project_cad_geometry
from integration.project_relationships import ProjectRelationshipRegistry
from integration.project_room_service import ProjectRoomService


class ProjectCadExportBlockedError(RuntimeError):
    """Raised when validation/readiness does not permit any DXF output."""

    def __init__(self, workflow: ProjectCadExportWorkflowResult):
        self.workflow = workflow
        messages = "; ".join(
            finding.message
            for finding in workflow.readiness.findings
            if finding.severity is ExportValidationSeverity.ERROR
        )
        super().__init__(
            messages or "No supported verified geometry is ready for DXF export."
        )


@dataclass(frozen=True)
class ProjectCadExportExecutionResult:
    """Completed local export result with readiness and source traceability."""

    workflow: ProjectCadExportWorkflowResult
    geometry: ProjectCadGeometry
    dxf: ProjectCadDxfWriteResult

    def __post_init__(self) -> None:
        if not isinstance(self.workflow, ProjectCadExportWorkflowResult):
            raise TypeError("workflow must be a ProjectCadExportWorkflowResult.")
        if not isinstance(self.geometry, ProjectCadGeometry):
            raise TypeError("geometry must be a ProjectCadGeometry.")
        if not isinstance(self.dxf, ProjectCadDxfWriteResult):
            raise TypeError("dxf must be a ProjectCadDxfWriteResult.")
        expected_path = self.workflow.result.request.destination_path.expanduser().resolve()
        if self.dxf.path != expected_path:
            raise ValueError("DXF result path does not match the export request.")


class ProjectCadExportService:
    """Stateless Python service API for the desktop application's unified export."""

    def prepare(
        self,
        request: ProjectCadExportRequest,
        *,
        project_room_service: ProjectRoomService,
        project_relationships: ProjectRelationshipRegistry,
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
        return build_project_cad_export_workflow(
            request,
            project_room_service=project_room_service,
            project_relationships=project_relationships,
            confirmed_selections=confirmed_selections,
            cart=cart,
            project_components=project_components,
            p4_state=p4_state,
            unified_dependencies=unified_dependencies,
            project_name=project_name,
            schema_version=schema_version,
            units=units,
            cad_drawings=cad_drawings,
            verified_placements=verified_placements,
            cad_layer_categories=cad_layer_categories,
            metadata=metadata,
            source_diagnostics=source_diagnostics,
        )

    def export(
        self,
        workflow: ProjectCadExportWorkflowResult,
    ) -> ProjectCadExportExecutionResult:
        if not isinstance(workflow, ProjectCadExportWorkflowResult):
            raise TypeError("workflow must be a ProjectCadExportWorkflowResult.")
        if not workflow.readiness.dxf_export_possible:
            raise ProjectCadExportBlockedError(workflow)
        geometry = generate_project_cad_geometry(workflow.snapshot)
        dxf = write_project_cad_dxf(geometry, workflow.result.request)
        return ProjectCadExportExecutionResult(workflow, geometry, dxf)


__all__ = [
    "ProjectCadExportBlockedError",
    "ProjectCadExportExecutionResult",
    "ProjectCadExportService",
]
