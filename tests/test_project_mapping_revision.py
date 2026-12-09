import copy

import pytest

from integration.project_room_service import ProjectRoomService, RoomCandidate


def _service_with_room():
    service = ProjectRoomService()
    room = service.accept(
        "SYS-1",
        [
            RoomCandidate(
                "CAD-1",
                "Office",
                ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0)),
                source_drawing="plan.dxf",
                source_identifiers={"handle": "H1"},
            )
        ],
    ).accepted[0]
    return service, room.project_room_id


def _confirm_hap(service, room_id, source_id="HAP-1", *, actor="Reviewer"):
    return service.confirm_source_mapping(
        room_id,
        "hap",
        source_id,
        source_name="Office",
        source_system_id="SYS-1",
        actor=actor,
        reason="Explicit source mapping",
    )


def test_mapping_revision_changes_only_when_mapping_identity_changes():
    service, room_id = _service_with_room()
    initial = service.relationship(room_id)
    assert initial["mapping_revision"] == 0
    assert initial["source_mappings"]["cad"]["mapping_revision"] == 0

    _confirm_hap(service, room_id)
    confirmed = service.relationship(room_id)
    assert confirmed["mapping_revision"] == 1
    assert {
        mapping["mapping_revision"]
        for mapping in confirmed["source_mappings"].values()
    } == {1}

    _confirm_hap(service, room_id, actor="Second reviewer")
    assert service.relationship(room_id)["mapping_revision"] == 1

    _confirm_hap(service, room_id, "HAP-2")
    reassigned = service.relationship(room_id)
    assert reassigned["mapping_revision"] == 2
    assert {
        mapping["mapping_revision"]
        for mapping in reassigned["source_mappings"].values()
    } == {2}

    mappings = copy.deepcopy(reassigned["source_mappings"])
    mappings["hap"]["source_revision"] = 8
    service.update_relationship(room_id, source_mappings=mappings)
    service.update_relationship(room_id, stale_reasons=["Review requested"])
    assert service.relationship(room_id)["mapping_revision"] == 2


def test_mapping_removal_advances_revision_and_invalidates_hap_dependency():
    service, room_id = _service_with_room()
    _confirm_hap(service, room_id)

    removed = service.remove_source_mapping(
        room_id, "hap", actor="Reviewer", reason="Source mapping withdrawn"
    )

    assert removed["mapping_revision"] == 2
    assert "hap" not in removed["source_mappings"]
    assert removed["provenance"][-1]["event"] == "mapping_removed"
    assert service.dependency_state(room_id)["hap"]["status"] == "BLOCKED"


def test_mapping_revision_persists_and_restore_rejects_mismatched_mapping_revisions():
    service, room_id = _service_with_room()
    _confirm_hap(service, room_id)
    payload = service.to_dict()

    restored = ProjectRoomService()
    restored.restore_dict(payload)
    assert restored.to_dict() == payload

    corrupt = copy.deepcopy(payload)
    corrupt["rooms"][0]["relationship"]["mapping_revision"] += 1
    with pytest.raises(ValueError, match="mapping revision"):
        ProjectRoomService().restore_dict(corrupt)
