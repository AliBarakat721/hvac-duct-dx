from __future__ import annotations

from integration import ProjectRoomService, RoomCandidate
from integration.dependency_invalidation import (
    DependencyStatus, default_dependency_graph, graph_is_current,
    invalidate_downstream, mark_current,
)
from project_reporting import report_dependency_status


SQUARE = ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0))


def _room_service():
    service = ProjectRoomService()
    room = service.accept(
        "SYS-1", [RoomCandidate("CAD-1", "Main Office", SQUARE)]
    ).accepted[0]
    return service, room


def test_dependency_graph_has_explicit_states_and_fingerprints():
    graph = default_dependency_graph()
    graph = mark_current(graph, "geometry", revision=3, input_value={"x": 1})
    graph = mark_current(graph, "hap", revision=7, input_value={"load": 10})
    assert graph["geometry"]["status"] == DependencyStatus.CURRENT
    assert graph["geometry"]["input_fingerprint"]
    assert not graph_is_current(graph)


def test_geometry_change_marks_all_downstream_results_stale():
    service, room = _room_service()
    for kind in ("geometry", "hap", "approval", "equipment", "diffuser", "duct", "report"):
        service.record_dependency(room.room_id, kind, revision=1,
                                  input_value={"kind": kind}, result_value={"ok": True})
    service.update_geometry("SYS-1", room.room_id, ((0, 0), (5, 0), (5, 4), (0, 4)))
    graph = service.dependency_state(room.room_id)
    assert graph["geometry"]["status"] == "CURRENT"
    assert graph["geometry"]["revision"] == 1
    assert all(graph[kind]["status"] == "STALE" for kind in
               ("hap", "approval", "equipment", "diffuser", "duct", "report"))
    assert all(graph[kind]["reason"] for kind in graph if kind != "geometry")


def test_hap_reimport_blocks_approval_and_preserves_downstream_results_as_stale():
    service, room = _room_service()
    for kind in ("geometry", "hap", "approval", "equipment", "diffuser", "duct", "report"):
        service.record_dependency(room.room_id, kind, revision=1,
                                  input_value={"kind": kind}, result_value={"ok": True})
    service.invalidate_source_dependency(
        room.room_id, reason="HAP inputs changed", source_identity="report#abc",
        import_revision=2,
    )
    graph = service.dependency_state(room.room_id)
    assert graph["hap"]["status"] == "CURRENT"
    assert graph["hap"]["revision"] == 2
    assert graph["approval"]["status"] == "BLOCKED"
    assert graph["equipment"]["status"] == "STALE"
    assert graph["diffuser"]["status"] == "STALE"
    assert graph["duct"]["status"] == "STALE"
    assert graph["report"]["status"] == "STALE"


def test_approval_rejection_is_invalid_and_blocks_calculation_chain():
    graph = default_dependency_graph()
    for kind in ("geometry", "hap", "approval", "equipment", "diffuser", "duct", "report"):
        graph = mark_current(graph, kind, revision=1, input_value={kind: 1}, result_value={kind: 2})
    graph = invalidate_downstream(graph, "approval", reason="review rejected")
    graph["approval"]["status"] = DependencyStatus.INVALID
    assert graph["approval"]["status"] == "INVALID"
    assert all(graph[kind]["status"] == "STALE" for kind in
               ("equipment", "diffuser", "duct", "report"))


def test_registry_roundtrip_shape_preserves_unified_dependency_records():
    service, room = _room_service()
    saved = service.record_dependency(
        room.room_id, "duct", revision=4,
        input_value={"network": "N1"}, result_value={"pressure": 0.4},
        upstream={"geometry": 2, "approval": 3},
    )
    restored = ProjectRoomService()
    restored.restore_dict(service.to_dict(), project_key="project.ductdx")
    loaded = restored.dependency_state(room.room_id)
    assert loaded["duct"] == saved
    assert loaded["duct"]["input_fingerprint"]
    assert loaded["duct"]["result_fingerprint"]


def test_report_labels_stale_dependency_graph_without_recalculation():
    document = {
        "engineering_data": {
            "unified_dependencies": invalidate_downstream(
                default_dependency_graph(), "geometry", reason="geometry changed"
            )
        }
    }
    status = report_dependency_status(document)
    assert status["status"] == "STALE"
    assert "duct" in status["stale_kinds"]
    assert status["records"]["duct"]["reason"] == "geometry changed"
