import os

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
    view.show()
    app.processEvents()
    view.mode = "ADD_DAMPER"
    QTest.mouseMove(view, QPoint(196, 264))
    QTest.mouseClick(view, Qt.LeftButton, pos=QPoint(196, 264))
    assert len(view.room.dampers) == 1
    assert view.mode == "SELECT"
    view.mode = "ADD_INDOOR_UNIT"
    QTest.mouseMove(view, QPoint(244, 216))
    QTest.mouseClick(view, Qt.LeftButton, pos=QPoint(244, 216))
    assert len(view.room.indoor_units) == 1
    assert view.mode == "SELECT"
    view.close()
