import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from integration import ProjectRoomService, RoomCandidate
from room_designer import DiffuserPlacement, ReturnPlacement, Room, Wall


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


SQUARE = ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0))


def canonical_room_dict():
    room = Room(
        name="Office", canonical_room_id="ROOM-1", geometry_revision=3,
        walls=[Wall(4, 0), Wall(4, 90), Wall(4, 180), Wall(4, 270)],
        diffusers=[DiffuserPlacement(
            "D1", 1.0, 1.0, canonical_room_id="ROOM-1", geometry_revision=3)],
        returns=[ReturnPlacement(
            "R1", 3.0, 3.0, 24, "RETURN-1", 250.0,
            "ROOM-1", 3)],
    )
    return room.to_dict()


def test_return_serialization_preserves_identity_revision_airflow_and_id():
    payload = canonical_room_dict()
    restored = Room.from_dict(payload)
    result = restored.to_dict()["returns"][0]

    assert result["id"] == "RETURN-1"
    assert result["canonical_room_id"] == "ROOM-1"
    assert result["geometry_revision"] == 3
    assert result["airflow_cfm"] == 250.0


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda item: item.pop("canonical_room_id"), "canonical_room_id"),
        (lambda item: item.update(canonical_room_id="OTHER"), "does not match"),
        (lambda item: item.update(geometry_revision=2), "geometry_revision"),
    ],
)
def test_canonical_return_restore_rejects_missing_wrong_or_stale_identity(change, message):
    payload = canonical_room_dict()
    change(payload["returns"][0])
    with pytest.raises(ValueError, match=message):
        Room.from_dict(payload)


def test_legacy_return_placement_remains_compatible_without_inventing_identity():
    payload = {
        "name": "Legacy", "height": 2.8,
        "walls": [
            {"length": 4, "angle": 0}, {"length": 4, "angle": 90},
            {"length": 4, "angle": 180}, {"length": 4, "angle": 270},
        ], "diffusers": [],
        "returns": [{"id": "LEGACY-RETURN", "tag": "R1", "x_m": 1, "y_m": 1,
                     "size_in": 24, "cfm": 200}],
    }
    restored = Room.from_dict(payload)
    assert restored.returns[0].id == "LEGACY-RETURN"
    assert restored.canonical_room_id is None
    assert restored.returns[0].canonical_room_id is None


def test_geometry_revision_marks_supply_and_return_stale_together(qapp):
    from room_designer import RoomDesignerDialog

    dlg = RoomDesignerDialog(room_data=canonical_room_dict())
    try:
        dlg.room.walls[0].length = 4.5
        dlg._invalidate_layout_if_geometry_changed()
        assert dlg.room.geometry_revision == 4
        assert dlg.room.diffusers[0].stale
        assert dlg.room.returns[0].stale
        assert dlg.room.diffusers[0].geometry_revision == 3
        assert dlg.room.returns[0].geometry_revision == 3
    finally:
        dlg.done(0)


def _service_with_two_rooms():
    service = ProjectRoomService()
    candidates = [
        RoomCandidate("CAD-1", "Office A", SQUARE, source_drawing="plan.dxf",
                      source_identifiers={"handle": "A"}),
        RoomCandidate("CAD-2", "Office B", SQUARE, source_drawing="plan.dxf",
                      source_identifiers={"handle": "B"}),
    ]
    result = service.accept("SYS-1", candidates)
    assert len(result.accepted) == 2
    return service


def test_restore_rejects_duplicate_geometry_and_keeps_previous_state():
    service = _service_with_two_rooms()
    original = service.to_dict()
    with pytest.raises(ValueError, match="duplicates canonical room"):
        service.restore_dict(original, project_key="project-a")
    assert service.to_dict() == original


def test_restore_validation_is_atomic_after_malformed_record():
    service = ProjectRoomService()
    room = service.accept("SYS-1", [RoomCandidate(
        "CAD-1", "Office", SQUARE, source_drawing="plan.dxf")]).accepted[0]
    original = service.to_dict()
    bad = service.to_dict()
    bad["rooms"][0]["area_m2"] = -1
    with pytest.raises(ValueError):
        service.restore_dict(bad, project_key="project-a")
    assert service.get("SYS-1", room.project_room_id) is not None
    assert service.to_dict() == original
