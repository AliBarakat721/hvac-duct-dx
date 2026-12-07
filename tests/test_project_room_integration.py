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


def test_geometry_edit_rejects_self_intersection_without_mutating_original():
    room = ProjectRoomService().accept("SYS-1", [candidate(holes=())]).accepted[0]
    bow_tie = ((0, 2), (0, 6), (4, 1), (4, 2))

    with pytest.raises(ValueError, match="geometry is invalid"):
        room.with_geometry(bow_tie)

    assert room.exterior_polygon_m == SQUARE
    assert room.geometry_revision == 0


def test_geometry_edit_recalculates_support_for_hole_add_modify_and_delete():
    room = ProjectRoomService().accept("SYS-1", [candidate(holes=())]).accepted[0]
    added = room.with_geometry(SQUARE, HOLE)
    modified_hole = (((1, 1), (3, 1), (3, 2), (1, 2)),)
    modified = added.with_geometry(SQUARE, modified_hole)
    deleted = modified.with_geometry(SQUARE)

    assert added.area_m2 == pytest.approx(15.0)
    assert added.downstream_placement_supported is False
    assert modified.interior_holes_m == modified_hole
    assert modified.area_m2 == pytest.approx(14.0)
    assert modified.downstream_placement_supported is False
    assert deleted.interior_holes_m == ()
    assert deleted.area_m2 == pytest.approx(16.0)
    assert deleted.downstream_placement_supported is True
    assert (added.geometry_revision, modified.geometry_revision,
            deleted.geometry_revision) == (1, 2, 3)


def test_geometry_validation_fails_closed_when_shapely_is_unavailable(monkeypatch):
    import builtins

    original_import = builtins.__import__

    def without_shapely(name, *args, **kwargs):
        if name == "shapely.geometry":
            raise ImportError("simulated missing Shapely")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without_shapely)
    result = ProjectRoomService().accept(
        "SYS-1", [candidate(holes=())])

    assert result.accepted == ()
    assert len(result.errors) == 1
    assert "Shapely is required" in result.errors[0].message


def test_unknown_units_are_not_defaulted_by_unit_policy():
    from integration.cadviewer_adapter import UNIT_SCALES

    assert UNIT_SCALES["mm"] == pytest.approx(0.001)
    assert UNIT_SCALES["m"] == pytest.approx(1.0)
    assert None not in UNIT_SCALES.values()
