"""Deferred Qt entry-point tests for the unified project export action."""
from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_unified_export_has_distinct_menu_and_cart_entry_points(qapp, monkeypatch):
    import main

    if not main.DB.exists():
        pytest.skip("Application equipment database is not available.")
    calls = []
    monkeypatch.setattr(
        main.App,
        "export_unified_project_cad",
        lambda self: calls.append("unified"),
    )
    window = main.App()

    assert window.project_export_btn is not window.cart_dxf_btn
    assert "verified project geometry" in window.project_export_btn.toolTip().lower()
    file_menu = window.menuBar().actions()[0].menu()
    unified_action = next(
        action
        for action in file_menu.actions()
        if "Unified Project CAD Export" in action.text()
    )

    window.project_export_btn.click()
    unified_action.trigger()

    assert calls == ["unified", "unified"]
    window.close()


def test_unified_export_reports_partial_and_blocked_readiness_without_writing(
    qapp, monkeypatch, tmp_path
):
    import main
    from integration.project_cad_export_service import ProjectCadExportService

    if not main.DB.exists():
        pytest.skip("Application equipment database is not available.")

    destination = tmp_path / "partial.dxf"
    monkeypatch.setattr(
        main.QFileDialog,
        "getSaveFileName",
        lambda *_args: (str(destination), "AutoCAD DXF Files (*.dxf)"),
    )
    prompts = []
    warnings = []
    exports = []
    monkeypatch.setattr(
        main.QMessageBox,
        "question",
        lambda *args: prompts.append(args[2]) or main.QMessageBox.No,
    )
    monkeypatch.setattr(
        main.QMessageBox,
        "warning",
        lambda *args: warnings.append(args[2]),
    )
    monkeypatch.setattr(
        ProjectCadExportService,
        "export",
        lambda self, workflow: exports.append(workflow),
    )
    finding = SimpleNamespace(
        severity=SimpleNamespace(value="WARNING"),
        message="Spatial routes are unavailable.",
    )
    unavailable = SimpleNamespace(
        entity_type="duct_network",
        entity_id="SUP-1",
        reason="P4 topology does not provide spatial routes.",
    )
    partial_workflow = SimpleNamespace(readiness=SimpleNamespace(
        snapshot_built=True,
        structurally_valid=True,
        exportable_objects=("room-1",),
        unavailable_objects=(unavailable,),
        full_spatial_coverage=False,
        findings=(finding,),
        dxf_export_possible=True,
        state=SimpleNamespace(value="ready_with_warnings"),
    ))
    monkeypatch.setattr(
        ProjectCadExportService,
        "prepare",
        lambda self, *args, **kwargs: partial_workflow,
    )

    window = main.App()
    window.export_unified_project_cad()

    assert prompts and "partial export" in prompts[0].lower()
    assert "P4 topology does not provide spatial routes." in prompts[0]
    assert not exports
    assert window.status.text() == "Unified project CAD export cancelled."

    blocked_workflow = SimpleNamespace(readiness=SimpleNamespace(
        snapshot_built=True,
        structurally_valid=False,
        exportable_objects=(),
        unavailable_objects=(unavailable,),
        full_spatial_coverage=False,
        findings=(finding,),
        dxf_export_possible=False,
        state=SimpleNamespace(value="blocked"),
    ))
    monkeypatch.setattr(
        ProjectCadExportService,
        "prepare",
        lambda self, *args, **kwargs: blocked_workflow,
    )
    window.export_unified_project_cad()

    assert warnings and "No DXF was written." in warnings[-1]
    assert "Spatial coverage: partial or unavailable" in warnings[-1]
    assert not exports
    window.close()


def _saved_export_window(main, tmp_path, *, with_terminal=False):
    from integration.project_relationships import (
        AirTerminalKind,
        ProjectRelationship,
        ProjectRelationshipRegistry,
        RelationshipSource,
        RelationshipStatus,
        RelationshipType,
    )
    from integration.project_room_service import RoomCandidate
    from room_engineering import RoomEngineering

    window = main.App()
    project_path = tmp_path / "export-source.ductdx"
    project_key = str(project_path.resolve())
    window.project_room_service.set_project_context(project_key)
    window.project_relationships = ProjectRelationshipRegistry.empty(
        project_key=project_key,
    )
    window.project_room_service.accept(
        "SYS-1",
        [RoomCandidate(
            "ROOM-CAD-1",
            "Office",
            ((0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)),
        )],
    )
    room = window.project_room_service.list_all_rooms()[0]
    hap_room = RoomEngineering(
        room_id="HAP-1",
        room_name="Office",
        system_id="SYS-1",
        validation_status="passed",
    )
    window.project_room_service.confirm_source_mapping(
        room.project_room_id,
        "hap",
        hap_room.room_id,
        source_name=hap_room.room_name,
        source_system_id="SYS-1",
        actor="Reviewer",
        reason="Mapped export fixture",
        engineering=hap_room.to_dict(),
    )
    window.project_room_service.approve(
        room.project_room_id,
        actor="Reviewer",
        reason="Approved export fixture",
    )
    if with_terminal:
        relationship = ProjectRelationship.create(
            RelationshipType.ROOM_TERMINAL,
            status=RelationshipStatus.RESOLVED,
            source=RelationshipSource.IMPORTED,
            room_id=room.project_room_id,
            system_id="SYS-1",
            terminal_id="TERM-1",
            air_terminal_id="AT-1",
            air_terminal_kind=AirTerminalKind.DIFFUSER,
        )
        window.project_relationships = (
            window.project_relationships.with_relationship(relationship)
        )
    window._project_path = project_key
    assert window.save_project(str(project_path)) is True
    return window


def test_unified_export_uses_verified_persisted_sources_through_real_service(
    qapp, monkeypatch, tmp_path,
):
    from hashlib import sha256

    import ezdxf
    import main
    from integration.project_relationships import (
        AirTerminalKind,
        ProjectRelationship,
        ProjectRelationshipRegistry,
        RelationshipSource,
        RelationshipStatus,
        RelationshipType,
    )
    from integration.project_cad_export_service import ProjectCadExportService

    if not main.DB.exists():
        pytest.skip("Application equipment database is not available.")

    dialog_errors = []
    monkeypatch.setattr(
        main.QMessageBox, "critical",
        staticmethod(lambda *args, **_kwargs: dialog_errors.append(args[2])),
    )
    monkeypatch.setattr(
        main.QMessageBox, "warning",
        staticmethod(lambda *args, **_kwargs: dialog_errors.append(args[2])),
    )
    monkeypatch.setattr(
        main.QMessageBox, "question",
        staticmethod(lambda *_a, **_k: main.QMessageBox.Yes),
    )
    monkeypatch.setattr(
        main.QMessageBox, "information",
        staticmethod(lambda *_a, **_k: main.QMessageBox.Ok),
    )
    window = _saved_export_window(main, tmp_path, with_terminal=False)
    source_path = tmp_path / "verified-source.dxf"
    source_document = ezdxf.new("R2013")
    source_document.header["$INSUNITS"] = 6
    source_document.blocks.new(name="DIFFUSER").add_circle((0, 0), 0.1)
    source_entity = source_document.modelspace().add_blockref(
        "DIFFUSER", (2.0, 3.0),
    )
    source_document.saveas(source_path)
    fingerprint = sha256(source_path.read_bytes()).hexdigest()
    room = window.project_room_service.list_all_rooms()[0]
    window.cad_page.unit_combo.setCurrentIndex(
        window.cad_page.unit_combo.findData("meters")
    )
    window.cad_page.import_file(str(source_path))
    window.project_relationships = ProjectRelationshipRegistry.empty(
        project_key=window.project_room_service.project_key,
    ).with_relationship(ProjectRelationship.create(
        RelationshipType.ROOM_TERMINAL,
        status=RelationshipStatus.RESOLVED,
        source=RelationshipSource.IMPORTED,
        room_id=room.project_room_id,
        system_id=room.system_id,
        terminal_id="TERM-1",
        air_terminal_id="AT-1",
        air_terminal_kind=AirTerminalKind.DIFFUSER,
        cad_handle=source_entity.dxf.handle,
        import_fingerprint=fingerprint,
        metadata={
            "cad_drawing_id": "DRAWING-1",
            "cad_session_id": "SESSION-1",
            "cad_revision": f"sha256:{fingerprint}",
            "cad_import_fingerprint": fingerprint,
        },
    ))
    project_path = tmp_path / "export-source.ductdx"
    assert window.save_project(str(project_path)) is True, dialog_errors

    output_path = tmp_path / "from-ui.dxf"
    monkeypatch.setattr(
        main.QFileDialog,
        "getSaveFileName",
        lambda *_args: (str(output_path), "AutoCAD DXF Files (*.dxf)"),
    )
    original_prepare = ProjectCadExportService.prepare
    workflows = []

    def trace_prepare(service, *args, **kwargs):
        workflow = original_prepare(service, *args, **kwargs)
        workflows.append(workflow)
        return workflow

    monkeypatch.setattr(ProjectCadExportService, "prepare", trace_prepare)
    try:
        window.project_export_btn.click()
        assert not dialog_errors
        assert output_path.exists()
        assert len(workflows) == 1
        assert workflows[0].readiness.state.value == "ready_with_warnings"
        assert len(workflows[0].snapshot.cad_references) == 1
        assert workflows[0].snapshot.cad_references[0].import_fingerprint == fingerprint
        assert len(workflows[0].snapshot.terminals) == 1
        terminal = workflows[0].snapshot.terminals[0]
        assert (terminal.placement.x_m, terminal.placement.y_m) == (2.0, 3.0)
        assert terminal.placement.rotation_deg is None
        exported = ezdxf.readfile(output_path)
        assert len(exported.modelspace().query("POINT")) == 1
        assert not exported.modelspace().query("INSERT")
        point = exported.modelspace().query("POINT")[0]
        payload = json.loads("".join(
            item.value for item in point.get_xdata("HVAC_DUCT_DX")[2:]
            if item.code == 1000
        ))
        assert payload["drawing_id"] == "DRAWING-1"
        assert payload["drawing_revision"] == f"sha256:{fingerprint}"
        assert payload["import_fingerprint"] == fingerprint
        assert "rotation_deg" not in payload
    finally:
        window._shutdown_accepted = True
        window.close()


def test_unified_export_real_service_covers_blocked_partial_success_cancel_and_overwrite(
    qapp, monkeypatch, tmp_path,
):
    import ezdxf
    import main
    from integration.project_cad_export_service import ProjectCadExportService

    if not main.DB.exists():
        pytest.skip("Application equipment database is not available.")

    destination = tmp_path / "actual-service.dxf"
    selected_path = [destination]
    monkeypatch.setattr(
        main.QFileDialog,
        "getSaveFileName",
        lambda *_args: (str(selected_path[0]), "AutoCAD DXF Files (*.dxf)"),
    )
    questions = []
    answers = []
    warnings = []
    monkeypatch.setattr(
        main.QMessageBox,
        "question",
        lambda *args, **kwargs: (
            questions.append(args[2]) or answers.pop(0)
        ),
    )
    monkeypatch.setattr(
        main.QMessageBox,
        "warning",
        lambda *args, **kwargs: warnings.append(args[2]),
    )
    monkeypatch.setattr(
        main.QMessageBox, "information", staticmethod(lambda *_a, **_k: main.QMessageBox.Ok),
    )
    prepare_calls = []
    workflows = []
    original_prepare = ProjectCadExportService.prepare

    def trace_prepare(service, *args, **kwargs):
        prepare_calls.append(kwargs)
        workflow = original_prepare(service, *args, **kwargs)
        workflows.append(workflow)
        return workflow

    monkeypatch.setattr(ProjectCadExportService, "prepare", trace_prepare)

    blocked_window = main.App()
    try:
        blocked_window.export_unified_project_cad()
        assert warnings and "No DXF was written." in warnings[-1]
        assert not workflows[-1].readiness.dxf_export_possible
        assert not destination.exists()
    finally:
        blocked_window._shutdown_accepted = True
        blocked_window.close()

    partial_window = _saved_export_window(main, tmp_path, with_terminal=True)
    try:
        answers.append(main.QMessageBox.Yes)
        partial_window.project_export_btn.click()
        assert "partial export" in questions[-1].lower()
        assert destination.exists()
        exported = ezdxf.readfile(destination)
        assert len(exported.modelspace().query("LWPOLYLINE")) == 1
        assert len(exported.modelspace().query("POINT")) == 0
        assert not exported.modelspace().query("INSERT")
        assert workflows[-1].readiness.state.value == "ready_with_warnings"
        assert prepare_calls[-1]["cad_drawings"] == ()
        assert prepare_calls[-1]["verified_placements"] == ()
    finally:
        partial_window._shutdown_accepted = True
        partial_window.close()

    selected_path[0] = tmp_path / "cancelled.dxf"
    cancelled_window = _saved_export_window(main, tmp_path, with_terminal=True)
    try:
        answers.append(main.QMessageBox.No)
        cancelled_window.export_unified_project_cad()
        assert cancelled_window.status.text() == "Unified project CAD export cancelled."
        assert not selected_path[0].exists()
    finally:
        cancelled_window._shutdown_accepted = True
        cancelled_window.close()

    selected_path[0] = tmp_path / "overwrite.dxf"
    selected_path[0].write_bytes(b"preserve-existing")
    overwrite_window = _saved_export_window(main, tmp_path, with_terminal=True)
    try:
        calls_before = len(prepare_calls)
        answers.append(main.QMessageBox.No)
        overwrite_window.export_unified_project_cad()
        assert selected_path[0].read_bytes() == b"preserve-existing"
        assert len(prepare_calls) == calls_before
    finally:
        overwrite_window._shutdown_accepted = True
        overwrite_window.close()

    selected_path[0] = tmp_path / "ready.dxf"
    ready_window = _saved_export_window(main, tmp_path, with_terminal=False)
    try:
        answers.append(main.QMessageBox.Yes)
        ready_window.project_export_btn.click()
        assert selected_path[0].exists()
        ready_drawing = ezdxf.readfile(selected_path[0])
        assert len(ready_drawing.modelspace().query("LWPOLYLINE")) == 1
        assert len(ready_drawing.modelspace()) == 1
        assert workflows[-1].readiness.dxf_export_possible
    finally:
        ready_window._shutdown_accepted = True
        ready_window.close()
