from __future__ import annotations

from hashlib import sha256

import ezdxf

from integration.project_cad_export import VerifiedCadDrawingContext
from integration.project_cad_export_sources import build_project_cad_export_sources
from integration.project_relationships import (
    AirTerminalKind,
    ProjectRelationship,
    ProjectRelationshipRegistry,
    RelationshipSource,
    RelationshipStatus,
    RelationshipType,
)
from integration.project_room_service import ProjectRoomService, RoomCandidate
from room_engineering import RoomEngineering


def _room_service():
    service = ProjectRoomService()
    service.set_project_context("PROJECT-1")
    service.accept(
        "SYS-1",
        [RoomCandidate(
            "ROOM-CAD-1",
            "Office",
            ((0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)),
        )],
    )
    room = service.list_all_rooms()[0]
    engineering = RoomEngineering(
        room_id="HAP-1",
        room_name="Office",
        system_id="SYS-1",
        validation_status="passed",
    )
    service.confirm_source_mapping(
        room.project_room_id,
        "hap",
        engineering.room_id,
        source_name=engineering.room_name,
        source_system_id="SYS-1",
        actor="Reviewer",
        reason="Mapped test engineering source",
        engineering=engineering.to_dict(),
    )
    service.approve(room.project_room_id, actor="Reviewer", reason="Approved test room")
    return service, room


def _registry(room, *, fingerprint, revision):
    relationship = ProjectRelationship.create(
        RelationshipType.ROOM_TERMINAL,
        status=RelationshipStatus.RESOLVED,
        source=RelationshipSource.IMPORTED,
        room_id=room.project_room_id,
        system_id=room.system_id,
        terminal_id="TERM-1",
        air_terminal_id="AT-1",
        air_terminal_kind=AirTerminalKind.DIFFUSER,
        cad_handle="A1",
        import_fingerprint=fingerprint,
        metadata={
            "cad_drawing_id": "DRAWING-1",
            "cad_session_id": "SESSION-1",
            "cad_revision": revision,
            "cad_import_fingerprint": fingerprint,
        },
    )
    return ProjectRelationshipRegistry.empty(
        project_key="PROJECT-1",
    ).with_relationship(relationship)


def test_source_adapter_requires_matching_persisted_drawing_fingerprint(tmp_path):
    source = tmp_path / "source.dxf"
    document = ezdxf.new("R2013")
    document.header["$INSUNITS"] = 6
    document.modelspace().add_point((1.0, 2.0))
    document.saveas(source)
    digest = sha256(source.read_bytes()).hexdigest()
    room_service, room = _room_service()
    registry = _registry(
        room,
        fingerprint=digest,
        revision=f"sha256:{digest}",
    )
    cart = {
        "SYS-1": {
            "system_id": "SYS-1",
            "canonical_room_id": room.project_room_id,
            "cad_room_data": {
                "canonical_room_id": room.project_room_id,
                "geometry_revision": room.geometry_revision,
                "layout_stale": False,
                "layout_validation_errors": [],
                "diffusers": [{
                    "id": "AT-1",
                    "x_m": 1.0,
                    "y_m": 2.0,
                    "canonical_room_id": room.project_room_id,
                    "geometry_revision": room.geometry_revision,
                    "placement_verified": True,
                    "rotation_deg": 90.0,
                    "rotation_verified": False,
                }],
            },
        },
    }

    sources = build_project_cad_export_sources(
        cad_source_path=source,
        cad_target_units="meters",
        project_room_service=room_service,
        project_relationships=registry,
        cart=cart,
    )

    assert len(sources.cad_drawings) == 1
    context = sources.cad_drawings[0]
    assert isinstance(context, VerifiedCadDrawingContext)
    assert context.drawing_id == "DRAWING-1"
    assert context.session_id == "SESSION-1"
    assert context.drawing_revision == f"sha256:{digest}"
    assert context.import_fingerprint == digest
    assert context.cad_import.path == str(source)
    assert len(sources.verified_placements) == 1
    placement = sources.verified_placements[0]
    assert placement.entity_id == "AT-1"
    assert (placement.x_m, placement.y_m) == (1.0, 2.0)
    assert placement.rotation_deg is None

    cart["SYS-1"]["cad_room_data"]["diffusers"][0]["rotation_verified"] = True
    rotated_sources = build_project_cad_export_sources(
        cad_source_path=source,
        cad_target_units="meters",
        project_room_service=room_service,
        project_relationships=registry,
        cart=cart,
    )
    assert rotated_sources.verified_placements[0].rotation_deg == 90.0


def test_source_adapter_withholds_stale_layout_and_changed_drawing(tmp_path):
    source = tmp_path / "source.dxf"
    document = ezdxf.new("R2013")
    document.header["$INSUNITS"] = 6
    document.modelspace().add_point((1.0, 2.0))
    document.saveas(source)
    room_service, room = _room_service()
    registry = _registry(room, fingerprint="OLD-FINGERPRINT", revision="OLD-REV")
    cart = {
        "SYS-1": {
            "canonical_room_id": room.project_room_id,
            "cad_room_data": {
                "canonical_room_id": room.project_room_id,
                "geometry_revision": room.geometry_revision,
                "layout_stale": True,
                "layout_validation_errors": ["Needs review"],
                "diffusers": [{
                    "id": "AT-1",
                    "x_m": 1.0,
                    "y_m": 2.0,
                    "canonical_room_id": room.project_room_id,
                    "geometry_revision": room.geometry_revision,
                    "placement_verified": True,
                }],
            },
        },
    }

    sources = build_project_cad_export_sources(
        cad_source_path=source,
        cad_target_units="meters",
        project_room_service=room_service,
        project_relationships=registry,
        cart=cart,
    )

    assert sources.cad_drawings == ()
    assert sources.verified_placements == ()
    assert any("fingerprint" in item.lower() for item in sources.unavailable)
    assert any("stale" in item.lower() for item in sources.unavailable)
