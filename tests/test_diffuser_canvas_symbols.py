"""CAD symbol rendering tests for the Diffuser Selection page canvas."""
import os

import pytest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import ui_shell
from diffuser_calculator import diffuser_face_half_extent_m, get_catalog
from main import App
from room_geometry import RoomGeometry


def test_diffuser_canvas_symbols_use_room_metadata(monkeypatch):
    app = QApplication.instance() or QApplication([])
    calls = {"supply": [], "return": []}

    def supply(_painter, _center, px_per_m, half_m, blank, arrows):
        calls["supply"].append((px_per_m, half_m, blank, arrows))
        return True

    def ret(_painter, _center, px_per_m, half_m, arrows):
        calls["return"].append((px_per_m, half_m, arrows))
        return True

    monkeypatch.setattr(ui_shell, "draw_supply_symbol", supply)
    monkeypatch.setattr(ui_shell, "draw_return_symbol", ret)
    geometry = RoomGeometry.from_vertices(
        [(0, 0), (6.0, 0), (6.0, 4.8), (0, 4.8)], 2.8)
    canvas = ui_shell.DiffuserCanvas()
    canvas.resize(500, 400)
    canvas.set_data(
        20, 16, [(10, 8)], 0.5, "CAD selection",
        cad_room={"diffusers": [{"tag": "D1", "pattern": "3-way",
                                 "blank_side_deg": 180}],
                  "returns": [{"tag": "R1", "x_m": 1.0, "y_m": 1.0,
                               "size_in": 12}]},
        geometry=geometry, face_half_extent_m=0.5)
    canvas.show()
    app.processEvents()
    image = canvas.grab().toImage()
    assert not image.isNull()
    assert calls["supply"]
    assert all(call[1:] == (0.5, 180, True) for call in calls["supply"])
    assert calls["return"]
    assert all(call[1:] == (0.1524, True) for call in calls["return"])


def test_diffuser_canvas_without_cad_room_keeps_old_marker_path(monkeypatch):
    app = QApplication.instance() or QApplication([])
    calls = []
    monkeypatch.setattr(
        ui_shell, "draw_supply_symbol",
        lambda *args: calls.append(args) or True)
    geometry = RoomGeometry.from_vertices(
        [(0, 0), (6.0, 0), (6.0, 4.8), (0, 4.8)], 2.8)
    canvas = ui_shell.DiffuserCanvas()
    canvas.resize(500, 400)
    # New keyword arguments are deliberately omitted for legacy callers.
    canvas.set_data(20, 16, [(10, 8)], 0.5, geometry=geometry)
    canvas.show()
    app.processEvents()
    assert not canvas.grab().toImage().isNull()
    assert calls == []
    assert canvas.geometry is None


def test_main_helper_uses_selected_catalog_face_extent():
    spec = get_catalog("Circular (CCD)")[0]
    app = App.__new__(App)
    app.cart = {"SYS-1": {"diffuser_selection": {
        "type_label": "Circular (CCD)", "model": spec.model,
        "size": spec.size_label,
    }}}
    app.diff_sys_combo = SimpleNamespace(currentText=lambda: "SYS-1")

    assert app._diffuser_canvas_face_half_extent_m() == pytest.approx(
        diffuser_face_half_extent_m(spec))


def test_canvas_does_not_pair_mismatched_saved_records_by_index(monkeypatch):
    app = QApplication.instance() or QApplication([])
    blanks = []
    monkeypatch.setattr(
        ui_shell, "draw_supply_symbol",
        lambda _p, _c, _scale, _half, blank, _arrows: blanks.append(blank) or True)
    geometry = RoomGeometry.from_vertices(
        [(0, 0), (6.0, 0), (6.0, 4.8), (0, 4.8)], 2.8)
    canvas = ui_shell.DiffuserCanvas()
    canvas.resize(500, 400)
    canvas.set_data(
        20, 16, [(5, 5), (10, 8)], 0.5,
        cad_room={"diffusers": [{"tag": "D1", "pattern": "3-way",
                                 "blank_side_deg": 180}]},
        geometry=geometry)
    canvas.show()
    app.processEvents()
    assert not canvas.grab().toImage().isNull()
    assert len(blanks) >= 2
    assert set(blanks) == {None}
