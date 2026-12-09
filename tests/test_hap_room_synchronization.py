import copy

import pytest

from integration import (
    HapRoomMapping,
    HapRoomSynchronizationError,
    HapRoomSynchronizationRequest,
    ProjectRoomService,
    RoomCandidate,
    synchronize_hap_rooms,
)
from room_engineering import EngineeringValue, RoomEngineering


SQUARE = ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0))


def make_service(project_key=None):
    service = ProjectRoomService()
    if project_key:
        service.set_project_context(project_key)
    room = service.accept(
        "SYS-1",
        [RoomCandidate(
            candidate_id="cad-1", name="Office", exterior_polygon_m=SQUARE,
            source_drawing="plan.dxf", source_identifiers={"handle": "H1"},
        )],
    ).accepted[0]
    return service, room


def make_hap(room_id="HAP-1", *, system_id="SYS-1", load=1000.0):
    room = RoomEngineering(
        room_id=room_id, room_name="Office", system_id=system_id,
        source_report="load.hap", validation_status="passed",
        extraction_metadata={"hap_source_identity": room_id},
    )
    room.loads = room.loads.__class__(
        total_cooling_w=EngineeringValue(
            value=load, unit="W", source="hap_report")
    )
    return room


def request(room, project_room_id, *, revision=1, source_identity="load.hap#abc", project_key=None):
    return HapRoomSynchronizationRequest(
        rooms=(room,),
        mappings=(HapRoomMapping(
            source_room_id=room.room_id, project_room_id=project_room_id,
            source_project_id=project_key, source_revision=revision,
        ),),
        source_identity=source_identity, source_revision=revision,
        project_key=project_key,
    )


def test_explicit_mapping_persists_canonical_identity_and_hap_provenance():
    service, canonical = make_service()
    result = synchronize_hap_rooms(service, request(make_hap(), canonical.project_room_id))
    mapping = service.relationship(canonical.project_room_id)["source_mappings"]["hap"]

    assert result.ok
    assert result.mapped_room_ids == (canonical.project_room_id,)
    assert mapping["source_id"] == "HAP-1"
    assert mapping["source_identity"] == "load.hap#abc"
    assert mapping["source_revision"] == 1
    assert service.relationship(canonical.project_room_id)["engineering"]["geometry_revision"] == 0


def test_repeated_same_revision_is_idempotent():
    service, canonical = make_service()
    hap = make_hap()
    first = synchronize_hap_rooms(service, request(hap, canonical.project_room_id))
    before = service.to_dict()
    second = synchronize_hap_rooms(service, request(hap, canonical.project_room_id))

    assert first.ok and second.ok
    assert service.to_dict() == before


def test_missing_source_id_and_missing_canonical_reference_are_rejected():
    service, canonical = make_service()
    with pytest.raises(HapRoomSynchronizationError, match="stable source"):
        synchronize_hap_rooms(service, request(RoomEngineering(room_id="", room_name="Office"), canonical.project_room_id))
    with pytest.raises(HapRoomSynchronizationError, match="Unknown canonical"):
        synchronize_hap_rooms(service, request(make_hap(), "missing-project-room"))


def test_cross_system_and_cross_project_references_are_rejected():
    service, canonical = make_service()
    with pytest.raises(HapRoomSynchronizationError, match="system"):
        synchronize_hap_rooms(service, request(make_hap(system_id="SYS-2"), canonical.project_room_id))
    with pytest.raises(HapRoomSynchronizationError, match="another project"):
        synchronize_hap_rooms(
            service, request(make_hap(), canonical.project_room_id, project_key="other-project")
        )


def test_duplicate_sources_and_multiple_hap_rooms_for_one_canonical_are_rejected():
    service, canonical = make_service()
    with pytest.raises(HapRoomSynchronizationError, match="source room IDs"):
        HapRoomSynchronizationRequest(
            rooms=(make_hap(), make_hap("HAP-2")),
            mappings=(
                HapRoomMapping("HAP-1", canonical.project_room_id),
                HapRoomMapping("HAP-1", canonical.project_room_id),
            ),
            source_identity="load.hap#abc",
        )
    with pytest.raises(HapRoomSynchronizationError, match="one canonical"):
        HapRoomSynchronizationRequest(
            rooms=(make_hap(), make_hap("HAP-2")),
            mappings=(
                HapRoomMapping("HAP-1", canonical.project_room_id),
                HapRoomMapping("HAP-2", canonical.project_room_id),
            ),
            source_identity="load.hap#abc",
        )


def test_changed_fingerprint_marks_mapping_stale_and_unmapped_rooms_are_diagnostic():
    service, canonical = make_service()
    original = make_hap()
    synchronize_hap_rooms(service, request(original, canonical.project_room_id))
    changed = make_hap(load=2000.0)
    result = synchronize_hap_rooms(
        service,
        HapRoomSynchronizationRequest(
            rooms=(changed, make_hap("HAP-UNMAPPED")),
            mappings=(HapRoomMapping("HAP-1", canonical.project_room_id),),
            source_identity="load.hap#abc", source_revision=2,
        ),
    )

    mapping = service.relationship(canonical.project_room_id)["source_mappings"]["hap"]
    assert mapping["status"] == "stale"
    assert canonical.project_room_id in result.stale_room_ids
    assert result.unresolved_source_room_ids == ("HAP-UNMAPPED",)
    assert not result.ok


def test_deleted_source_is_marked_stale():
    service, canonical = make_service()
    synchronize_hap_rooms(service, request(make_hap(), canonical.project_room_id))
    result = synchronize_hap_rooms(
        service,
        HapRoomSynchronizationRequest(rooms=(), mappings=(), source_identity="load.hap#abc", source_revision=2),
    )

    assert result.stale_room_ids == (canonical.project_room_id,)
    assert service.relationship(canonical.project_room_id)["source_mappings"]["hap"]["status"] == "stale"


def test_atomic_rollback_after_second_mapping_fails():
    service, canonical = make_service()
    second = service.accept(
        "SYS-1",
        [RoomCandidate(
            candidate_id="cad-2", name="Lab", exterior_polygon_m=((6, 0), (10, 0), (10, 4), (6, 4)),
            source_drawing="plan.dxf", source_identifiers={"handle": "H2"},
        )],
    ).accepted[0]
    before = service.to_dict()
    invalid_hap = make_hap("HAP-2")
    invalid_hap.room_name = "غرفة"
    with pytest.raises(ValueError, match="INVALID_NAME"):
        synchronize_hap_rooms(
            service,
            HapRoomSynchronizationRequest(
                rooms=(make_hap(), invalid_hap),
                mappings=(
                    HapRoomMapping("HAP-1", canonical.project_room_id),
                    HapRoomMapping("HAP-2", second.project_room_id),
                ),
                source_identity="load.hap#abc",
            ),
        )
    assert service.to_dict() == before


def test_restore_validates_hap_records_and_preserves_cad_provenance():
    service, canonical = make_service(project_key="project-a")
    service.confirm_source_mapping(
        canonical.project_room_id, "cad", "CAD-1", source_name="Office",
        actor="designer", reason="CAD review", source_system_id="SYS-1",
    )
    synchronize_hap_rooms(
        service,
        request(make_hap(), canonical.project_room_id, project_key="project-a"),
    )
    payload = service.to_dict()
    restored = ProjectRoomService()
    restored.restore_dict(payload, project_key="project-a")
    mappings = restored.relationship(canonical.project_room_id)["source_mappings"]
    assert mappings["cad"]["source_id"] == "CAD-1"
    assert mappings["hap"]["source_id"] == "HAP-1"

    invalid = copy.deepcopy(payload)
    invalid["rooms"][0]["relationship"]["source_mappings"]["hap"]["source_id"] = ""
    with pytest.raises(ValueError, match="source_id"):
        restored.restore_dict(invalid, project_key="project-a")
    assert restored.to_dict() == payload


def test_restore_rejects_cross_project_and_duplicate_confirmed_hap_mappings():
    service, canonical = make_service(project_key="project-a")
    synchronize_hap_rooms(
        service,
        request(make_hap(), canonical.project_room_id, project_key="project-a"),
    )
    payload = service.to_dict()
    payload["rooms"][0]["relationship"]["source_mappings"]["hap"]["source_project_id"] = "project-b"
    with pytest.raises(ValueError, match="another project"):
        service.restore_dict(payload, project_key="project-a")

    duplicate = copy.deepcopy(service.to_dict())
    duplicate["rooms"].append(copy.deepcopy(duplicate["rooms"][0]))
    duplicate["rooms"][1]["project_room_id"] = "second-room"
    duplicate["rooms"][1]["source_drawing"] = "second.dxf"
    with pytest.raises(ValueError):
        service.restore_dict(duplicate, project_key="project-a")


def test_legacy_hap_mapping_without_new_metadata_still_restores():
    service, canonical = make_service()
    payload = service.to_dict()
    payload["rooms"][0]["relationship"]["source_mappings"] = {
        "hap": {"source_id": "legacy-hap", "status": "confirmed"}
    }
    restored = ProjectRoomService()
    restored.restore_dict(payload)
    assert restored.relationship(canonical.project_room_id)["source_mappings"]["hap"]["source_id"] == "legacy-hap"


def _capture_domain_state(service: ProjectRoomService) -> dict:
    snap = service.create_snapshot()
    return {
        "project_key": snap.project_key,
        "rooms": snap.rooms,
        "fingerprints": snap.fingerprints,
        "relationships": snap.relationships,
    }


def _assert_domain_state(service: ProjectRoomService, expected: dict) -> None:
    assert service.project_key == expected["project_key"]
    assert service._rooms == expected["rooms"]
    assert service._fingerprints == expected["fingerprints"]
    assert service._relationships == expected["relationships"]


@pytest.mark.parametrize(
    "failure_point",
    [
        "after_first_confirm",
        "after_relationship_update",
        "during_unavailable_invalidation",
    ],
)
def test_hap_synchronization_failure_injection_preserves_cad_and_identical_geometry_rooms(
    monkeypatch, failure_point
):
    service, first = make_service(project_key="project-a")
    # Also register an identically shaped room with distinct source_identifiers
    second = service.accept(
        "SYS-1",
        [
            RoomCandidate(
                candidate_id="cad-2",
                name="Office Twin",
                exterior_polygon_m=SQUARE,
                source_drawing="plan.dxf",
                source_identifiers={"handle": "H2"},
            )
        ],
    ).accepted[0]
    service.confirm_source_mapping(
        first.project_room_id,
        "cad",
        "CAD-1",
        source_name="Office",
        actor="designer",
        reason="CAD confirmed",
        source_system_id="SYS-1",
    )
    synchronize_hap_rooms(
        service,
        HapRoomSynchronizationRequest(
            rooms=(make_hap("HAP-1"), make_hap("HAP-2")),
            mappings=(
                HapRoomMapping("HAP-1", first.project_room_id, source_project_id="project-a"),
                HapRoomMapping("HAP-2", second.project_room_id, source_project_id="project-a"),
            ),
            source_identity="load.hap#abc",
            source_revision=1,
            project_key="project-a",
        ),
    )
    expected = _capture_domain_state(service)

    orig_confirm = service.confirm_source_mapping
    orig_update_rel = service.update_relationship
    orig_invalidate_src = service.invalidate_source_dependency
    confirm_calls = 0
    rel_calls = 0

    def wrapped_confirm(*args, **kwargs):
        nonlocal confirm_calls
        confirm_calls += 1
        result = orig_confirm(*args, **kwargs)
        if failure_point == "after_first_confirm" and confirm_calls == 1:
            raise RuntimeError("injected after_first_confirm")
        return result

    def wrapped_update_rel(room_id, **updates):
        nonlocal rel_calls
        rel_calls += 1
        result = orig_update_rel(room_id, **updates)
        if failure_point == "after_relationship_update" and rel_calls == 1:
            raise RuntimeError("injected after_relationship_update")
        return result

    def wrapped_invalidate_src(*args, **kwargs):
        if failure_point == "during_unavailable_invalidation":
            raise RuntimeError("injected during_unavailable_invalidation")
        return orig_invalidate_src(*args, **kwargs)

    monkeypatch.setattr(service, "confirm_source_mapping", wrapped_confirm)
    monkeypatch.setattr(service, "update_relationship", wrapped_update_rel)
    monkeypatch.setattr(service, "invalidate_source_dependency", wrapped_invalidate_src)

    if failure_point == "during_unavailable_invalidation":
        req = HapRoomSynchronizationRequest(
            rooms=(make_hap("HAP-1", load=1500.0),),
            mappings=(
                HapRoomMapping(
                    "HAP-1",
                    first.project_room_id,
                    source_project_id="project-a",
                    source_revision=2,
                ),
            ),
            source_identity="load.hap#abc",
            source_revision=2,
            project_key="project-a",
        )
    else:
        req = HapRoomSynchronizationRequest(
            rooms=(make_hap("HAP-1", load=1500.0), make_hap("HAP-2", load=1800.0)),
            mappings=(
                HapRoomMapping(
                    "HAP-1",
                    first.project_room_id,
                    source_project_id="project-a",
                    source_revision=2,
                ),
                HapRoomMapping(
                    "HAP-2",
                    second.project_room_id,
                    source_project_id="project-a",
                    source_revision=2,
                ),
            ),
            source_identity="load.hap#abc",
            source_revision=2,
            project_key="project-a",
        )

    with pytest.raises(RuntimeError, match=f"injected {failure_point}"):
        synchronize_hap_rooms(service, req)

    _assert_domain_state(service, expected)
    cad_map = service.relationship(first.project_room_id)["source_mappings"]["cad"]
    assert cad_map["source_id"] == "CAD-1"
    assert cad_map["status"] == "confirmed"
    assert service.get("SYS-1", second.project_room_id) == second
