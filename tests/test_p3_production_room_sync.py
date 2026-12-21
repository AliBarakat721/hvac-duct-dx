from __future__ import annotations

import inspect
import os
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _app_with_system(main):
    if not main.DB.exists():
        pytest.skip("Application equipment database is not available.")
    window = main.App()
    if window.diff_sys_combo.findText("SYS-1") < 0:
        window.diff_sys_combo.addItem("SYS-1")
    window.diff_sys_combo.setCurrentText("SYS-1")
    window.cart["SYS-1"] = {}
    return window


def _close_window(window):
    window._project_dirty = False
    window.close()


def _cad_workspace(tmp_path, *, candidate_count=1):
    import ezdxf
    from integration.project_room_service import RoomCandidate

    drawing_path = tmp_path / "source.dxf"
    document = ezdxf.new()
    entity = document.modelspace().add_lwpolyline(
        [(0, 0), (4, 0), (4, 4), (0, 4)], close=True,
    )
    document.saveas(drawing_path)
    candidates = []
    for index in range(candidate_count):
        x_offset = index * 6
        candidates.append(RoomCandidate(
            candidate_id=f"capture-{index + 1}",
            name="Office",
            exterior_polygon_m=(
                (x_offset, 0), (x_offset + 4, 0),
                (x_offset + 4, 4), (x_offset, 4),
            ),
            source_drawing=str(drawing_path),
            source_identifiers={"cadviewer_uid": f"transient-{index + 1}"},
            metadata={"resolved_units": "m", "source_unit_scale_m": 1.0},
        ))
    return drawing_path, entity.dxf.handle, SimpleNamespace(
        accepted_candidates=tuple(candidates),
        source_drawing=str(drawing_path),
        resolved_units="m",
    )


def _install_cad_dialog_inputs(monkeypatch, main, *, source_ids, handles, canonical=None):
    values = ["DRAWING-A"]
    handle_index = 0
    for source_id in source_ids:
        values.append(source_id)
        if source_id.strip():
            values.append(handles[handle_index])
            handle_index += 1
    values.append("Reviewed CAD mapping")
    texts = iter(values)
    monkeypatch.setattr(main.QInputDialog, "getText", lambda *_args, **_kwargs: (next(texts), True))
    monkeypatch.setattr(
        main.QInputDialog, "getItem",
        lambda *_args, **_kwargs: (canonical or "Create new canonical ProjectRoom", True),
    )
    monkeypatch.setattr(
        main.QMessageBox, "question",
        lambda *_args, **_kwargs: main.QMessageBox.Yes,
    )


def test_cad_capture_uses_explicit_sync_adapter_and_preserves_provenance(
    qapp, monkeypatch, tmp_path,
):
    import main
    import integration.cad_room_synchronization as cad_sync
    from integration.project_room_service import RoomCandidate

    drawing_path, handle, workspace = _cad_workspace(tmp_path)
    window = _app_with_system(main)
    preexisting = window.project_room_service.accept(
        "SYS-1",
        [RoomCandidate(
            "existing-capture", "Office",
            ((10, 0), (14, 0), (14, 4), (10, 4)),
        )],
    ).accepted[0]

    class WorkspaceDialog:
        workspace_result = workspace

        def __init__(self, _parent):
            pass

        def exec(self):
            return QDialog.Accepted

    monkeypatch.setattr(main, "CADWorkspaceDialog", WorkspaceDialog)
    _install_cad_dialog_inputs(
        monkeypatch, main, source_ids=["CAD-ROOM-01"], handles=[handle],
    )
    warnings = []
    monkeypatch.setattr(
        main.QMessageBox, "warning",
        lambda *_args, **_kwargs: warnings.append(_args[2]),
    )
    calls = []
    synchronize = cad_sync.synchronize_cad_rooms

    def observe(request, service, **kwargs):
        calls.append(request)
        return synchronize(request, service, **kwargs)

    monkeypatch.setattr(cad_sync, "synchronize_cad_rooms", observe)
    monkeypatch.setattr(
        window.project_room_service, "accept",
        lambda *_args, **_kwargs: pytest.fail("CAD capture bypassed the synchronization adapter"),
    )

    window.open_cad_workspace_for_current_system()

    assert not warnings
    assert len(calls) == 1
    assert len(calls[0].mappings) == 1
    created = [
        room for room in window.project_room_service.list_rooms("SYS-1")
        if room.project_room_id != preexisting.project_room_id
    ]
    assert len(created) == 1
    room = created[0]
    assert room.project_room_id != "CAD-ROOM-01"
    assert room.source_drawing == "DRAWING-A"
    relation = window.project_room_service.relationship(room.project_room_id)
    cad = relation["source_mappings"]["cad"]
    assert cad["source_id"] == "CAD-ROOM-01"
    assert cad["source_revision"].startswith("sha256:")
    assert cad["import_fingerprint"]
    assert cad["source_entity_handles"] == [handle]
    assert cad["reason"] == "Reviewed CAD mapping"
    assert drawing_path.exists()
    _close_window(window)


def test_cad_capture_leaves_unmapped_candidate_unlinked(qapp, monkeypatch, tmp_path):
    import main
    from integration.project_room_service import RoomCandidate

    _drawing_path, handle, workspace = _cad_workspace(tmp_path, candidate_count=2)
    window = _app_with_system(main)
    existing = window.project_room_service.accept(
        "SYS-1",
        [RoomCandidate(
            "existing-capture", "Office",
            ((20, 0), (24, 0), (24, 4), (20, 4)),
        )],
    ).accepted[0]

    class WorkspaceDialog:
        workspace_result = workspace

        def __init__(self, _parent):
            pass

        def exec(self):
            return QDialog.Accepted

    monkeypatch.setattr(main, "CADWorkspaceDialog", WorkspaceDialog)
    _install_cad_dialog_inputs(
        monkeypatch, main,
        source_ids=["CAD-ROOM-01", ""],
        handles=[handle],
    )
    window.open_cad_workspace_for_current_system()

    rooms = window.project_room_service.list_rooms("SYS-1")
    assert len(rooms) == 2
    assert any(room.project_room_id == existing.project_room_id for room in rooms)
    assert not any(
        room.source_identifiers.get("cadviewer_uid") == "transient-2"
        for room in rooms
    )
    _close_window(window)


def test_failed_cad_synchronization_rolls_back_registry(qapp, monkeypatch, tmp_path):
    import main

    _drawing_path, _handle, workspace = _cad_workspace(tmp_path)
    window = _app_with_system(main)

    class WorkspaceDialog:
        workspace_result = workspace

        def __init__(self, _parent):
            pass

        def exec(self):
            return QDialog.Accepted

    monkeypatch.setattr(main, "CADWorkspaceDialog", WorkspaceDialog)
    _install_cad_dialog_inputs(
        monkeypatch, main,
        source_ids=["CAD-ROOM-01"],
        handles=["NOT-A-SOURCE-HANDLE"],
    )
    warnings = []
    monkeypatch.setattr(
        main.QMessageBox, "warning",
        lambda *_args, **_kwargs: warnings.append(True),
    )
    before = window.project_room_service.to_dict()

    window.open_cad_workspace_for_current_system()

    assert warnings
    assert window.project_room_service.to_dict() == before
    _close_window(window)


def test_hap_import_entrypoint_calls_sync_adapter_without_auto_mapping(
    qapp, monkeypatch,
):
    import main
    import integration.hap_room_synchronization as hap_sync
    from room_engineering import RoomEngineering, RoomEngineeringResult

    window = _app_with_system(main)
    source_room = RoomEngineering(
        room_id="HAP-ROOM-01",
        room_name="Office",
        system_id="SYS-1",
        extraction_metadata={"hap_source_identity": "HAP-ROOM-01"},
    )
    parsed = RoomEngineeringResult(
        rooms=(source_room,), source_report="report.RTF#digest",
        validation_status="passed",
    )
    monkeypatch.setattr(main, "import_hap_text", lambda *_args, **_kwargs: (None, parsed))
    calls = []
    synchronize = hap_sync.synchronize_hap_rooms

    def observe(service, request):
        calls.append(request)
        return synchronize(service, request)

    monkeypatch.setattr(hap_sync, "synchronize_hap_rooms", observe)
    window._record_hap_import("source report")

    assert len(calls) == 1
    assert calls[0].mappings == ()
    assert calls[0].source_revision == 1
    assert calls[0].source_identity
    assert not window.project_room_service.list_all_rooms()
    assert window._hap_import_lifecycle["current"]["unresolved_source_room_ids"] == [
        "HAP-ROOM-01"
    ]
    _close_window(window)


def test_hap_registry_confirmation_uses_adapter_and_keeps_unmapped_source_unlinked(
    qapp, monkeypatch,
):
    from integration import ProjectRoomService, RoomCandidate
    import integration.hap_room_synchronization as hap_sync
    from integration.room_registry_dialog import RoomRegistryDialog
    from room_engineering import RoomEngineering

    service = ProjectRoomService()
    canonical = service.accept(
        "SYS-1",
        [RoomCandidate(
            "capture-1", "Office", ((0, 0), (4, 0), (4, 4), (0, 4)),
        )],
    ).accepted[0]
    hap_rooms = (
        RoomEngineering(
            room_id="report-row-1", room_name="Office", system_id="SYS-1",
            extraction_metadata={"hap_source_identity": "HAP-ROOM-01"},
        ),
        RoomEngineering(
            room_id="report-row-2", room_name="Office", system_id="SYS-1",
            extraction_metadata={"hap_source_identity": "HAP-ROOM-02"},
        ),
    )
    dialog = RoomRegistryDialog(
        None, service, hap_rooms,
        source_identity="report.RTF#digest", source_revision=4,
    )
    calls = []
    synchronize = hap_sync.synchronize_hap_rooms

    def observe(target_service, request):
        calls.append(request)
        return synchronize(target_service, request)

    monkeypatch.setattr(hap_sync, "synchronize_hap_rooms", observe)
    dialog.table.selectRow(0)
    dialog.hap_combo.setCurrentIndex(1)
    dialog.actor.setText("Reviewer")
    dialog.reason.setText("Reviewed source IDs")
    dialog._confirm_hap()

    assert len(calls) == 1
    assert calls[0].mappings[0].source_room_id == "HAP-ROOM-01"
    assert dialog.last_sync_result.unresolved_source_room_ids == ("HAP-ROOM-02",)
    mapping = service.relationship(canonical.project_room_id)["source_mappings"]["hap"]
    assert mapping["source_id"] == "HAP-ROOM-01"
    assert mapping["source_identity"] == "report.RTF#digest"
    assert mapping["source_revision"] == 4
    assert not any(
        (service.relationship(room.project_room_id).get("source_mappings") or {})
        .get("hap", {}).get("source_id") == "HAP-ROOM-02"
        for room in service.list_all_rooms()
    )
    dialog.close()


def test_hap_registry_sync_failure_rolls_back_and_shows_reason(qapp, monkeypatch):
    from integration import ProjectRoomService, RoomCandidate
    from integration.room_registry_dialog import RoomRegistryDialog
    from room_engineering import RoomEngineering
    from PySide6.QtWidgets import QMessageBox

    service = ProjectRoomService()
    canonical = service.accept(
        "SYS-1",
        [RoomCandidate(
            "capture-1", "Office", ((0, 0), (4, 0), (4, 4), (0, 4)),
        )],
    ).accepted[0]
    hap = RoomEngineering(
        room_id="HAP-ROOM-01", room_name="Office", system_id="SYS-2",
    )
    dialog = RoomRegistryDialog(
        None, service, [hap],
        source_identity="report.RTF#digest", source_revision=2,
    )
    dialog.table.selectRow(0)
    dialog.hap_combo.setCurrentIndex(1)
    dialog.actor.setText("Reviewer")
    dialog.reason.setText("Explicit mapping")
    before = service.to_dict()
    warnings = []
    monkeypatch.setattr(
        QMessageBox, "warning",
        lambda *_args, **_kwargs: warnings.append(_args[2]),
    )

    dialog._confirm_hap()

    assert service.to_dict() == before
    assert warnings and "belongs to system" in warnings[0]
    assert service.find_room(canonical.project_room_id) is not None
    dialog.close()


def test_production_room_paths_cannot_bypass_synchronization_adapters():
    import main
    from integration.room_registry_dialog import RoomRegistryDialog

    cad_entry = inspect.getsource(main.App.open_cad_workspace_for_current_system)
    cad_path = inspect.getsource(main.App._synchronize_cad_workspace)
    hap_import_path = inspect.getsource(main.App._record_hap_import)
    hap_mapping_path = inspect.getsource(RoomRegistryDialog._confirm_hap)

    assert "_synchronize_cad_workspace" in cad_entry
    assert "synchronize_cad_rooms" in cad_path
    assert ".accept(" not in cad_path
    assert "synchronize_hap_rooms" in hap_import_path
    assert "synchronize_hap_rooms" in hap_mapping_path
    assert "confirm_source_mapping(" not in hap_mapping_path

def test_phase3_room_records_resolve_canonical_id_from_hap_source_identity(
    qapp, monkeypatch,
):
    import main
    from integration.hap_room_synchronization import (
        HapRoomMapping, HapRoomSynchronizationRequest, synchronize_hap_rooms,
    )
    from integration.project_room_service import RoomCandidate
    from room_engineering import RoomEngineering, RoomEngineeringResult

    window = _app_with_system(main)
    try:
        hap_room = RoomEngineering(
            room_id="report-row-17",
            room_name="Office",
            system_id="SYS-1",
            extraction_metadata={"hap_source_identity": "HAP-SPACE-STABLE-17"},
        )
        hap_result = RoomEngineeringResult(
            rooms=(hap_room,),
            source_report="design.rtf#sha256",
            validation_status="passed",
        )
        window.room_engineering_result = hap_result.to_dict()
        canonical = window.project_room_service.accept(
            "SYS-1",
            [RoomCandidate(
                "cad-office-17",
                "Office",
                ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0)),
                source_drawing="floor-1.dxf",
            )],
        ).accepted[0]
        synchronize_hap_rooms(
            window.project_room_service,
            HapRoomSynchronizationRequest(
                rooms=(hap_room,),
                mappings=(HapRoomMapping(
                    source_room_id="HAP-SPACE-STABLE-17",
                    project_room_id=canonical.project_room_id,
                    source_revision=1,
                    actor="test",
                    reason="Verify stable HAP source identity mapping",
                ),),
                source_identity="design.rtf#sha256",
                source_revision=1,
            ),
        )

        record = window._p3_room_records()[0]
        assert record["room_id"] == canonical.project_room_id
        assert record["hap_room_id"] == "report-row-17"
        assert record["system_id"] == "SYS-1"
    finally:
        _close_window(window)


def test_phase3_excludes_unmapped_hap_room_when_canonical_registry_exists(
    qapp,
):
    import main
    from integration.project_room_service import RoomCandidate
    from room_engineering import RoomEngineering, RoomEngineeringResult

    window = _app_with_system(main)
    try:
        window.room_engineering_result = RoomEngineeringResult(
            rooms=(
                RoomEngineering(
                    room_id="hap-parser-row-99",
                    room_name="Unmapped Office",
                    system_id="SYS-1",
                    extraction_metadata={
                        "hap_source_identity": "HAP-STABLE-ROOM-99",
                    },
                ),
            ),
            source_report="unmapped-report.rtf#sha256",
            validation_status="passed",
        ).to_dict()
        window.project_room_service.accept(
            "SYS-1",
            [RoomCandidate(
                "cad-office-99",
                "Office",
                ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0)),
                source_drawing="floor-1.dxf",
            )],
        )

        # The CAD room exists, but no HAP-to-canonical mapping was confirmed.
        # Equipment Selection must not fall back to the HAP parser row ID.
        assert window._p3_room_records() == []
    finally:
        _close_window(window)
