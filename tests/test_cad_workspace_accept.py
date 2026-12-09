"""Regression tests for the CAD Room Workspace "Accept selected rooms" button.

The button used to be enabled only from the import callback.  Qt swallows
exceptions raised inside a slot, so a single failure anywhere in the
apply/notify chain left the dialog with a disabled Import button, a dead
Accept button and no message at all.  These tests pin the behaviour that
matters: a failure is always reported, the controls always recover, and the
Accept state is derived from what is actually true rather than from a
callback that may never have run.
"""
from __future__ import annotations

import os
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6.QtWidgets")
ezdxf = pytest.importorskip("ezdxf")

from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from integration import cad_workspace_dialog as cwd  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def pump(qapp, predicate, timeout=60.0, step=0.02):
    """Spin a real event loop until ``predicate()`` is true or time runs out."""
    if predicate():
        return True
    loop = QEventLoop()
    state = {"ok": False}

    def check():
        if predicate():
            state["ok"] = True
            loop.quit()

    timer = QTimer()
    timer.setInterval(int(step * 1000))
    timer.timeout.connect(check)
    timer.start()
    QTimer.singleShot(int(timeout * 1000), loop.quit)
    loop.exec()
    timer.stop()
    qapp.processEvents()
    return state["ok"] or predicate()


@pytest.fixture
def dxf(tmp_path):
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 6          # metres, so units resolve without a prompt
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (100, 0), (100, 60), (0, 60)], close=True)
    msp.add_lwpolyline([(0, 0), (100, 0), (100, 60), (0, 60)], close=True)
    path = tmp_path / "plan.dxf"
    doc.saveas(path)
    return str(path)


@pytest.fixture
def dialog(qapp, monkeypatch):
    """A real CADWorkspaceDialog with the file picker stubbed out."""
    warnings = []
    monkeypatch.setattr(cwd.QMessageBox, "warning",
                        staticmethod(lambda *a, **k: warnings.append(a[2])))
    monkeypatch.setattr(cwd.QFileDialog, "getOpenFileName",
                        staticmethod(lambda *a, **k: ("", "")))
    dlg = cwd.CADWorkspaceDialog()
    dlg.warnings = warnings
    yield dlg
    dlg.adapter.close()
    dlg.deleteLater()
    qapp.processEvents()


def _import(dlg, qapp, path):
    cwd.QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (path, ""))
    dlg.import_dxf()
    assert pump(qapp, lambda: dlg.import_button.isEnabled()), "import never finished"


def _add_room(dlg, name="F-010"):
    module = dlg.adapter._cad_module
    dlg.adapter.viewer.rooms = [
        module.Room([(10, 10), (90, 10), (90, 50), (10, 50)], name=name)]
    dlg.adapter.viewer.refresh_rooms()


def test_accept_enables_when_a_room_is_selected(dialog, qapp, dxf):
    _import(dialog, qapp, dxf)
    _add_room(dialog)
    dialog.adapter.viewer.table.selectRow(0)
    qapp.processEvents()
    assert dialog.accept_button.isEnabled()
    assert "1 room(s) selected" in dialog.selection_status.text()


def test_accept_state_is_derived_from_selection_not_a_lost_callback(dialog, qapp, dxf):
    """Even if the import callback never enabled the button, selecting a row must."""
    _import(dialog, qapp, dxf)
    dialog.accept_button.setEnabled(False)      # simulate the callback having been lost
    _add_room(dialog)
    dialog.adapter.viewer.table.selectRow(0)
    qapp.processEvents()
    assert dialog.accept_button.isEnabled()


def test_accept_stays_disabled_without_a_selection(dialog, qapp, dxf):
    _import(dialog, qapp, dxf)
    _add_room(dialog)
    dialog.adapter.viewer.table.clearSelection()
    qapp.processEvents()
    assert not dialog.accept_button.isEnabled()


def test_failure_in_apply_is_reported_and_restores_the_import_button(
        dialog, qapp, dxf, monkeypatch):
    module = dialog.adapter._cad_module
    original = module.Main._apply_drawing

    def boom(self, path, drawing, snap_data=None):
        original(self, path, drawing, snap_data)   # drawing really is applied
        raise RuntimeError("simulated apply failure")

    monkeypatch.setattr(module.Main, "_apply_drawing", boom)
    _import(dialog, qapp, dxf)
    assert dialog.warnings, "the failure must be shown to the user"
    assert "simulated apply failure" in dialog.warnings[-1]
    assert dialog.import_button.isEnabled()
    assert not dialog.accept_button.isEnabled()


def test_failure_in_the_import_callback_is_reported(dialog, qapp, dxf, monkeypatch):
    """A raise inside ``imported`` must not leave the dialog half-dead."""
    class Broken(dict):
        def __getitem__(self, key):
            raise KeyError(key)

    monkeypatch.setattr(cwd, "UNIT_SCALES", Broken())
    _import(dialog, qapp, dxf)
    assert dialog.warnings, "the callback failure must be shown to the user"
    assert dialog.import_button.isEnabled()


def test_busy_worker_reports_an_error_instead_of_hanging(qapp, monkeypatch):
    """``_run_bg`` used to return silently, leaving the caller's buttons disabled."""
    from CADViewer_Enhanced_Final import main as cad_main

    class FakeWorker:
        def isRunning(self):
            return True

    viewer = cad_main.Main()
    viewer._worker = FakeWorker()
    errors = []
    monkeypatch.setattr(cad_main.QMessageBox, "critical",
                        staticmethod(lambda *a, **k: errors.append(a[2])))
    viewer._run_bg("busy", lambda: 1, lambda r: None, errors.append)
    assert errors and "still running" in errors[0]
    viewer._worker = None
    viewer.deleteLater()
    qapp.processEvents()


def test_accept_workspace_reports_unexpected_errors(dialog, qapp, dxf, monkeypatch):
    _import(dialog, qapp, dxf)
    _add_room(dialog)

    def explode():
        raise RuntimeError("viewer already gone")

    monkeypatch.setattr(dialog.adapter, "candidates", explode)
    dialog.accept_workspace()
    assert dialog.warnings and "viewer already gone" in dialog.warnings[-1]
    assert dialog.workspace_result is None


def test_accept_workspace_produces_a_result(dialog, qapp, dxf):
    _import(dialog, qapp, dxf)
    _add_room(dialog)
    dialog.adapter.viewer.table.selectRow(0)
    qapp.processEvents()
    dialog.accept_workspace()
    assert dialog.workspace_result is not None
    assert dialog.workspace_result.accepted_candidates[0].name == "F-010"
    assert dialog.workspace_result.resolved_units == "m"


def test_import_runs_off_the_gui_thread(dialog, qapp, dxf, monkeypatch):
    module = dialog.adapter._cad_module
    seen = []
    original = module.open_drawing

    def spy(path):
        seen.append(threading.current_thread())
        return original(path)

    monkeypatch.setattr(module, "open_drawing", spy)
    _import(dialog, qapp, dxf)
    assert seen
    assert seen[0] is not threading.main_thread()


def _open_via_viewer(dlg, qapp, path):
    """Load through the embedded viewer's own File->Open, not our Import button."""
    dlg.adapter.viewer.open_file(path)
    assert pump(qapp, lambda: dlg.adapter.viewer.drawing is not None), "viewer never loaded"
    for _ in range(20):
        qapp.processEvents()


def test_viewer_open_populates_the_adapter(dialog, qapp, dxf):
    """The embedded viewer has its own Open action; the adapter must notice it."""
    assert dialog.adapter.resolved_units is None
    _open_via_viewer(dialog, qapp, dxf)
    assert dialog.adapter.source_path == dxf
    assert dialog.adapter.resolved_units == "m"


def test_accept_works_after_loading_through_the_viewer(dialog, qapp, dxf):
    """Regression: Accept stayed disabled when the drawing came from viewer Open."""
    _open_via_viewer(dialog, qapp, dxf)
    _add_room(dialog)
    dialog.adapter.viewer.table.selectRow(0)
    qapp.processEvents()
    assert dialog.accept_button.isEnabled()
    dialog.accept_workspace()
    assert dialog.workspace_result is not None
    assert dialog.workspace_result.resolved_units == "m"


def test_viewer_open_reports_the_resolved_units(dialog, qapp, dxf):
    _open_via_viewer(dialog, qapp, dxf)
    assert "Resolved units: m" in dialog.unit_status.text()


def test_unitless_drawing_requires_explicit_units_before_accept(dialog, qapp, tmp_path):
    """CADViewer's mm display default must not be mistaken for DXF metadata."""
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 0          # no unit metadata
    doc.modelspace().add_lwpolyline([(0, 0), (100, 0), (100, 60), (0, 60)], close=True)
    path = tmp_path / "unitless.dxf"
    doc.saveas(path)

    _open_via_viewer(dialog, qapp, str(path))
    assert dialog.adapter.source_units is None
    assert dialog.adapter.resolved_units is None
    assert "no reliable unit metadata" in dialog.unit_status.text().lower()

    _add_room(dialog)
    dialog.adapter.viewer.table.selectRow(0)
    qapp.processEvents()
    assert not dialog.accept_button.isEnabled()

    index = next(i for i, u in enumerate(cwd.UNIT_SCALES) if u == "m") + 1
    dialog.unit_override.setCurrentIndex(index)
    qapp.processEvents()
    assert dialog.adapter.resolved_units == "m"
    assert dialog.adapter.viewer.drawing.unit_scale == pytest.approx(1.0)
    assert dialog.adapter.viewer.rooms[0].unit_scale == pytest.approx(1.0)
    assert "Resolved units: m" in dialog.unit_status.text()
    assert dialog.accept_button.isEnabled()
