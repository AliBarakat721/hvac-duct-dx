from __future__ import annotations

import copy

import pytest

from integration import ProjectRoomService, RoomCandidate
from integration.dependency_invalidation import (
    default_dependency_graph,
    effective_dependency_graph,
    invalidate_downstream,
    mark_current,
)
from project_persistence import (
    ProjectFileError,
    create_project_document,
    load_project,
    restore_dependency_state,
    save_project,
    validate_project_document,
)
from project_reporting import report_dependency_status


SQUARE = ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0))


def _settings():
    return {
        "diffuser_application": "office_priv",
        "diffuser_type": "Circular (CCD)",
        "diffuser_max_nc": 35.0,
        "diffuser_max_dp_inwg": 0.20,
        "energy_hours_per_year": 2000,
        "energy_tariff": "0.20",
        "energy_currency": "USD",
        "diffuser_room_width_ft": 20.0,
        "diffuser_room_length_ft": 20.0,
        "diffuser_ceiling_height_ft": 10.0,
    }


def _document(*, graph=None, registry=None):
    engineering = {}
    if graph is not None:
        engineering["unified_dependencies"] = graph
    if registry is not None:
        engineering["unified_room_registry"] = registry
    return create_project_document(
        {}, _settings(), systems=[{"system_id": "SYS-1"}],
        engineering_data=engineering,
    )


def _service_with_rooms():
    service = ProjectRoomService()
    rooms = service.accept("SYS-1", [
        RoomCandidate("CAD-A", "Office A", SQUARE,
                      source_drawing="plan.dxf", source_identifiers={"handle": "A"}),
        RoomCandidate("CAD-B", "Office B",
                      ((6.0, 0.0), (10.0, 0.0), (10.0, 4.0), (6.0, 4.0)),
                      source_drawing="plan.dxf", source_identifiers={"handle": "B"}),
    ]).accepted
    return service, rooms


def test_project_dependency_graph_survives_canonical_save_load(tmp_path):
    graph = invalidate_downstream(
        default_dependency_graph(), "geometry", source_revision=4,
        reason="CAD geometry changed",
    )
    document = _document(graph=graph)
    path = tmp_path / "dependencies.ductdx"

    loaded = document
    for _ in range(3):
        save_project(path, loaded)
        loaded = load_project(path)
        assert restore_dependency_state(loaded) == graph
        assert loaded["engineering_data"]["unified_dependencies"] == graph


def test_legacy_project_without_unified_dependencies_restores_empty_graph():
    document = _document()

    assert "unified_dependencies" not in document["engineering_data"]
    graph = restore_dependency_state(document)
    assert set(graph) == set(default_dependency_graph())
    assert all(record["status"] == "NOT_CHECKED" for record in graph.values())


def test_room_geometry_invalidation_round_trips_and_does_not_touch_other_rooms(tmp_path):
    service, (first, second) = _service_with_rooms()
    for room in (first, second):
        service.record_dependency(
            room.room_id, "equipment", revision=2,
            input_value={"room": room.room_id}, result_value={"selected": True},
        )
    service.update_geometry(
        "SYS-1", first.room_id,
        ((0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)),
    )
    first_graph = service.dependency_state(first.room_id)
    second_graph = service.dependency_state(second.room_id)
    assert first_graph["geometry"]["revision"] == 1
    assert first_graph["equipment"]["status"] == "STALE"
    assert second_graph["equipment"]["status"] == "CURRENT"

    document = _document(registry=service.to_dict())
    path = tmp_path / "room-dependencies.ductdx"
    save_project(path, document)
    loaded = load_project(path)
    restored = ProjectRoomService()
    restored.restore_dict(
        loaded["engineering_data"]["unified_room_registry"], project_key="saved")

    assert restored.dependency_state(first.room_id) == first_graph
    assert restored.dependency_state(second.room_id) == second_graph


def test_equipment_and_placement_invalidation_are_scoped_to_explicit_room():
    service, (first, second) = _service_with_rooms()
    for room in (first, second):
        service.record_dependency(
            room.room_id, "equipment", revision=1,
            input_value={"selection": room.room_id}, result_value={"selected": True},
        )
        service.record_dependency(
            room.room_id, "diffuser", revision=1,
            input_value={"placement": room.room_id}, result_value={"valid": True},
            upstream={"geometry": room.geometry_revision, "equipment": 1},
        )
        service.record_dependency(
            room.room_id, "duct", revision=1,
            input_value={"duct": room.room_id}, result_value={"pressure": 0.2},
            upstream={"diffuser": 1},
        )

    service.invalidate_dependencies(
        first.room_id, source="equipment", source_revision=2,
        reason="Equipment changed.",
    )
    first_graph = service.dependency_state(first.room_id)
    second_graph = service.dependency_state(second.room_id)
    assert first_graph["equipment"]["status"] == "CURRENT"
    assert first_graph["diffuser"]["status"] == "STALE"
    assert first_graph["duct"]["status"] == "STALE"
    assert second_graph["equipment"]["status"] == "CURRENT"
    assert second_graph["diffuser"]["status"] == "CURRENT"
    assert second_graph["duct"]["status"] == "CURRENT"

    service.invalidate_dependencies(
        second.room_id, source="diffuser", source_revision=2,
        reason="Placement changed.",
    )
    second_graph = service.dependency_state(second.room_id)
    assert second_graph["diffuser"]["status"] == "CURRENT"
    assert second_graph["duct"]["status"] == "STALE"


def test_hap_source_revision_and_fingerprint_survive_save_load(tmp_path):
    service, (room, _other) = _service_with_rooms()
    service.invalidate_source_dependency(
        room.room_id, reason="HAP report changed", source_identity="load.hap#digest",
        import_revision=7,
    )
    before = service.dependency_state(room.room_id)
    assert before["hap"]["revision"] == 7
    assert before["hap"]["input_fingerprint"]
    assert before["equipment"]["status"] == "STALE"

    document = _document(registry=service.to_dict())
    path = tmp_path / "hap-source.ductdx"
    save_project(path, document)
    loaded = load_project(path)
    restored = ProjectRoomService()
    restored.restore_dict(loaded["engineering_data"]["unified_room_registry"])

    assert restored.dependency_state(room.room_id) == before
    assert restored.relationship(room.room_id)["source_revision"]["import_revision"] == 7


def test_dependency_restore_rejects_missing_nodes_and_is_atomic():
    service, (room, _other) = _service_with_rooms()
    before = service.to_dict()
    broken = copy.deepcopy(before)
    graph = broken["rooms"][0]["relationship"]["unified_dependencies"]
    graph.pop("report")

    with pytest.raises(ValueError, match="missing dependency nodes"):
        service.restore_dict(broken)

    assert service.to_dict() == before
    assert service.get("SYS-1", room.room_id) is not None


def test_restore_rejects_geometry_fingerprint_that_does_not_match_room():
    service, (room, _other) = _service_with_rooms()
    before = service.to_dict()
    broken = copy.deepcopy(before)
    broken["rooms"][0]["relationship"]["unified_dependencies"][
        "geometry"]["input_fingerprint"] = "wrong-fingerprint"

    with pytest.raises(ValueError, match="fingerprint.*canonical geometry"):
        service.restore_dict(broken)

    assert service.to_dict() == before
    assert service.get("SYS-1", room.room_id) is not None


def test_project_document_rejects_duplicate_or_inconsistent_dependency_records():
    graph = default_dependency_graph()
    graph["duct"]["kind"] = "diffuser"
    with pytest.raises(ProjectFileError, match="inconsistent identity"):
        validate_project_document(_document(graph=graph))

    graph = default_dependency_graph()
    graph["duct"]["upstream"] = {"missing-node": 1}
    with pytest.raises(ProjectFileError, match="invalid upstream node"):
        validate_project_document(_document(graph=graph))


def test_project_document_rejects_current_room_geometry_graph_mismatch():
    service, (room, _other) = _service_with_rooms()
    registry = service.to_dict()
    registry["rooms"][0]["relationship"]["unified_dependencies"][
        "geometry"]["input_fingerprint"] = "wrong-fingerprint"

    with pytest.raises(ProjectFileError, match="geometry dependency fingerprint"):
        _document(registry=registry)


def test_current_report_result_is_blocked_by_stale_upstream():
    graph = default_dependency_graph()
    graph = mark_current(graph, "geometry", revision=3, input_value={"rev": 3})
    graph = mark_current(
        graph, "duct", revision=2, input_value={"in": 1}, result_value={"out": 1},
        upstream={"geometry": 3},
    )
    graph["geometry"]["status"] = "STALE"

    effective = effective_dependency_graph(graph)
    assert effective["duct"]["status"] == "BLOCKED"
    assert "geometry" in effective["duct"]["reason"]

    report = report_dependency_status({"engineering_data": {
        "unified_dependencies": graph,
    }})
    assert report["status"] == "INVALID"
    assert report["records"]["duct"]["status"] == "INVALID"


def test_reporting_does_not_claim_current_when_fingerprints_are_missing():
    graph = mark_current(
        default_dependency_graph(), "geometry", revision=1,
        input_value={"geometry": 1},
    )

    effective = effective_dependency_graph(graph)

    assert effective["geometry"]["status"] == "BLOCKED"
    assert "fingerprints are missing" in effective["geometry"]["reason"]


def test_reporting_malformed_non_object_graph_returns_invalid():
    report = report_dependency_status({"engineering_data": {
        "unified_dependencies": ["not a graph"],
    }})

    assert report["status"] == "INVALID"
    assert all(item["status"] == "INVALID"
               for item in report["records"].values())


def test_project_report_includes_room_level_staleness():
    service, (room, _other) = _service_with_rooms()
    service.record_dependency(
        room.room_id, "equipment", revision=1,
        input_value={"equipment": 1}, result_value={"ok": True},
    )
    service.invalidate_dependencies(
        room.room_id, source="equipment", source_revision=2,
        reason="Equipment changed.",
    )
    graph = default_dependency_graph()
    for kind in graph:
        graph = mark_current(
            graph, kind, revision=1,
            input_value={"kind": kind}, result_value={"current": True},
        )
    report = report_dependency_status({"engineering_data": {
        "unified_dependencies": graph,
        "unified_room_registry": service.to_dict(),
    }})

    assert report["status"] == "STALE"
    assert report["rooms"][room.room_id]["status"] == "STALE"
    assert "diffuser" in report["rooms"][room.room_id]["stale_kinds"]


def test_current_p4_diffuser_result_snapshot_is_available_to_room_designer():
    service, rooms = _service_with_rooms()
    room_id = rooms[0].room_id
    result = {
        "status": "selected",
        "family": "square_scd1_scd2_supply",
        "candidate": {"family": "square_scd1_scd2_supply", "throw_profile_status": "owner_reviewed"},
    }
    service.record_dependency(
        room_id, "diffuser", revision=1,
        input_value={"airflow_cfm": 500}, result_value=result,
    )
    assert service.dependency_result(room_id, "diffuser") == result

    service.invalidate_dependencies(
        room_id, source="geometry", source_revision=2,
        reason="Room geometry changed.",
    )
    assert service.dependency_result(room_id, "diffuser") is None
    assert service.dependency_result(
        room_id, "diffuser", require_current=False
    ) == result

    restored = ProjectRoomService()
    restored.restore_dict(service.to_dict())
    assert restored.dependency_result(
        room_id, "diffuser", require_current=False
    ) == result
