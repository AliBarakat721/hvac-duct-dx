from __future__ import annotations

from dataclasses import replace
import logging

import pytest

from integration import (
    ProjectRoomRollbackError,
    ProjectRoomService,
    ProjectRoomServiceSnapshot,
    ProjectRoomSnapshotError,
    RoomCandidate,
)

SQUARE = ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0))
SECOND_SQUARE = ((6.0, 0.0), (10.0, 0.0), (10.0, 4.0), (6.0, 4.0))


def _assert_service_state_equals(service: ProjectRoomService, expected: dict) -> None:
    """Compare full domain state directly rather than relying only on to_dict()."""
    assert service.project_key == expected["project_key"]
    assert set(service._rooms) == set(expected["rooms"])
    for system_id, expected_rooms in expected["rooms"].items():
        actual_rooms = service._rooms[system_id]
        assert set(actual_rooms) == set(expected_rooms)
        for room_id, expected_room in expected_rooms.items():
            assert actual_rooms[room_id] == expected_room
            assert dict(actual_rooms[room_id].metadata) == dict(expected_room.metadata)
            assert dict(actual_rooms[room_id].source_identifiers) == dict(
                expected_room.source_identifiers
            )
    assert service._fingerprints == expected["fingerprints"]
    assert service._relationships == expected["relationships"]


def _capture_domain_state(service: ProjectRoomService) -> dict:
    snapshot = service.create_snapshot()
    return {
        "project_key": snapshot.project_key,
        "rooms": snapshot.rooms,
        "fingerprints": snapshot.fingerprints,
        "relationships": snapshot.relationships,
    }


def _populated_service() -> ProjectRoomService:
    service = ProjectRoomService()
    service.set_project_context("project-alpha")
    service.accept(
        "SYS-1",
        [
            RoomCandidate(
                "CAD-1",
                "Office A",
                SQUARE,
                source_drawing="plan.dxf",
                source_identifiers={"handle": "H1"},
                metadata={"nested": [1, 2], "flags": {"reviewed": False}},
            ),
            RoomCandidate(
                "CAD-2",
                "Office B",
                SQUARE,
                source_drawing="plan.dxf",
                source_identifiers={"handle": "H2"},
                metadata={"nested": [3]},
            ),
        ],
    )
    service.accept(
        "SYS-2",
        [
            RoomCandidate(
                "CAD-3",
                "Lobby",
                SECOND_SQUARE,
                source_drawing="plan.dxf",
                source_identifiers={"handle": "H3"},
            )
        ],
    )
    return service


def test_f1_f4_f9_f10_f11_snapshot_captures_all_mutable_state_and_restores_exact_equality():
    service = _populated_service()
    room_a = service.list_rooms("SYS-1")[0]
    service.record_dependency(
        room_a.project_room_id,
        "equipment",
        revision=2,
        input_value={"k": "v"},
        result_value={"model": "AHU-1"},
    )
    service.update_relationship(
        room_a.project_room_id,
        stale_reasons=["Initial note"],
    )

    expected = _capture_domain_state(service)
    snapshot = service.create_snapshot()

    service.update_geometry(
        "SYS-1",
        room_a.project_room_id,
        ((0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)),
    )
    service.rebind_project_context("project-beta")
    service.remove("SYS-2", service.list_rooms("SYS-2")[0].project_room_id)

    service.restore_snapshot(snapshot)
    _assert_service_state_equals(service, expected)


def test_f2_snapshot_isolation_against_nested_mutations_before_and_after_restore():
    service = _populated_service()
    room_a = service.list_rooms("SYS-1")[0]

    snapshot = service.create_snapshot()
    expected_nested = list(room_a.metadata["nested"])
    expected_flags = dict(room_a.metadata["flags"])

    # Mutate live nested objects after snapshot creation
    room_a.metadata["nested"].append(999)
    room_a.metadata["flags"]["reviewed"] = True
    service._relationships[room_a.project_room_id]["stale_reasons"].append("mutated")
    service._fingerprints["SYS-1"]["extra"] = "corrupt"

    service.restore_snapshot(snapshot)
    restored_room = service.get("SYS-1", room_a.project_room_id)
    assert restored_room is not None
    assert restored_room.metadata["nested"] == expected_nested
    assert restored_room.metadata["flags"] == expected_flags
    assert service._relationships[room_a.project_room_id]["stale_reasons"] == []
    assert "extra" not in service._fingerprints["SYS-1"]

    # Snapshot remains reusable even after mutating restored service
    restored_room.metadata["nested"].append(777)
    service.restore_snapshot(snapshot)
    assert service.get("SYS-1", room_a.project_room_id).metadata["nested"] == expected_nested


def test_f3_direct_restoration_bypasses_serialization_validation_and_fingerprinting(monkeypatch):
    service = _populated_service()
    snapshot = service.create_snapshot()

    def forbid(*_args, **_kwargs):
        raise AssertionError("restore_snapshot must not invoke serialization or validation")

    monkeypatch.setattr(service, "to_dict", forbid)
    monkeypatch.setattr(service, "restore_dict", forbid)
    monkeypatch.setattr(ProjectRoomService, "_validate", staticmethod(forbid))
    monkeypatch.setattr(ProjectRoomService, "_fingerprint", staticmethod(forbid))
    monkeypatch.setattr(ProjectRoomService, "_candidate_fingerprint", staticmethod(forbid))
    monkeypatch.setattr(ProjectRoomService, "_geometry_fingerprint", staticmethod(forbid))

    service.rebind_project_context("changed")
    service.restore_snapshot(snapshot)
    assert service.project_key == "project-alpha"


def test_f5_identical_geometry_with_different_source_identifiers_restores_without_error():
    service = _populated_service()
    rooms = service.list_rooms("SYS-1")
    assert len(rooms) == 2
    assert rooms[0].exterior_polygon_m == rooms[1].exterior_polygon_m
    assert rooms[0].source_identifiers != rooms[1].source_identifiers

    expected = _capture_domain_state(service)
    with pytest.raises(RuntimeError, match="abort after first edit"):
        with service.transaction():
            service.update_geometry(
                "SYS-1",
                rooms[0].project_room_id,
                ((0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)),
            )
            raise RuntimeError("abort after first edit")

    _assert_service_state_equals(service, expected)


@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda: RuntimeError("runtime boom"),
        lambda: ValueError("value boom"),
        lambda: KeyError("missing key"),
        lambda: TypeError("type boom"),
    ],
)
def test_f12_f13_transaction_commit_and_exception_propagation(exc_factory):
    service = _populated_service()
    room_a = service.list_rooms("SYS-1")[0]

    with service.transaction():
        assert service.in_transaction
        updated = service.update_geometry(
            "SYS-1",
            room_a.project_room_id,
            ((0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)),
        )
    assert not service.in_transaction
    assert service.get("SYS-1", room_a.project_room_id).geometry_revision == updated.geometry_revision

    expected = _capture_domain_state(service)
    raised = exc_factory()
    with pytest.raises(type(raised)) as exc_info:
        with service.transaction():
            service.rebind_project_context("mutated")
            raise raised

    assert exc_info.value is raised
    assert not service.in_transaction
    _assert_service_state_equals(service, expected)


def test_f14_rollback_failure_is_explicitly_reported_and_preserves_original_cause(
    monkeypatch, caplog
):
    service = _populated_service()
    op_error = ValueError("operation failed")
    rb_error = RuntimeError("snapshot restore failed")

    def broken_restore(_snapshot):
        raise rb_error

    monkeypatch.setattr(service, "restore_snapshot", broken_restore)

    with caplog.at_level(logging.ERROR):
        with pytest.raises(ProjectRoomRollbackError) as exc_info:
            with service.transaction():
                service.rebind_project_context("mutated")
                raise op_error

    err = exc_info.value
    assert err.__cause__ is op_error
    assert err.original_exception is op_error
    assert err.rollback_exception is rb_error
    assert "operation failed" in str(err)
    assert "snapshot restore failed" in str(err)
    assert not service.in_transaction
    assert any("rollback failed" in record.message.lower() for record in caplog.records)


def test_f15_snapshot_validation_rejects_invalid_or_incompatible_snapshots():
    service = _populated_service()
    other_service = ProjectRoomService()
    expected = _capture_domain_state(service)
    valid = service.create_snapshot()
    other_snapshot = other_service.create_snapshot()

    with pytest.raises(ProjectRoomSnapshotError):
        service.restore_snapshot({"not": "a snapshot"})  # type: ignore[arg-type]

    with pytest.raises(ProjectRoomSnapshotError, match="contract"):
        service.restore_snapshot(replace(valid, contract="wrong/v0"))

    with pytest.raises(ProjectRoomSnapshotError, match="different ProjectRoomService"):
        service.restore_snapshot(other_snapshot)

    bad_rooms = ProjectRoomServiceSnapshot(
        contract=valid.contract,
        service_id=valid.service_id,
        rooms={"SYS-1": {"WRONG-ID": service.list_rooms("SYS-1")[0]}},
        fingerprints=valid.fingerprints,
        relationships=valid.relationships,
        project_key=valid.project_key,
    )
    with pytest.raises(ProjectRoomSnapshotError, match="identity"):
        service.restore_snapshot(bad_rooms)

    bad_fp = replace(valid, fingerprints={"SYS-1": {"k": 123}})  # type: ignore[dict-item]
    with pytest.raises(ProjectRoomSnapshotError, match="fingerprint"):
        service.restore_snapshot(bad_fp)

    _assert_service_state_equals(service, expected)


def test_f16_nested_transactions_behave_as_explicit_savepoints():
    service = _populated_service()
    room_a, room_b = service.list_rooms("SYS-1")
    initial = _capture_domain_state(service)

    # Inner failure caught by outer transaction preserves outer pre-savepoint work
    with service.transaction():
        service.update_geometry(
            "SYS-1",
            room_a.project_room_id,
            ((0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)),
        )
        after_outer_edit = _capture_domain_state(service)
        with pytest.raises(ValueError, match="inner failed"):
            with service.transaction():
                service.update_geometry(
                    "SYS-1",
                    room_b.project_room_id,
                    ((6.0, 0.0), (11.0, 0.0), (11.0, 4.0), (6.0, 4.0)),
                )
                raise ValueError("inner failed")
        _assert_service_state_equals(service, after_outer_edit)

    # Outer failure rolls back committed inner savepoint too
    before_outer_abort = _capture_domain_state(service)
    with pytest.raises(RuntimeError, match="outer failed"):
        with service.transaction():
            with service.transaction():
                service.rebind_project_context("inner-commit")
            assert service.project_key == "inner-commit"
            raise RuntimeError("outer failed")

    _assert_service_state_equals(service, before_outer_abort)
    assert service.get("SYS-1", room_a.project_room_id).geometry_revision == 1
    assert service.get("SYS-1", room_b.project_room_id).geometry_revision == 0
    assert initial["rooms"]["SYS-1"][room_a.project_room_id].geometry_revision == 0


def test_f17_f18_empty_and_large_registry_snapshot_restore():
    empty = ProjectRoomService()
    empty_state = _capture_domain_state(empty)
    empty_snap = empty.create_snapshot()
    empty.accept("SYS-1", [RoomCandidate("C1", "Temp", SQUARE)])
    empty.restore_snapshot(empty_snap)
    _assert_service_state_equals(empty, empty_state)
    assert not empty.has_rooms

    large = ProjectRoomService()
    large.set_project_context("large-project")
    for idx in range(25):
        x0 = float(idx * 10)
        poly = ((x0, 0.0), (x0 + 4.0, 0.0), (x0 + 4.0, 4.0), (x0, 4.0))
        room = large.accept(
            f"SYS-{(idx % 3) + 1}",
            [
                RoomCandidate(
                    f"CAD-{idx}",
                    f"Room {idx}",
                    poly,
                    source_drawing="large.dxf",
                    source_identifiers={"handle": f"H-{idx}"},
                    metadata={"tags": [idx, idx + 1]},
                )
            ],
        ).accepted[0]
        large.record_dependency(
            room.project_room_id,
            "equipment",
            revision=1,
            input_value={"idx": idx},
            result_value={"unit": f"U-{idx}"},
        )
    large_expected = _capture_domain_state(large)
    with pytest.raises(ValueError, match="abort large"):
        with large.transaction():
            for room in large.list_all_rooms()[:10]:
                large.invalidate_dependencies(
                    room.project_room_id,
                    source="equipment",
                    reason="bulk change",
                    source_revision=2,
                )
            raise ValueError("abort large")
    _assert_service_state_equals(large, large_expected)
