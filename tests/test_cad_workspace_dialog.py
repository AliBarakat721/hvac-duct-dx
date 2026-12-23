"""Regression tests for the CAD Room Workspace dialog contract."""
import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def dialog(qapp):
    from integration.cad_workspace_dialog import CADWorkspaceDialog

    dlg = CADWorkspaceDialog()
    yield dlg
    dlg.adapter.close()
    dlg.deleteLater()
    qapp.processEvents()


def test_dialog_result_method_is_not_shadowed(dialog):
    assert dialog.workspace_result is None
    assert callable(dialog.result)
    assert dialog.result() == QDialog.Rejected


def test_reject_clears_workspace_result_and_keeps_result_callable(dialog):
    dialog.workspace_result = "sentinel"
    dialog.reject()
    assert dialog.workspace_result is None
    assert dialog.result() == QDialog.Rejected


def test_close_is_deferred_instead_of_dropped_while_worker_runs(dialog, monkeypatch):
    """A close request asks the worker to stop and gives visible feedback."""
    calls = []

    class FakeWorker:
        def __init__(self):
            self.interrupted = False

        def isRunning(self):
            return True

        def requestInterruption(self):
            self.interrupted = True
            calls.append("interrupt")

    worker = FakeWorker()
    monkeypatch.setattr(dialog.adapter.viewer, "_worker", worker, raising=False)
    scheduled = []
    monkeypatch.setattr(
        "integration.cad_workspace_dialog.QTimer.singleShot",
        lambda delay, callback: scheduled.append((delay, callback)),
    )

    dialog.reject()

    assert worker.interrupted is True
    assert dialog._close_pending is True
    assert "Cancelling" in dialog.selection_status.text()
    assert scheduled and scheduled[0][0] == 50


def test_worker_timeout_does_not_force_destroy_running_qthread(dialog, monkeypatch):
    """A worker that ignores interruption must not be destroyed with its dialog."""
    class FakeWorker:
        def isRunning(self):
            return True

        def requestInterruption(self):
            pass

    monkeypatch.setattr(dialog.adapter.viewer, "_worker", FakeWorker(), raising=False)
    dialog._defer_until_idle(dialog.reject, attempts=0)

    assert dialog._close_pending is False
    assert "kept open" in dialog.selection_status.text()
    assert dialog.result() == QDialog.Rejected


def test_kept_detection_rooms_are_candidates_without_second_table_selection(dialog, monkeypatch):
    """Detection Preview Keep decisions must survive the CAD workspace handoff."""
    from types import SimpleNamespace

    from integration.project_room_service import RoomCandidate

    room = SimpleNamespace(
        uid="cad-room-1",
        name="Office 101",
        points=[(0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)],
        holes=(),
        status="valid",
    )
    viewer = SimpleNamespace(
        rooms=[room],
        table=SimpleNamespace(selectedIndexes=lambda: []),
        drawing=SimpleNamespace(polylines=[]),
        close=lambda: None,
        deleteLater=lambda: None,
    )
    dialog.adapter.viewer = viewer
    dialog.adapter.source_path = "/tmp/office.dxf"
    dialog.adapter.resolved_units = "m"

    candidates = dialog.adapter.candidates()

    assert len(candidates) == 1
    assert isinstance(candidates[0], RoomCandidate)
    assert candidates[0].candidate_id == "cad-room-1"
    assert candidates[0].metadata["candidate_selection_source"] == "detection_kept_rooms"


def test_explicit_cad_table_selection_overrides_detection_kept_set(dialog, monkeypatch):
    """Manual row selection remains a deliberate subset override."""
    from types import SimpleNamespace

    rooms = [
        SimpleNamespace(uid=f"room-{i}", name=f"Room {i}",
                        points=[(i * 6.0, 0.0), (i * 6.0 + 5.0, 0.0),
                                (i * 6.0 + 5.0, 4.0), (i * 6.0, 4.0)],
                        holes=(), status="valid")
        for i in range(2)
    ]
    viewer = SimpleNamespace(
        rooms=rooms,
        table=SimpleNamespace(
            selectedIndexes=lambda: [SimpleNamespace(row=lambda: 1)],
            rowCount=lambda: 2,
            item=lambda row, column: SimpleNamespace(
                data=lambda role: "room-1" if row == 1 else "room-0"
            ),
        ),
        drawing=SimpleNamespace(polylines=[]),
        close=lambda: None,
        deleteLater=lambda: None,
    )
    dialog.adapter.viewer = viewer
    dialog.adapter.source_path = "/tmp/office.dxf"
    dialog.adapter.resolved_units = "m"

    candidates = dialog.adapter.candidates()

    assert [item.candidate_id for item in candidates] == ["room-1"]
    assert candidates[0].metadata["candidate_selection_source"] == "manual_table_selection"


def test_selected_cad_table_row_uses_stable_uid_after_sorting(dialog):
    """A sorted visual row must resolve by UID, not the original list index."""
    from types import SimpleNamespace

    rooms = [
        SimpleNamespace(uid="room-a", name="A", points=[
            (0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)
        ], holes=(), status="valid"),
        SimpleNamespace(uid="room-b", name="B", points=[
            (6.0, 0.0), (11.0, 0.0), (11.0, 4.0), (6.0, 4.0)
        ], holes=(), status="valid"),
    ]
    viewer = SimpleNamespace(
        rooms=rooms,
        table=SimpleNamespace(
            selectedIndexes=lambda: [SimpleNamespace(row=lambda: 0)],
            rowCount=lambda: 2,
            item=lambda row, column: SimpleNamespace(data=lambda role: "room-b"),
        ),
        drawing=SimpleNamespace(polylines=[]),
        close=lambda: None,
        deleteLater=lambda: None,
    )
    dialog.adapter.viewer = viewer
    dialog.adapter.source_path = "/tmp/office.dxf"
    dialog.adapter.resolved_units = "m"

    candidates = dialog.adapter.candidates()

    assert [item.candidate_id for item in candidates] == ["room-b"]
