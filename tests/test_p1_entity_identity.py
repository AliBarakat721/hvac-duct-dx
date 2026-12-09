import pytest

from project_components import OutdoorUnitPlacement
from project_persistence import (
    ProjectFileError,
    create_project_document,
    migrate_project_document,
    restore_project_components,
    restore_project_state,
)
from room_designer import IndoorUnitPlacement, Room, Wall


def _settings():
    return {
        "diffuser_application": "Office (Private)",
        "diffuser_type": "Ceiling Concealed",
        "diffuser_max_nc": 35.0,
        "diffuser_max_dp_inwg": 0.2,
        "energy_hours_per_year": 2000,
        "energy_tariff": "0.1",
        "energy_currency": "USD",
        "diffuser_room_width_ft": 20.0,
        "diffuser_room_length_ft": 20.0,
        "diffuser_ceiling_height_ft": 10.0,
    }


def _room_payload(indoor_units):
    return Room(
        name="Living Room",
        canonical_room_id="ROOM-1",
        walls=[Wall(5, 0), Wall(4, 90), Wall(5, 180), Wall(4, 270)],
        indoor_units=indoor_units,
    ).to_dict()


def _cart(room):
    return {
        "System A": {
            "cad_room_data": room,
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
        }
    }


def test_new_indoor_units_have_distinct_persistent_ids():
    first = IndoorUnitPlacement(1, 1)
    second = IndoorUnitPlacement(2, 1)
    assert first.indoor_unit_id
    assert second.indoor_unit_id != first.indoor_unit_id


def test_legacy_room_migration_is_idempotent_and_reorder_stable():
    legacy = {
        "name": "Living Room",
        "canonical_room_id": "ROOM-1",
        "height": 2.8,
        "origin": [0, 0],
        "walls": [
            {"length": 5, "angle": 0}, {"length": 4, "angle": 90},
            {"length": 5, "angle": 180}, {"length": 4, "angle": 270},
        ],
        "indoor_units": [
            {"x_m": 1.0, "y_m": 1.0, "rotation_deg": 0},
            {"x_m": 3.0, "y_m": 2.0, "rotation_deg": 90},
        ],
    }
    first = Room.from_dict(legacy)
    second = Room.from_dict(first.to_dict())
    reordered = Room.from_dict({**legacy, "indoor_units": list(reversed(legacy["indoor_units"]))})
    ids_by_position = {(u.x_m, u.y_m): u.indoor_unit_id for u in first.indoor_units}
    assert [u.indoor_unit_id for u in second.indoor_units] == [
        u.indoor_unit_id for u in first.indoor_units]
    assert {(u.x_m, u.y_m): u.indoor_unit_id for u in reordered.indoor_units} == ids_by_position


def test_ids_survive_project_save_state_round_trip():
    room = Room(
        name="Living Room",
        canonical_room_id="ROOM-1",
        walls=[Wall(5, 0), Wall(4, 90), Wall(5, 180), Wall(4, 270)],
        indoor_units=[IndoorUnitPlacement(1, 1), IndoorUnitPlacement(3, 2)],
    )
    expected = [unit.indoor_unit_id for unit in room.indoor_units]
    document = create_project_document(_cart(room.to_dict()), _settings())
    cart, *_ = restore_project_state(document)
    restored = Room.from_dict(cart["System A"]["cad_room_data"])
    assert [unit.indoor_unit_id for unit in restored.indoor_units] == expected


def test_legacy_project_migration_persists_ids_without_generating_new_ones():
    room = _room_payload([IndoorUnitPlacement(1, 1)])
    legacy = create_project_document(_cart(room), _settings())
    legacy["cart"][0]["room"]["indoor_units"][0].pop("indoor_unit_id")
    migrated = migrate_project_document(legacy)
    again = migrate_project_document(migrated)
    assert migrated["cart"][0]["room"]["indoor_units"] == again["cart"][0]["room"]["indoor_units"]
    assert migrated["cart"][0]["room"]["indoor_units"][0]["indoor_unit_id"]


def test_outdoor_unit_unknown_indoor_reference_is_rejected():
    room = _room_payload([IndoorUnitPlacement(1, 1, indoor_unit_id="IU-1")])
    engineering = {
        "project_components": {
            "outdoor_units": [
                OutdoorUnitPlacement(
                    "OU-1", 10, 10, connected_indoor_unit_ids=("IU-MISSING",)
                ).to_dict()
            ]
        }
    }
    with pytest.raises(ProjectFileError, match="unknown indoor unit"):
        create_project_document(_cart(room), _settings(), engineering_data=engineering)


def test_outdoor_unit_existing_indoor_reference_round_trips():
    room = _room_payload([IndoorUnitPlacement(1, 1, indoor_unit_id="IU-1")])
    engineering = {
        "project_components": {
            "outdoor_units": [
                OutdoorUnitPlacement(
                    "OU-1", 10, 10, connected_indoor_unit_ids=("IU-1",)
                ).to_dict()
            ]
        }
    }
    document = create_project_document(_cart(room), _settings(), engineering_data=engineering)
    restored = restore_project_components(document)
    assert restored["outdoor_units"][0]["connected_indoor_unit_ids"] == ["IU-1"]


def test_duplicate_indoor_unit_ids_are_rejected_project_wide():
    first = _room_payload([IndoorUnitPlacement(1, 1, indoor_unit_id="IU-1")])
    second = _room_payload([IndoorUnitPlacement(3, 2, indoor_unit_id="IU-1")])
    cart = _cart(first)
    cart["System B"] = {**cart["System A"], "cad_room_data": second}
    with pytest.raises(ProjectFileError, match="unique across the project"):
        create_project_document(cart, _settings())


def test_standalone_outdoor_units_keep_normalization_without_room_registry():
    payload = {"outdoor_units": [
        OutdoorUnitPlacement(
            "OU-standalone", 10, 10, connected_indoor_unit_ids=("IU-unknown",)
        ).to_dict()
    ]}
    normalized = restore_project_components(
        create_project_document(
            {}, _settings(), engineering_data={"project_components": payload}
        )
    )
    assert normalized["outdoor_units"][0]["component_id"] == "OU-standalone"
    assert normalized["outdoor_units"][0]["connected_indoor_unit_ids"] == ["IU-unknown"]
