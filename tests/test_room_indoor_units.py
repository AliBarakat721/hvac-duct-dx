import pytest

from indoor_unit_placement import UnitFootprint, UnitPlacementStatus
from project_persistence import ProjectFileError, _validate_room
from room_designer import DiffuserPlacement, Opening, ReturnPlacement, Room, Wall

UNIT = UnitFootprint(0.9, 0.7)


def _room() -> Room:
    room = Room(name="R", height=2.8, walls=[
        Wall(6.0, 0.0), Wall(4.0, 90.0), Wall(6.0, 180.0), Wall(4.0, 270.0)])
    room.diffusers = [DiffuserPlacement("D1", 1.5, 1.0), DiffuserPlacement("D2", 4.5, 1.0),
                      DiffuserPlacement("D3", 1.5, 3.0), DiffuserPlacement("D4", 4.5, 3.0)]
    return room


def test_room_geometry_is_a_closed_rectangle():
    assert _room().validate() == []


def test_manual_placement_adds_unit_with_tag():
    room = _room()
    assert room.place_indoor_unit_manual(3.0, 2.0, UNIT, 0, model="FXSQ") == ()
    assert [u.tag for u in room.indoor_units] == ["IU-1"]
    assert room.indoor_units[0].mode == "manual"


def test_manual_placement_rejects_invalid_and_leaves_room_unchanged():
    room = _room()
    assert room.place_indoor_unit_manual(9.0, 2.0, UNIT, 0)
    assert room.indoor_units == []


def test_manual_move_replaces_existing_unit():
    room = _room()
    room.place_indoor_unit_manual(3.0, 2.0, UNIT, 0)
    assert room.place_indoor_unit_manual(3.0, 3.4, UNIT, 90, replace_index=0) == ()
    assert len(room.indoor_units) == 1
    assert (room.indoor_units[0].y_m, room.indoor_units[0].rotation_deg) == (3.4, 90)


def test_auto_placement_succeeds_and_marks_mode():
    room = _room()
    result = room.place_indoor_unit_auto(UNIT, model="FXSQ")
    assert result.status is UnitPlacementStatus.SUCCESS
    unit = room.indoor_units[0]
    assert unit.mode == "auto"
    assert room.validate_indoor_units() == []


def test_auto_placement_failure_does_not_modify_room():
    room = _room()
    room.diffusers = []
    result = room.place_indoor_unit_auto(UNIT)
    assert result.status is UnitPlacementStatus.INVALID_INPUT
    assert room.indoor_units == []


def test_serialization_round_trip_preserves_units():
    room = _room()
    room.place_indoor_unit_auto(UNIT, model="FXSQ")
    clone = Room.from_dict(room.to_dict())
    assert [(u.id, u.tag, u.x_m, u.y_m, u.width_m, u.depth_m, u.rotation_deg, u.mode)
            for u in clone.indoor_units] == [
        (u.id, u.tag, u.x_m, u.y_m, u.width_m, u.depth_m, u.rotation_deg, u.mode)
        for u in room.indoor_units]


def test_legacy_room_without_units_loads_empty():
    data = _room().to_dict()
    data.pop("indoor_units")
    assert Room.from_dict(data).indoor_units == []


def test_legacy_diffuser_without_cfm_defaults_to_zero_and_new_cfm_round_trips():
    room = _room()
    assert room.diffusers[0].airflow_cfm == 0.0
    room.diffusers[0].airflow_cfm = 275.0
    clone = Room.from_dict(room.to_dict())
    assert clone.diffusers[0].airflow_cfm == pytest.approx(275.0)


def test_room_manual_placement_rejects_door_service_zone():
    room = _room()
    room.openings = [Opening("DOOR", 0, 1.0, 0.9)]
    assert room.place_indoor_unit_manual(1.45, 0.80, UNIT, 0)
    assert room.indoor_units == []


def test_room_manual_placement_rejects_return_clearance():
    room = _room()
    room.returns = [ReturnPlacement("R1", 3.0, 2.0)]
    assert room.place_indoor_unit_manual(3.0, 2.0, UNIT, 0)
    assert room.indoor_units == []


def test_room_rejects_overlapping_second_indoor_unit():
    room = _room()
    assert room.place_indoor_unit_manual(3.0, 2.0, UNIT, 0) == ()
    assert room.place_indoor_unit_manual(3.0, 2.0, UNIT, 0)
    assert len(room.indoor_units) == 1


def test_unit_becomes_invalid_when_room_shrinks():
    room = _room()
    room.place_indoor_unit_manual(5.0, 2.0, UNIT, 0)
    room.walls[0].length = 4.0
    room.walls[2].length = 4.0
    assert room.validate_indoor_units()


def test_persistence_accepts_valid_and_rejects_bad_units():
    data = _room().to_dict()
    data["indoor_units"] = [{"id": "a", "x_m": 3, "y_m": 2, "width_m": 0.9, "depth_m": 0.7}]
    _validate_room(data, "room")
    data["indoor_units"][0]["width_m"] = 0
    with pytest.raises(ProjectFileError):
        _validate_room(data, "room")
    data["indoor_units"] = [{"x_m": float("nan"), "y_m": 0, "width_m": 1, "depth_m": 1}]
    with pytest.raises(ProjectFileError):
        _validate_room(data, "room")
