from dataclasses import replace

import pytest

from duct_design.cad.models import CadEntity, CadEntityKind, CadImport
from integration import (
    CadRoomMapping,
    CadRoomSynchronization,
    CadRoomSynchronizationError,
    ProjectRoomService,
    synchronize_cad_rooms,
)
from integration.cad_relationship_adapters import CadDrawingIdentity


SQUARE = ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0))


def request(*mappings):
    return CadRoomSynchronization(
        identity=CadDrawingIdentity("DRAWING-1", "SESSION-1", "REV-1", "FP-1"),
        cad_import=CadImport(
            path="plan.dxf", version="AC1027", units="m", scale_to_target=1.0,
            target_units="m", layers=("WALLS",),
            entities=(CadEntity("WALL-1", CadEntityKind.LWPOLYLINE, "WALLS", SQUARE, closed=True),),
        ),
        system_id="SYS-1", mappings=tuple(mappings), project_key="project-a",
    )


def mapping(room_id="CAD-ROOM-1", canonical="ROOM-CANONICAL-1", polygon=SQUARE):
    return CadRoomMapping(
        source_room_id=room_id, project_room_id=canonical, name="Office",
        exterior_polygon_m=polygon, source_entity_handles=("WALL-1",),
        source_layers=("WALLS",),
    )


def test_explicit_mapping_preserves_canonical_identity_and_provenance():
    service = ProjectRoomService()
    result = synchronize_cad_rooms(request(mapping()), service)

    assert result.synchronized_room_ids == ("ROOM-CANONICAL-1",)
    room = service.get("SYS-1", "ROOM-CANONICAL-1")
    assert room is not None
    assert room.project_room_id == "ROOM-CANONICAL-1"
    cad = service.relationship(room.project_room_id)["source_mappings"]["cad"]
    assert cad["source_id"] == "CAD-ROOM-1"
    assert cad["source_revision"] == "REV-1"
    assert cad["source_entity_handles"] == ["WALL-1"]


def test_missing_entity_is_rejected_without_mutating_registry():
    service = ProjectRoomService()
    bad = replace(mapping(), source_entity_handles=("MISSING",))
    with pytest.raises(CadRoomSynchronizationError, match="missing entities"):
        synchronize_cad_rooms(request(bad), service)
    assert not service.has_rooms


def test_duplicate_source_mapping_is_ambiguous():
    service = ProjectRoomService()
    with pytest.raises(CadRoomSynchronizationError, match="source room IDs must be unique"):
        synchronize_cad_rooms(request(mapping(), mapping(canonical="ROOM-2")), service)


def test_changed_geometry_increments_revision_and_stales_approval():
    service = ProjectRoomService()
    synchronize_cad_rooms(request(mapping()), service)
    changed = mapping(polygon=((0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)))
    result = synchronize_cad_rooms(request(changed), service)

    assert result.synchronized_room_ids == ("ROOM-CANONICAL-1",)
    room = service.get("SYS-1", "ROOM-CANONICAL-1")
    assert room.geometry_revision == 1
    assert service.relationship(room.project_room_id)["approval"]["state"] == "STALE"
    assert service.relationship(room.project_room_id)["stale_reasons"]
    assert service.relationship(room.project_room_id)["source_mappings"]["cad"]["status"] == "confirmed"


def test_save_and_reload_preserves_identity_and_source_revision():
    service = ProjectRoomService()
    synchronize_cad_rooms(request(mapping()), service)
    payload = service.to_dict()
    restored = ProjectRoomService()
    restored.restore_dict(payload, project_key="project-a")

    room = restored.get("SYS-1", "ROOM-CANONICAL-1")
    assert room is not None
    assert restored.relationship(room.project_room_id)["source_mappings"]["cad"]["source_revision"] == "REV-1"
