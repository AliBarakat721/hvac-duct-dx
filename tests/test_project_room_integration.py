import pytest

from integration import ProjectRoomService, RoomCandidate


SQUARE = ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0))
HOLE = (((1.0, 1.0), (2.0, 1.0), (2.0, 2.0), (1.0, 2.0)),)


def candidate(name="Office", exterior=SQUARE, holes=HOLE):
    return RoomCandidate(
        candidate_id="cad-handle-1", name=name, exterior_polygon_m=exterior,
        interior_holes_m=holes, source_drawing="plan.dxf",
        source_identifiers={"handle": "AB12"}, source_layers=("A-ROOM",),
    )


def test_acceptance_is_metric_preserves_holes_and_assigns_independent_id():
    service = ProjectRoomService()
    result = service.accept("SYS-1", [candidate()])

    assert result.ok
    room = result.accepted[0]
    assert room.project_room_id != "AB12"
    assert room.area_m2 == pytest.approx(15.0)
    assert room.perimeter_m == pytest.approx(16.0)
    assert room.interior_holes_m == HOLE
    assert room.ceiling_height_m is None
    assert room.downstream_placement_supported is False
    assert room.source_layers == ("A-ROOM",)


def test_acceptance_is_atomic_and_duplicate_acceptance_is_idempotent():
    service = ProjectRoomService()
    valid = candidate()
    invalid = candidate("bad", exterior=((0, 0), (1, 1)))

    rejected = service.accept("SYS-1", [valid, invalid])
    assert rejected.errors
    assert service.list_rooms("SYS-1") == ()

    accepted = service.accept("SYS-1", [valid])
    repeated = service.accept("SYS-1", [valid])
    assert len(accepted.accepted) == 1
    assert repeated.accepted == ()
    assert repeated.duplicate_ids == (accepted.accepted[0].project_room_id,)


def test_rename_preserves_identity_and_geometry_revision_increments():
    room = ProjectRoomService().accept("SYS-1", [candidate()]).accepted[0]
    renamed = room.renamed("Conference")
    edited = room.with_geometry(((0, 0), (5, 0), (5, 4), (0, 4)), HOLE)

    assert renamed.project_room_id == room.project_room_id
    assert renamed.name == "Conference"
    assert edited.project_room_id == room.project_room_id
    assert edited.geometry_revision == 1
    assert edited.area_m2 == pytest.approx(19.0)


def test_unknown_units_are_not_defaulted_by_unit_policy():
    from integration.cadviewer_adapter import UNIT_SCALES

    assert UNIT_SCALES["mm"] == pytest.approx(0.001)
    assert UNIT_SCALES["m"] == pytest.approx(1.0)
    assert None not in UNIT_SCALES.values()
