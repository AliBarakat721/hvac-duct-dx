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
from integration.cad_room_synchronization import ceiling_height_from_cad_row


SQUARE = ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0))


def request(*mappings, system_id="SYS-1", project_key="project-a", revision="REV-1"):
    return CadRoomSynchronization(
        identity=CadDrawingIdentity("DRAWING-1", "SESSION-1", revision, "FP-1"),
        cad_import=CadImport(
            path="plan.dxf", version="AC1027", units="m", scale_to_target=1.0,
            target_units="m", layers=("WALLS",),
            entities=(
                CadEntity("WALL-1", CadEntityKind.LWPOLYLINE, "WALLS", SQUARE, closed=True),
                CadEntity(
                    "WALL-2",
                    CadEntityKind.LWPOLYLINE,
                    "WALLS",
                    ((6.0, 0.0), (10.0, 0.0), (10.0, 4.0), (6.0, 4.0)),
                    closed=True,
                ),
            ),
        ),
        system_id=system_id, mappings=tuple(mappings), project_key=project_key,
    )


def mapping(
    room_id="CAD-ROOM-1",
    canonical="ROOM-CANONICAL-1",
    polygon=SQUARE,
    *,
    name="Office",
    handles=("WALL-1",),
):
    return CadRoomMapping(
        source_room_id=room_id, project_room_id=canonical, name=name,
        exterior_polygon_m=polygon, source_entity_handles=handles,
        source_layers=("WALLS",),
    )


def test_missing_cad_ceiling_height_remains_missing_and_invalid_values_reject():
    assert ceiling_height_from_cad_row({}) is None
    assert ceiling_height_from_cad_row({"height_m": None}) is None
    assert ceiling_height_from_cad_row({"height_m": 3.2}) == pytest.approx(3.2)
    for value in (0, -1, float("nan"), float("inf"), True, "not-a-height"):
        with pytest.raises(ValueError):
            ceiling_height_from_cad_row({"height_m": value})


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


def test_cad_room_sync_preserves_missing_ceiling_height():
    service = ProjectRoomService()
    no_height = replace(mapping(), metadata={"ceiling_height_status": "missing"})
    synchronize_cad_rooms(request(no_height), service)
    room = service.get("SYS-1", "ROOM-CANONICAL-1")
    assert room is not None
    assert room.ceiling_height_m is None
    assert room.metadata["ceiling_height_status"] == "missing"


def test_cad_resynchronization_updates_existing_room_height_and_invalidates_revision():
    service = ProjectRoomService()
    synchronize_cad_rooms(
        request(replace(mapping(), metadata={
            "ceiling_height_status": "missing",
            "missing_engineering_fields": ["ceiling_height_m"],
        })),
        service,
    )
    initial = service.get("SYS-1", "ROOM-CANONICAL-1")
    assert initial is not None
    assert initial.ceiling_height_m is None
    assert initial.geometry_revision == 0

    synchronize_cad_rooms(
        request(replace(
            mapping(), ceiling_height_m=3.2,
            metadata={
                "ceiling_height_status": "source_provided",
                "missing_engineering_fields": [],
            },
        )),
        service,
    )
    updated = service.get("SYS-1", "ROOM-CANONICAL-1")
    assert updated is not None
    assert updated.ceiling_height_m == pytest.approx(3.2)
    assert updated.geometry_revision == 1
    assert updated.metadata["ceiling_height_status"] == "source_provided"
    assert service.relationship(updated.room_id)["approval"]["state"] == "STALE"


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


def test_cross_system_canonical_id_reuse_is_rejected_without_mutation():
    service = ProjectRoomService()
    synchronize_cad_rooms(request(mapping(), system_id="SYS-1"), service)
    before = service.to_dict()

    with pytest.raises(CadRoomSynchronizationError, match="belongs to another system"):
        synchronize_cad_rooms(
            request(
                mapping(room_id="CAD-ROOM-2", canonical="ROOM-CANONICAL-1"),
                system_id="SYS-2",
            ),
            service,
        )

    assert service.to_dict() == before
    assert service.get("SYS-2", "ROOM-CANONICAL-1") is None


def test_project_mismatch_is_rejected_without_mutation():
    service = ProjectRoomService()
    service.set_project_context("project-a")
    synchronize_cad_rooms(request(mapping(), project_key="project-a"), service)
    before = service.to_dict()

    with pytest.raises(CadRoomSynchronizationError, match="belongs to another project"):
        synchronize_cad_rooms(
            request(
                mapping(room_id="CAD-ROOM-2", canonical="ROOM-CANONICAL-2"),
                project_key="project-b",
            ),
            service,
        )

    assert service.to_dict() == before


def test_valid_same_system_multi_room_sync_and_missing_room_stale_behavior():
    service = ProjectRoomService()
    second_polygon = ((6.0, 0.0), (10.0, 0.0), (10.0, 4.0), (6.0, 4.0))
    first = synchronize_cad_rooms(
        request(
            mapping("CAD-ROOM-1", "ROOM-CANONICAL-1", SQUARE, name="Office A"),
            mapping(
                "CAD-ROOM-2",
                "ROOM-CANONICAL-2",
                second_polygon,
                name="Office B",
                handles=("WALL-2",),
            ),
            revision="REV-1",
        ),
        service,
    )
    assert first.synchronized_room_ids == ("ROOM-CANONICAL-1", "ROOM-CANONICAL-2")
    assert first.stale_room_ids == ()

    service.record_dependency(
        "ROOM-CANONICAL-2",
        "equipment",
        revision=1,
        input_value={"room": "ROOM-CANONICAL-2"},
        result_value={"model": "AHU-1"},
    )

    second = synchronize_cad_rooms(
        request(
            mapping("CAD-ROOM-1", "ROOM-CANONICAL-1", SQUARE, name="Office A"),
            revision="REV-2",
        ),
        service,
    )

    assert second.synchronized_room_ids == ("ROOM-CANONICAL-1",)
    assert second.stale_room_ids == ("ROOM-CANONICAL-2",)
    retained = service.get("SYS-1", "ROOM-CANONICAL-2")
    assert retained is not None
    rel = service.relationship("ROOM-CANONICAL-2")
    assert rel["source_mappings"]["cad"]["status"] == "stale"
    assert rel["source_mappings"]["cad"]["stale_reason"] == "source_room_missing_from_revision"
    assert rel["stale_reasons"]
    assert service.dependency_state("ROOM-CANONICAL-2")["equipment"]["status"] == "STALE"


def test_atomic_rollback_when_later_mapping_in_batch_fails():
    service = ProjectRoomService()
    synchronize_cad_rooms(request(mapping()), service)
    before = service.to_dict()

    with pytest.raises(ValueError, match="INVALID_NAME"):
        synchronize_cad_rooms(
            request(
                mapping(
                    "CAD-ROOM-1",
                    "ROOM-CANONICAL-1",
                    ((0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)),
                ),
                mapping(
                    "CAD-ROOM-2",
                    "ROOM-CANONICAL-2",
                    ((6.0, 0.0), (10.0, 0.0), (10.0, 4.0), (6.0, 4.0)),
                    name="???",
                    handles=("WALL-2",),
                ),
                revision="REV-2",
            ),
            service,
        )

    assert service.to_dict() == before


def _capture_service_domain_state(service: ProjectRoomService) -> dict:
    snap = service.create_snapshot()
    return {
        "project_key": snap.project_key,
        "rooms": snap.rooms,
        "fingerprints": snap.fingerprints,
        "relationships": snap.relationships,
    }


def _assert_service_domain_state(service: ProjectRoomService, expected: dict) -> None:
    assert service.project_key == expected["project_key"]
    assert service._rooms == expected["rooms"]
    assert service._fingerprints == expected["fingerprints"]
    assert service._relationships == expected["relationships"]


def test_identical_geometry_different_source_ids_rollback_on_second_room_failure():
    """Mandatory P3.0 CAD test: two identical-geometry rooms with distinct source IDs."""
    from integration import RoomCandidate

    service = ProjectRoomService()
    service.set_project_context("project-a")
    accepted = service.accept(
        "SYS-1",
        [
            RoomCandidate(
                "CAD-DUP-A",
                "Room Alpha",
                SQUARE,
                source_drawing="plan.dxf",
                source_identifiers={"handle": "H-DUP-A"},
            ),
            RoomCandidate(
                "CAD-DUP-B",
                "Room Beta",
                SQUARE,
                source_drawing="plan.dxf",
                source_identifiers={"handle": "H-DUP-B"},
            ),
        ],
    ).accepted
    assert len(accepted) == 2
    assert accepted[0].project_room_id != accepted[1].project_room_id
    assert accepted[0].exterior_polygon_m == accepted[1].exterior_polygon_m
    assert accepted[0].source_identifiers != accepted[1].source_identifiers

    synchronize_cad_rooms(
        request(
            mapping("CAD-ROOM-1", "ROOM-CANONICAL-1", SQUARE, name="Office A"),
            project_key="project-a",
            revision="REV-1",
        ),
        service,
    )
    expected = _capture_service_domain_state(service)

    with pytest.raises(ValueError, match="INVALID_NAME"):
        synchronize_cad_rooms(
            request(
                mapping(
                    "CAD-ROOM-1",
                    "ROOM-CANONICAL-1",
                    ((0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)),
                    name="Office A",
                ),
                mapping(
                    "CAD-ROOM-2",
                    "ROOM-CANONICAL-2",
                    ((6.0, 0.0), (10.0, 0.0), (10.0, 4.0), (6.0, 4.0)),
                    name="???",
                    handles=("WALL-2",),
                ),
                project_key="project-a",
                revision="REV-2",
            ),
            service,
        )

    _assert_service_domain_state(service, expected)
    for room in accepted:
        restored = service.get("SYS-1", room.project_room_id)
        assert restored == room
        assert restored.source_identifiers == room.source_identifiers


@pytest.mark.parametrize(
    "failure_point",
    [
        "before_first_room",
        "during_second_room",
        "after_fingerprint_update",
        "after_relationship_update",
        "during_stale_invalidation",
    ],
)
def test_cad_synchronization_failure_injection_across_mutation_points(
    monkeypatch, failure_point
):
    service = ProjectRoomService()
    service.set_project_context("project-a")
    second_poly = ((6.0, 0.0), (10.0, 0.0), (10.0, 4.0), (6.0, 4.0))
    synchronize_cad_rooms(
        request(
            mapping("CAD-ROOM-1", "ROOM-CANONICAL-1", SQUARE, name="Office A"),
            mapping(
                "CAD-ROOM-2",
                "ROOM-CANONICAL-2",
                second_poly,
                name="Office B",
                handles=("WALL-2",),
            ),
            project_key="project-a",
            revision="REV-1",
        ),
        service,
    )
    expected = _capture_service_domain_state(service)

    orig_update_geometry = service.update_geometry
    orig_update_relationship = service.update_relationship
    orig_invalidate = service.invalidate_dependencies
    geom_calls = 0
    rel_calls = 0

    def wrapped_update_geometry(system_id, room_id, exterior, holes=(), **kwargs):
        nonlocal geom_calls
        geom_calls += 1
        if failure_point == "before_first_room" and geom_calls == 1:
            raise RuntimeError("injected before_first_room")
        if failure_point == "during_second_room" and geom_calls == 2:
            raise RuntimeError("injected during_second_room")
        result = orig_update_geometry(system_id, room_id, exterior, holes, **kwargs)
        if failure_point == "after_fingerprint_update" and geom_calls == 1:
            raise RuntimeError("injected after_fingerprint_update")
        return result

    def wrapped_update_relationship(room_id, **updates):
        nonlocal rel_calls
        rel_calls += 1
        result = orig_update_relationship(room_id, **updates)
        if failure_point == "after_relationship_update" and rel_calls == 1:
            raise RuntimeError("injected after_relationship_update")
        return result

    def wrapped_invalidate(room_id, **kwargs):
        if failure_point == "during_stale_invalidation":
            raise RuntimeError("injected during_stale_invalidation")
        return orig_invalidate(room_id, **kwargs)

    monkeypatch.setattr(service, "update_geometry", wrapped_update_geometry)
    monkeypatch.setattr(service, "update_relationship", wrapped_update_relationship)
    monkeypatch.setattr(service, "invalidate_dependencies", wrapped_invalidate)

    new_poly_1 = ((0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0))
    new_poly_2 = ((6.0, 0.0), (11.0, 0.0), (11.0, 4.0), (6.0, 4.0))
    mappings_to_send = (
        (mapping("CAD-ROOM-1", "ROOM-CANONICAL-1", new_poly_1, name="Office A"),)
        if failure_point == "during_stale_invalidation"
        else (
            mapping("CAD-ROOM-1", "ROOM-CANONICAL-1", new_poly_1, name="Office A"),
            mapping(
                "CAD-ROOM-2",
                "ROOM-CANONICAL-2",
                new_poly_2,
                name="Office B",
                handles=("WALL-2",),
            ),
        )
    )

    with pytest.raises(RuntimeError, match=f"injected {failure_point}"):
        synchronize_cad_rooms(
            request(*mappings_to_send, project_key="project-a", revision="REV-2"),
            service,
        )

    _assert_service_domain_state(service, expected)
