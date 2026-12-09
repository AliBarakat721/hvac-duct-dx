"""Deferred service integration tests for Unified Project CAD Export."""
from __future__ import annotations

import ezdxf
import pytest

from integration.project_cad_export import ProjectCadExportRequest
from integration.project_cad_export_service import (
    ProjectCadExportBlockedError,
    ProjectCadExportService,
)
from integration.project_relationships import ProjectRelationshipRegistry
from integration.project_room_service import ProjectRoomService, RoomCandidate


def _sources():
    room_service = ProjectRoomService()
    room_service.set_project_context("PROJECT-1")
    room_service.accept(
        "SYS-1",
        [RoomCandidate(
            "ROOM-CAD-1",
            "Office",
            ((0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)),
            interior_holes_m=(
                ((1.0, 1.0), (2.0, 1.0), (2.0, 2.0), (1.0, 2.0)),
            ),
        )],
    )
    relationships = ProjectRelationshipRegistry((), project_key="PROJECT-1")
    return room_service, relationships


def test_service_prepares_and_exports_without_mutating_sources(tmp_path):
    room_service, relationships = _sources()
    room_before = room_service.to_dict()
    relationships_before = relationships.to_dict()
    request = ProjectCadExportRequest(
        tmp_path / "unified.dxf",
        project_key="PROJECT-1",
    )
    service = ProjectCadExportService()

    workflow = service.prepare(
        request,
        project_room_service=room_service,
        project_relationships=relationships,
    )
    execution = service.export(workflow)
    document = ezdxf.readfile(execution.dxf.path)

    assert workflow.readiness.dxf_export_possible
    assert workflow.readiness.full_spatial_coverage
    assert execution.dxf.path == request.destination_path.resolve()
    assert len(execution.geometry.entities) == 2
    assert len(document.modelspace().query("LWPOLYLINE")) == 2
    assert room_service.to_dict() == room_before
    assert relationships.to_dict() == relationships_before


def test_service_allows_documented_partial_export_without_inventing_routes(tmp_path):
    room_service, relationships = _sources()
    request = ProjectCadExportRequest(tmp_path / "partial.dxf", project_key="PROJECT-1")
    p4_state = {
        "networks": {
            "SUP-1": {
                "system_id": "SYS-1",
                "network": {
                    "network_id": "SUP-1",
                    "network_type": "SUPPLY",
                    "source_node_id": "N0",
                    "nodes": [{"node_id": "N0", "node_type": "SOURCE"}],
                    "segments": [
                        {
                            "segment_id": "S1",
                            "start_node_id": "N0",
                            "end_node_id": "N0",
                            "length_ft": 12.0,
                        },
                    ],
                    "terminals": [],
                },
                "result_snapshot": {},
            },
        },
    }

    service = ProjectCadExportService()
    workflow = service.prepare(
        request,
        project_room_service=room_service,
        project_relationships=relationships,
        p4_state=p4_state,
    )
    execution = service.export(workflow)
    document = ezdxf.readfile(execution.dxf.path)

    assert workflow.readiness.dxf_export_possible
    assert not workflow.readiness.full_spatial_coverage
    assert any(item.entity_id == "S1" for item in execution.geometry.unavailable)
    assert not any(
        entity.dxf.layer == "P5_DUCT_ROUTE"
        for entity in document.modelspace()
    )


def test_service_blocks_when_no_verified_geometry_is_available(tmp_path):
    room_service = ProjectRoomService()
    relationships = ProjectRelationshipRegistry((), project_key=None)
    service = ProjectCadExportService()
    workflow = service.prepare(
        ProjectCadExportRequest(tmp_path / "empty.dxf"),
        project_room_service=room_service,
        project_relationships=relationships,
    )

    with pytest.raises(ProjectCadExportBlockedError):
        service.export(workflow)

    assert not (tmp_path / "empty.dxf").exists()


def test_service_surfaces_dxf_writer_failure(monkeypatch, tmp_path):
    room_service, relationships = _sources()
    service = ProjectCadExportService()
    workflow = service.prepare(
        ProjectCadExportRequest(tmp_path / "failure.dxf", project_key="PROJECT-1"),
        project_room_service=room_service,
        project_relationships=relationships,
    )

    def fail_write(*_args, **_kwargs):
        raise OSError("disk unavailable")

    monkeypatch.setattr(
        "integration.project_cad_export_service.write_project_cad_dxf",
        fail_write,
    )
    with pytest.raises(OSError, match="disk unavailable"):
        service.export(workflow)
