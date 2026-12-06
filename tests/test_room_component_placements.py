import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from project_persistence import create_project_document, restore_project_state
from room_designer import (
    DamperPlacement,
    IndoorUnitPlacement,
    PlanView,
    Room,
    Wall,
)


def test_legacy_room_dict_without_new_components_loads_with_empty_lists():
    legacy = {
        "name": "Old room",
        "height": 2.8,
        "wall_thickness": 0.2,
        "walls": [
            {"length": 5, "angle": 0},
            {"length": 4, "angle": 90},
            {"length": 5, "angle": 180},
            {"length": 4, "angle": 270},
        ],
        "openings": [],
        "diffusers": [],
        "returns": [],
    }
    room = Room.from_dict(legacy)
    assert room.dampers == []
    assert room.indoor_units == []
    assert Room.from_dict(room.to_dict()).to_dict()["dampers"] == []


def test_legacy_component_origin_is_migrated_once_to_center():
    legacy = {
        "height": 2.8,
        "walls": [
            {"length": 8, "angle": 0}, {"length": 6, "angle": 90},
            {"length": 8, "angle": 180}, {"length": 6, "angle": 270},
        ],
        "dampers": [{"x_m": 1.0, "y_m": 1.0, "rotation_deg": 0, "scale": 1}],
        "indoor_units": [{"x_m": 2.0, "y_m": 2.0, "rotation_deg": 0}],
    }
    centered = Room.from_dict(legacy)
    assert centered.dampers[0].x_m == pytest.approx(1.515)
    assert centered.dampers[0].y_m == pytest.approx(1.0025)
    assert centered.indoor_units[0].x_m == pytest.approx(2.4075)
    assert centered.indoor_units[0].y_m == pytest.approx(2.775)
    again = Room.from_dict(centered.to_dict())
    assert again.dampers[0].x_m == pytest.approx(centered.dampers[0].x_m)
    assert again.indoor_units[0].y_m == pytest.approx(centered.indoor_units[0].y_m)


def test_component_placements_round_trip_through_project_document():
    room = Room(
        name="Components",
        walls=[Wall(5, 0), Wall(4, 90), Wall(5, 180), Wall(4, 270)],
        dampers=[DamperPlacement(1.25, 2.5, 30, 1.2)],
        indoor_units=[IndoorUnitPlacement(3.0, 3.5, 90)],
    )
    document = create_project_document(
        {"System A": {
            "cad_room_data": room.to_dict(),
            "model": "TEST-UNIT",
            "catalog": "Test catalog",
            "class_kbtu": 24,
            "total_btu": 24000,
            "sensible_btu": 18000,
            "cfm": 800,
            "esp": 0.5,
            "outdoor": 95,
            "fan": "High",
            "status": "Selected",
        }}, settings={
            "diffuser_application": "Supply",
            "diffuser_type": "4-way",
            "diffuser_max_nc": 35,
            "diffuser_max_dp_inwg": 0.1,
            "energy_hours_per_year": 2000,
            "energy_tariff": "0.1",
            "energy_currency": "USD",
            "diffuser_room_width_ft": 16,
            "diffuser_room_length_ft": 20,
            "diffuser_ceiling_height_ft": 9,
        })
    cart, _, _, _ = restore_project_state(document)
    restored = Room.from_dict(cart["System A"]["cad_room_data"])
    assert restored.dampers == [DamperPlacement(1.25, 2.5, 30, 1.2)]
    assert restored.indoor_units == [IndoorUnitPlacement(3.0, 3.5, 90)]


def test_plan_view_renders_new_component_symbols_offscreen(tmp_path):
    app = QApplication.instance() or QApplication([])
    room = Room(
        walls=[Wall(5, 0), Wall(4, 90), Wall(5, 180), Wall(4, 270)],
        dampers=[DamperPlacement(1.0, 1.0, 20, 1.0)],
        indoor_units=[IndoorUnitPlacement(2.5, 2.0, 0)],
    )
    view = PlanView()
    view.resize(520, 500)
    view.zoom = 48.0
    view.pan = QPointF(100.0, 360.0)
    view.set_room(room)
    view.show()
    app.processEvents()
    image = view.grab().toImage()
    assert not image.isNull()
    assert image.save(str(tmp_path / "room_component_placements.png"))
    view.close()


def test_toolbar_placement_modes_add_components_on_click():
    app = QApplication.instance() or QApplication([])
    view = PlanView()
    view.resize(520, 500)
    view.zoom = 48.0
    view.pan = QPointF(100.0, 360.0)
    view.set_room(Room(
        walls=[Wall(8, 0), Wall(6, 90), Wall(8, 180), Wall(6, 270)]))
    view.show()
    app.processEvents()
    view.mode = "ADD_DAMPER"
    QTest.mouseMove(view, QPoint(196, 264))
    QTest.mouseClick(view, Qt.LeftButton, pos=QPoint(196, 264))
    assert len(view.room.dampers) == 1
    assert view.mode == "SELECT"
    assert view.selected_component == ("damper", 0)
    assert view.rotate_selected_component()
    assert view.room.dampers[0].rotation_deg == 90
    assert view.delete_selected_component()
    assert view.room.dampers == []
    view.mode = "ADD_INDOOR_UNIT"
    QTest.mouseMove(view, QPoint(244, 216))
    QTest.mouseClick(view, Qt.LeftButton, pos=QPoint(244, 216))
    assert len(view.room.indoor_units) == 1
    assert view.mode == "SELECT"
    view.close()


def test_component_placement_rejects_outside_and_overlapping_footprints():
    view = PlanView()
    view.set_room(Room(
        walls=[Wall(8, 0), Wall(6, 90), Wall(8, 180), Wall(6, 270)]))
    assert not view.add_indoor_unit_at(0.1, 0.1)
    assert view.last_component_placement_error
    assert view.add_damper_at(2, 2)
    assert not view.add_indoor_unit_at(2, 2)
    assert len(view.room.dampers) == 1
    assert view.room.indoor_units == []
