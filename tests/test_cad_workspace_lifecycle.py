"""Lifecycle and unit-resolution regressions for the CAD Room Workspace.

These cover the parts of the import path that the "Accept selected rooms"
tests did not: the teardown sequence (``reject`` -> ``closeEvent``), the
explicit unit override actually winning over a drawing's metadata, and the
guard rails that keep a closed workspace from touching a deleted Qt object.

``RuntimeError: libshiboken: Internal C++ object (Main) already deleted``
came from calling ``adapter.close()`` twice: ``reject()`` closed and
``deleteLater()``-ed the viewer, then Qt delivered a ``closeEvent`` that
closed it again.  PySide6 swallows the traceback when that happens inside a
slot, and the interpreter could segfault during teardown.
"""
from __future__ import annotations

import os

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


def _dxf(tmp_path, name, insunits):
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = insunits
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (100, 0), (100, 60), (0, 60)], close=True)
    path = tmp_path / name
    doc.saveas(path)
    return str(path)


@pytest.fixture
def dialog(qapp, monkeypatch):
    warnings = []
    monkeypatch.setattr(cwd.QMessageBox, "warning",
                        staticmethod(lambda *a, **k: warnings.append(a[2])))
    monkeypatch.setattr(cwd.QMessageBox, "information",
                        staticmethod(lambda *a, **k: warnings.append("INFO:" + str(a[2]))))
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


def _room(dlg, name="F-010"):
    module = dlg.adapter._cad_module
    dlg.adapter.viewer.rooms = [
        module.Room([(10, 10), (90, 10), (90, 50), (10, 50)], name=name)]
    dlg.adapter.viewer.refresh_rooms()


# --------------------------------------------------------------------------
# teardown
# --------------------------------------------------------------------------
def test_close_is_idempotent(dialog, qapp):
    """reject() then closeEvent() must not touch the deleted viewer twice."""
    assert dialog.adapter.is_alive()
    dialog.reject()
    qapp.processEvents()          # let deleteLater() actually destroy the widget
    assert not dialog.adapter.is_alive()
    # This is what Qt does when the window manager closes an already-rejected
    # dialog; it used to raise libshiboken's "already deleted" RuntimeError.
    dialog.close()
    qapp.processEvents()
    assert dialog.adapter.close() is True


def test_close_event_after_accept_is_safe(dialog, qapp, tmp_path):
    _import(dialog, qapp, _dxf(tmp_path, "a.dxf", 6))
    _room(dialog)
    dialog.adapter.viewer.table.selectRow(0)
    qapp.processEvents()
    dialog.accept_workspace()
    assert dialog.workspace_result is not None
    qapp.processEvents()
    dialog.close()
    qapp.processEvents()
    assert not dialog.adapter.is_alive()


def test_close_reports_busy_worker_and_keeps_viewer_alive(dialog, qapp):
    import time

    def slow():
        time.sleep(1.5)
        return "done"

    dialog.adapter.viewer._run_bg("slow", slow, lambda r: None, lambda m: None)
    assert dialog.adapter.viewer._worker is not None
    assert dialog.adapter.close() is False
    assert dialog.adapter.is_alive()
    assert pump(qapp, lambda: dialog.adapter.viewer._worker is None, timeout=20)
    assert dialog.adapter.close() is True


def test_closed_workspace_ignores_late_signals(dialog, qapp):
    dialog.reject()
    qapp.processEvents()
    # A queued selection change after teardown must be a no-op, not a raise.
    dialog._update_selection_status()
    dialog._refresh_import_state()
    dialog.accept_workspace()
    assert dialog.workspace_result is None


def test_candidates_after_close_raise_a_clear_error(dialog, qapp, tmp_path):
    _import(dialog, qapp, _dxf(tmp_path, "b.dxf", 6))
    dialog.reject()
    qapp.processEvents()
    with pytest.raises(ValueError, match="closed"):
        dialog.adapter.candidates()


def test_import_after_close_is_a_no_op(dialog, qapp, tmp_path):
    dialog.reject()
    qapp.processEvents()
    path = _dxf(tmp_path, "c.dxf", 6)
    cwd.QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (path, ""))
    dialog.import_dxf()          # must not raise or re-enable anything
    assert dialog.adapter.source_path == ""


# --------------------------------------------------------------------------
# units
# --------------------------------------------------------------------------
def test_explicit_override_beats_drawing_metadata_at_import(dialog, qapp, tmp_path):
    """A drawing labelled inch but drawn in metres must be correctable."""
    path = _dxf(tmp_path, "inch.dxf", 1)
    dialog.unit_override.setCurrentIndex(dialog.unit_override.findData("m"))
    _import(dialog, qapp, path)
    assert dialog.adapter.source_units == "inch"
    assert dialog.adapter.resolved_units == "m"
    assert dialog.adapter.viewer.drawing.unit_scale == pytest.approx(1.0)
    assert dialog.adapter.preferred_units == "m"
    _room(dialog)
    dialog.adapter.viewer.table.selectRow(0)
    qapp.processEvents()
    dialog.accept_workspace()
    candidate = dialog.workspace_result.accepted_candidates[0]
    xs = [p[0] for p in candidate.exterior_polygon_m]
    # 90 drawing units at 1 m/unit, not 90 inch = 2.286 m.
    assert max(xs) == pytest.approx(90.0)


def test_unitless_drawing_uses_preselected_explicit_units(dialog, qapp, tmp_path):
    path = _dxf(tmp_path, "unitless.dxf", 0)
    dialog.unit_override.setCurrentIndex(dialog.unit_override.findData("m"))
    _import(dialog, qapp, path)
    assert dialog.adapter.source_units is None
    assert dialog.adapter.resolved_units == "m"
    assert dialog.adapter.preferred_units == "m"
    assert dialog.adapter.viewer.drawing.unit_scale == pytest.approx(1.0)


def test_clearing_the_override_restores_the_drawing_metadata(dialog, qapp, tmp_path):
    path = _dxf(tmp_path, "inch2.dxf", 1)
    _import(dialog, qapp, path)
    dialog.unit_override.setCurrentIndex(dialog.unit_override.findData("m"))
    qapp.processEvents()
    assert dialog.adapter.resolved_units == "m"
    dialog.unit_override.setCurrentIndex(0)      # "Choose units…"
    qapp.processEvents()
    assert dialog.adapter.preferred_units is None
    assert dialog.adapter.resolved_units == "inch"


def test_viewer_open_honours_a_prechosen_unit(dialog, qapp, tmp_path):
    path = _dxf(tmp_path, "inch3.dxf", 1)
    dialog.unit_override.setCurrentIndex(dialog.unit_override.findData("m"))
    dialog.adapter.viewer.open_file(path)
    assert pump(qapp, lambda: dialog.adapter.source_path != ""
                and dialog.adapter.viewer._worker is None)
    assert dialog.adapter.source_units == "inch"
    assert dialog.adapter.resolved_units == "m"
    assert dialog.adapter.viewer.drawing.unit_scale == pytest.approx(1.0)
