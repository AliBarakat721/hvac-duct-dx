import ezdxf
import pytest

from project_components import OutdoorUnitPlacement
from project_persistence import create_project_document, restore_project_components
from symbols.block_catalog import symbol_primitives_for_block_name
from symbols.project_export import export_project_dxf
from symbols.room_export import export_room_dxf


def _settings():
    return {
        "diffuser_application": "Office (Private)", "diffuser_type": "Ceiling Concealed",
        "diffuser_max_nc": 35.0, "diffuser_max_dp_inwg": 0.2,
        "energy_hours_per_year": 2000, "energy_tariff": "0.1",
        "energy_currency": "USD", "diffuser_room_width_ft": 20.0,
        "diffuser_room_length_ft": 20.0, "diffuser_ceiling_height_ft": 10.0,
    }


def _room():
    return {"name": "Room A", "height": 3.0, "origin": [0, 0],
            "walls": [{"length": 5.0, "angle": 0}, {"length": 4.0, "angle": 90},
                      {"length": 5.0, "angle": 180}, {"length": 4.0, "angle": 270}],
            "diffusers": [], "returns": [], "dampers": [], "indoor_units": []}


def test_namespaced_blocks_are_canonical_and_legacy_names_are_readable():
    assert symbol_primitives_for_block_name("DX_DAMPER")
    assert symbol_primitives_for_block_name("DAMPER")
    assert symbol_primitives_for_block_name("DX_INDOOR_UNIT")
    assert symbol_primitives_for_block_name("INDOOR_UNIT")
    assert symbol_primitives_for_block_name("DX_DAMPER_SCALE_1000")
    assert symbol_primitives_for_block_name("DAMPER_SCALE_1000")


def test_room_export_uses_namespaced_equipment_blocks_and_refuses_overwrite(tmp_path):
    target = tmp_path / "room.dxf"
    room = _room() | {
        "dampers": [{"x_m": 2, "y_m": 2, "rotation_deg": 45, "scale": 1}],
        "indoor_units": [{"x_m": 3, "y_m": 2, "rotation_deg": 90}],
    }
    export_room_dxf(target, room)
    doc = ezdxf.readfile(target)
    assert "DX_DAMPER" in doc.blocks
    assert "DX_INDOOR_UNIT" in doc.blocks
    with pytest.raises(FileExistsError):
        export_room_dxf(target, room)


def test_project_outdoor_unit_is_independent_of_rooms_and_round_trips(tmp_path):
    unit = OutdoorUnitPlacement("OU-1", 20.0, -4.0, 35.0, connected_indoor_unit_ids=("IU-1",))
    engineering = {"project_components": {"outdoor_units": [unit.to_dict()]}}
    document = create_project_document({}, _settings(), engineering_data=engineering)
    restored = restore_project_components(document)
    assert restored["outdoor_units"][0]["component_id"] == "OU-1"
    assert restored["outdoor_units"][0]["x_m"] == pytest.approx(20.0)
    assert restored["outdoor_units"][0]["rotation_deg"] == pytest.approx(35.0)

    target = tmp_path / "project.dxf"
    export_project_dxf(target, [_room()], restored["outdoor_units"])
    imported = ezdxf.readfile(target)
    inserts = list(imported.modelspace().query('INSERT[name=="DX_OUTDOOR_UNIT"]'))
    assert len(inserts) == 1
    assert inserts[0].dxf.insert.x == pytest.approx(20.0)
    assert inserts[0].dxf.insert.y == pytest.approx(-4.0)
    assert inserts[0].dxf.rotation == pytest.approx(35.0)
