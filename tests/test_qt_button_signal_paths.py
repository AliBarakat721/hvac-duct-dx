"""Regression tests for ``QPushButton.clicked`` -> optional ``path`` slots.

``QAbstractButton.clicked`` emits ``checked: bool``.  Connecting it directly to
a slot whose first optional positional argument is ``path`` therefore passes
``False`` as the path: the "pick a file" branch is skipped and the call either
returns early or raises ``TypeError`` inside ``Path(False)``.

These tests drive the *real* buttons with ``QTest.mouseClick`` and assert the
file dialogs are reached, the chosen path is used, files are written, and
cancellation is harmless.
"""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import ezdxf  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


class DialogSpy:
    """Records dialog invocations and returns a scripted result."""

    def __init__(self, result):
        self.result = result
        self.calls: list[tuple] = []

    def __call__(self, *args, **kwargs):
        self.calls.append(args)
        return self.result


def _write_dxf(path: Path) -> Path:
    doc = ezdxf.new("R2013")
    doc.header["$INSUNITS"] = 1
    doc.layers.new("SUPPLY-DUCT")
    doc.layers.new("SUPPLY-DIFFUSER")
    doc.layers.new("ROOM-BOUNDARY")
    msp = doc.modelspace()
    msp.add_line((0, 0), (200, 0), dxfattribs={"layer": "SUPPLY-DUCT"})
    msp.add_circle((200, 0), 3, dxfattribs={"layer": "SUPPLY-DIFFUSER"})
    msp.add_lwpolyline(
        [(0, 10), (100, 10), (100, 50), (50, 50), (50, 40), (0, 40)],
        close=True,
        dxfattribs={"layer": "ROOM-BOUNDARY"},
    )
    doc.saveas(path)
    return path


def _cad_page_with_result(tmp_path: Path):
    """Return a CAD page that already holds a calculated engineering result."""
    from duct_design.cad.qt_page import CadIntegrationPage

    source = _write_dxf(tmp_path / "signal-path.dxf")
    page = CadIntegrationPage()
    page.unit_combo.setCurrentIndex(page.unit_combo.findData("inches"))
    assert page.import_file(str(source)) is None  # direct call, no dialog
    assert page._cad is not None, page.status.text()

    duct = next(e for e in page._cad.entities if e.layer == "SUPPLY-DUCT")
    terminal = next(e for e in page._cad.entities if e.layer == "SUPPLY-DIFFUSER")
    room = next(e for e in page._cad.entities if e.layer == "ROOM-BOUNDARY")
    mapping = {
        "network_id": "CAD-SIGNAL",
        "network_type": "SUPPLY",
        "layer_categories": {"SUPPLY-DUCT": "supply_duct", "SUPPLY-DIFFUSER": "diffuser"},
        "segment_handles": [duct.handle],
        "source_or_sink_coordinate": [0, 0],
        "tolerance": 0.001,
        "terminal_mappings": [
            {
                "handle": terminal.handle,
                "terminal_id": "T-1",
                "airflow_cfm": 500,
                "node_coordinate": [200, 0],
                "category": "diffuser",
                "room_id": "ROOM-1",
            }
        ],
        "rooms": [{"handle": room.handle, "room_id": "ROOM-1", "height_m": 3}],
    }
    page.mapping_json.setPlainText(json.dumps(mapping))
    assert page.build_and_calculate() is True, page.status.text()
    assert page._engineering_result is not None
    return page


# ---------------------------------------------------------------------------
# CAD: Import DXF
# ---------------------------------------------------------------------------


def test_cad_import_button_opens_dialog_and_loads_selected_file(qapp, tmp_path, monkeypatch):
    from duct_design.cad.qt_page import CadIntegrationPage

    source = _write_dxf(tmp_path / "import-click.dxf")
    spy = DialogSpy((str(source), "DXF Files (*.dxf)"))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(spy))

    page = CadIntegrationPage()
    page.unit_combo.setCurrentIndex(page.unit_combo.findData("inches"))
    QTest.mouseClick(page.import_button, Qt.MouseButton.LeftButton)
    qapp.processEvents()

    assert len(spy.calls) == 1, "Import DXF button never reached QFileDialog"
    assert page._cad is not None, page.status.text()
    assert Path(page._cad.path) == source
    assert page.layers.count() > 0
    assert "Imported DXF" in page.status.text()
    page.close()


def test_cad_import_button_cancel_is_safe(qapp, tmp_path, monkeypatch):
    from duct_design.cad.qt_page import CadIntegrationPage

    spy = DialogSpy(("", ""))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(spy))

    page = CadIntegrationPage()
    QTest.mouseClick(page.import_button, Qt.MouseButton.LeftButton)
    qapp.processEvents()

    assert len(spy.calls) == 1
    assert page._cad is None
    assert page.layers.count() == 0
    assert page.status.text() == "No DXF loaded"
    page.close()


# ---------------------------------------------------------------------------
# CAD: Export engineering report
# ---------------------------------------------------------------------------


def test_cad_export_button_opens_dialog_and_writes_selected_path(qapp, tmp_path, monkeypatch):
    page = _cad_page_with_result(tmp_path)
    destination = tmp_path / "cad-report.json"
    spy = DialogSpy((str(destination), "JSON (*.json)"))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(spy))

    assert page.export_button.isEnabled()
    QTest.mouseClick(page.export_button, Qt.MouseButton.LeftButton)
    qapp.processEvents()

    assert len(spy.calls) == 1, "Export button never reached QFileDialog"
    assert destination.is_file(), page.status.text()
    assert json.loads(destination.read_text()) is not None
    assert "exported" in page.status.text().lower()
    page.close()


def test_cad_export_button_cancel_writes_nothing(qapp, tmp_path, monkeypatch):
    page = _cad_page_with_result(tmp_path)
    spy = DialogSpy(("", ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(spy))
    before = page.status.text()

    QTest.mouseClick(page.export_button, Qt.MouseButton.LeftButton)
    qapp.processEvents()

    assert len(spy.calls) == 1
    assert page.status.text() == before
    assert list(tmp_path.glob("*.json")) == []
    page.close()


def test_cad_export_button_without_result_does_not_open_dialog(qapp, tmp_path, monkeypatch):
    from duct_design.cad.qt_page import CadIntegrationPage

    spy = DialogSpy((str(tmp_path / "never.json"), "JSON (*.json)"))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(spy))

    page = CadIntegrationPage()
    assert not page.export_button.isEnabled()
    QTest.mouseClick(page.export_button, Qt.MouseButton.LeftButton)
    qapp.processEvents()

    assert spy.calls == []
    assert page.export_report() is False
    page.close()


# ---------------------------------------------------------------------------
# Duct design: Export authoritative report
# ---------------------------------------------------------------------------


def test_duct_export_button_opens_dialog_and_writes_selected_path(qapp, tmp_path, monkeypatch):
    from duct_design.qt_page import DuctDesignTab

    page = DuctDesignTab()
    QTest.mouseClick(page.calculate_network_button, Qt.MouseButton.LeftButton)
    qapp.processEvents()
    assert page._engineering_result is not None, page.engineering_status.text()

    destination = tmp_path / "duct-report.json"
    spy = DialogSpy((str(destination), "JSON (*.json)"))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(spy))

    assert page.export_engineering_button.isEnabled()
    QTest.mouseClick(page.export_engineering_button, Qt.MouseButton.LeftButton)
    qapp.processEvents()

    assert len(spy.calls) == 1, "Export button never reached QFileDialog"
    assert destination.is_file(), page.engineering_status.text()
    assert json.loads(destination.read_text()) is not None
    assert "exported" in page.engineering_status.text().lower()
    page.close()


def test_duct_export_button_cancel_writes_nothing(qapp, tmp_path, monkeypatch):
    from duct_design.qt_page import DuctDesignTab

    page = DuctDesignTab()
    QTest.mouseClick(page.calculate_network_button, Qt.MouseButton.LeftButton)
    qapp.processEvents()
    assert page._engineering_result is not None

    spy = DialogSpy(("", ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(spy))
    before = page.engineering_status.text()

    QTest.mouseClick(page.export_engineering_button, Qt.MouseButton.LeftButton)
    qapp.processEvents()

    assert len(spy.calls) == 1
    assert page.engineering_status.text() == before
    assert list(tmp_path.glob("*.json")) == []
    page.close()


def test_duct_export_button_without_result_does_not_open_dialog(qapp, tmp_path, monkeypatch):
    from duct_design.qt_page import DuctDesignTab

    spy = DialogSpy((str(tmp_path / "never.json"), "JSON (*.json)"))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(spy))

    page = DuctDesignTab()
    assert not page.export_engineering_button.isEnabled()
    QTest.mouseClick(page.export_engineering_button, Qt.MouseButton.LeftButton)
    qapp.processEvents()

    assert spy.calls == []
    assert page.export_engineering_report() is False
    assert "Calculate a connected network" in page.engineering_status.text()
    page.close()


# ---------------------------------------------------------------------------
# Static guard: never bind clicked() to a slot taking an optional str path
# ---------------------------------------------------------------------------


def _optional_str_param(node: ast.FunctionDef) -> bool:
    args = node.args.args[1:]  # drop ``self``
    defaults = node.args.defaults
    if not defaults:
        return False
    offset = len(args) - len(defaults)
    for index, arg in enumerate(args):
        if index < offset:
            continue
        if arg.arg != "path":
            continue
        annotation = ast.unparse(arg.annotation) if arg.annotation else ""
        if "str" in annotation or "Path" in annotation:
            return True
    return False


def test_no_clicked_signal_bound_to_optional_path_slot():
    """A bare ``clicked.connect(self.slot)`` would pass ``False`` as ``path``."""
    violations: list[str] = []
    for source in sorted((REPO_ROOT / "duct_design").rglob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for klass in [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]:
            methods = {n.name: n for n in klass.body if isinstance(n, ast.FunctionDef)}
            for call in [n for n in ast.walk(klass) if isinstance(n, ast.Call)]:
                func = call.func
                if not (
                    isinstance(func, ast.Attribute)
                    and func.attr == "connect"
                    and isinstance(func.value, ast.Attribute)
                    and func.value.attr == "clicked"
                ):
                    continue
                if not call.args:
                    continue
                target = call.args[0]
                if not (
                    isinstance(target, ast.Attribute)
                    and isinstance(target.value, ast.Name)
                    and target.value.id == "self"
                ):
                    continue
                method = methods.get(target.attr)
                if method is not None and _optional_str_param(method):
                    violations.append(
                        f"{source.relative_to(REPO_ROOT)}:{call.lineno} -> {target.attr}"
                    )
    assert violations == [], (
        "clicked(bool) is bound directly to a slot with an optional path; "
        f"wrap it in a lambda: {violations}"
    )
