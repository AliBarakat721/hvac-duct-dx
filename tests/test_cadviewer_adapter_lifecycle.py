"""Regression tests for CADViewer adapter callback lifecycle."""
from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from integration.cadviewer_adapter import CadViewerAdapter  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_render_completion_is_ignored_after_adapter_close(qapp, monkeypatch):
    adapter = CadViewerAdapter()
    drawing = SimpleNamespace(unit_scale=1.0)
    render_callbacks = []
    completed = []

    monkeypatch.setattr(adapter._cad_module, "open_drawing", lambda _path: drawing)
    monkeypatch.setattr(adapter._cad_module, "build_snap_data", lambda _drawing: object())
    monkeypatch.setattr(
        adapter._cad_module, "prepare_render_data",
        lambda _drawing, _snap: {"prepared": True},
    )
    monkeypatch.setattr(
        adapter.viewer, "_run_bg",
        lambda _message, load, apply, _on_error: apply(load()),
    )
    monkeypatch.setattr(
        adapter.viewer, "_apply_drawing",
        lambda *_args, **kwargs: render_callbacks.append(kwargs["on_rendered"]),
    )

    adapter.import_dxf_async("staged.dxf", "m", completed.append)
    assert len(render_callbacks) == 1
    assert adapter.close() is True

    render_callbacks[0]()

    assert completed == []


def test_older_render_completion_is_ignored_after_newer_import(qapp, monkeypatch):
    adapter = CadViewerAdapter()
    drawing = SimpleNamespace(unit_scale=1.0)
    render_callbacks = []
    completed = []

    monkeypatch.setattr(adapter._cad_module, "open_drawing", lambda _path: drawing)
    monkeypatch.setattr(adapter._cad_module, "build_snap_data", lambda _drawing: object())
    monkeypatch.setattr(
        adapter._cad_module, "prepare_render_data",
        lambda _drawing, _snap: {"prepared": True},
    )
    monkeypatch.setattr(
        adapter.viewer, "_run_bg",
        lambda _message, load, apply, _on_error: apply(load()),
    )
    monkeypatch.setattr(
        adapter.viewer, "_apply_drawing",
        lambda *_args, **kwargs: render_callbacks.append(kwargs["on_rendered"]),
    )

    adapter.import_dxf_async("first.dxf", "m", lambda units: completed.append(("first", units)))
    adapter.import_dxf_async("second.dxf", "m", lambda units: completed.append(("second", units)))

    render_callbacks[0]()
    assert completed == []

    render_callbacks[1]()
    assert completed == [("second", "m")]
    assert adapter.close() is True
