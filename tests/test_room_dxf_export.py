"""DXF export and known-symbol block restoration tests."""
import ezdxf
import pytest
from ezdxf import bbox as ezbbox

from duct_design.cad import export_dxf_report, import_dxf
from symbols.block_catalog import symbol_primitives_for_block_name
from symbols.room_export import export_room_dxf


def _room_dict():
    return {
        "name": "DXF Room",
        "height": 2.8,
        "walls": [
            {"length": 4.0, "angle": 0.0},
            {"length": 3.0, "angle": 90.0},
            {"length": 4.0, "angle": 180.0},
            {"length": 3.0, "angle": 270.0},
        ],
        "openings": [
            {"kind": "DOOR", "wall_index": 0, "offset": 1.0,
             "width": 0.9, "height": 2.1},
        ],
        "diffusers": [
            {"tag": "D1", "x_m": 1.0, "y_m": 1.2,
             "pattern": "4-way", "blank_side_deg": None},
            {"tag": "D2", "x_m": 3.0, "y_m": 1.8,
             "pattern": "3-way", "blank_side_deg": 180},
        ],
        "returns": [
            {"tag": "R1", "x_m": 3.2, "y_m": 0.7, "size_in": 12},
        ],
    }


def test_room_dxf_contains_walls_openings_and_symbol_inserts(tmp_path):
    path = export_room_dxf(tmp_path / "room.dxf", _room_dict())
    doc = ezdxf.readfile(path)
    msp = doc.modelspace()

    assert doc.header["$INSUNITS"] == 6
    assert len(msp.query('LWPOLYLINE[layer=="ROOM_WALLS"]')) == 5
    assert len(msp.query('LINE[layer=="ROOM_OPENINGS"]')) == 2
    assert [text.plain_text() for text in msp.query('TEXT[layer=="ROOM_OPENINGS"]')] == ["DOOR"]
    inserts = list(msp.query("INSERT"))
    assert len(inserts) == 3
    assert {insert.dxf.name for insert in inserts} == {
        "SCD4_600", "SCD3_600_180", "RETURN4_305"}
    assert all(len(list(doc.blocks.get(name))) > 0 for name in {
        "SCD4_600", "SCD3_600_180", "RETURN4_305"})


def test_room_dxf_accepts_room_object_and_reuses_size_specific_blocks(tmp_path):
    from room_designer import DiffuserPlacement, Opening, ReturnPlacement, Room, Wall

    room = Room(
        name="Room object",
        walls=[Wall(4, 0), Wall(3, 90), Wall(4, 180), Wall(3, 270)],
        openings=[Opening("WINDOW", 1, 0.5, 1.0, 1.2, 0.8)],
        diffusers=[DiffuserPlacement("D1", 1, 1), DiffuserPlacement("D2", 2, 2)],
        returns=[ReturnPlacement("R1", 3, 2, 8)],
    )
    doc = ezdxf.readfile(export_room_dxf(tmp_path / "room_object.dxf", room))
    inserts = list(doc.modelspace().query("INSERT"))
    assert [item.dxf.name for item in inserts].count("SCD4_600") == 2
    assert len(doc.blocks.get("SCD4_600")) > 0


def test_room_dxf_exports_damper_and_indoor_unit_centered(tmp_path):
    from room_designer import (
        DamperPlacement, IndoorUnitPlacement, Room, Wall,
    )

    room = Room(
        walls=[Wall(8, 0), Wall(6, 90), Wall(8, 180), Wall(6, 270)],
        dampers=[DamperPlacement(2.0, 2.0, 90, 1.5)],
        indoor_units=[IndoorUnitPlacement(5.0, 3.0, 30)],
    )
    doc = ezdxf.readfile(export_room_dxf(tmp_path / "components.dxf", room))
    inserts = list(doc.modelspace().query("INSERT"))
    assert {item.dxf.name for item in inserts} == {
        "DX_DAMPER_SCALE_1500", "DX_INDOOR_UNIT"}
    for item in inserts:
        expected = (2.0, 2.0) if item.dxf.name.startswith("DX_DAMPER") else (5.0, 3.0)
        assert (item.dxf.insert.x, item.dxf.insert.y) == pytest.approx(
            expected, abs=1e-6)
        block = doc.blocks.get(item.dxf.name)
        bounds = ezbbox.extents(
            [entity for entity in block if entity.dxftype() != "HATCH"])
        center = ((bounds.extmin.x + bounds.extmax.x) / 2,
                  (bounds.extmin.y + bounds.extmax.y) / 2)
        assert center == pytest.approx((0, 0), abs=1e-6)
        assert item.dxf.rotation == pytest.approx(
            90 if item.dxf.name.startswith("DX_DAMPER") else 30)


def test_export_dxf_report_rebuilds_component_blocks(tmp_path):
    from room_designer import (
        DamperPlacement, IndoorUnitPlacement, Room, Wall,
    )

    room = Room(
        walls=[Wall(8, 0), Wall(6, 90), Wall(8, 180), Wall(6, 270)],
        dampers=[DamperPlacement(2, 2, 45, 1.2)],
        indoor_units=[IndoorUnitPlacement(5, 3, 30)],
    )
    source = export_room_dxf(tmp_path / "component_source.dxf", room)
    source_doc = ezdxf.readfile(source)
    damper_insert = next(
        item for item in source_doc.modelspace().query("INSERT")
        if item.dxf.name == "DX_DAMPER_SCALE_1200")
    damper_insert.dxf.xscale = 1.25
    damper_insert.dxf.yscale = 0.75
    damper_insert.dxf.zscale = 2.0
    source_doc.saveas(source)
    cad = import_dxf(source, target_units="meters")
    result = export_dxf_report(tmp_path / "component_report.dxf", cad)
    doc = ezdxf.readfile(result.path)
    inserts = list(doc.modelspace().query("INSERT"))
    names = {item.dxf.name for item in inserts}
    expected_names = {"DX_DAMPER_SCALE_1200", "DX_INDOOR_UNIT"}
    assert names == expected_names
    for name in expected_names:
        entities = [entity for entity in doc.blocks.get(name)
                    if entity.dxftype() != "HATCH"]
        assert len(entities) == len(symbol_primitives_for_block_name(name))
    assert sum(item.code == "symbol_block_recreated"
               for item in result.diagnostics) == 2
    assert all(item.severity == "WARNING" for item in result.diagnostics
               if item.code == "symbol_block_recreated")
    rotations = {item.dxf.name: item.dxf.rotation for item in inserts}
    assert rotations == {"DX_DAMPER_SCALE_1200": 45, "DX_INDOOR_UNIT": 30}
    scales = {
        item.dxf.name: (item.dxf.xscale, item.dxf.yscale, item.dxf.zscale)
        for item in inserts
    }
    assert scales["DX_DAMPER_SCALE_1200"] == pytest.approx((1.25, 0.75, 2.0))
    assert scales["DX_INDOOR_UNIT"] == pytest.approx((1.0, 1.0, 1.0))


@pytest.mark.parametrize(("units", "unit_code", "metres_to_units"),
                         [("meters", 6, 1.0), ("inches", 1, 1.0 / 0.0254)])
def test_export_dxf_report_rebuilds_known_blocks_in_target_units(
        tmp_path, units, unit_code, metres_to_units):
    source = export_room_dxf(tmp_path / f"source_{units}.dxf", _room_dict())
    cad = import_dxf(source, target_units=units)
    result = export_dxf_report(tmp_path / f"roundtrip_{units}.dxf", cad)
    doc = ezdxf.readfile(result.path)

    assert doc.header["$INSUNITS"] == unit_code
    for name in ("SCD4_600", "SCD3_600_180", "RETURN4_305"):
        content = list(doc.blocks.get(name))
        # write_block adds HATCH entities to fill primitive arrows.
        assert sum(entity.dxftype() != "HATCH" for entity in content) == len(
            symbol_primitives_for_block_name(name))
        assert any(entity.dxftype() == "HATCH" for entity in content)
    supply_outline = [entity for entity in doc.blocks.get("SCD4_600")
                      if entity.dxftype() != "HATCH"]
    bounds = ezbbox.extents(supply_outline)
    assert bounds.extmax.x - bounds.extmin.x == pytest.approx(
        1.7 * metres_to_units, abs=0.001)
    assert sum(d.code == "symbol_block_recreated" for d in result.diagnostics) == 3
    assert not any(d.code == "block_reference_only" for d in result.diagnostics)
    assert any(entity.dxftype() == "TEXT" and "PRELIMINARY" in entity.dxf.text
               for entity in doc.modelspace())


def test_known_symbol_name_catalog_is_constrained():
    assert symbol_primitives_for_block_name("SCD4_600")
    assert symbol_primitives_for_block_name("unknown_block") is None
    assert symbol_primitives_for_block_name("SCD4_999999999") is None


def test_room_export_rejects_invalid_opening(tmp_path):
    room = _room_dict()
    room["openings"][0]["offset"] = 3.5
    with pytest.raises(ValueError, match="does not fit"):
        export_room_dxf(tmp_path / "bad.dxf", room)


def test_parametric_diffuser_patterns_and_rotation_roundtrip_as_named_blocks(tmp_path):
    room = {
        "name": "Parametric SCD Room",
        "walls": [
            {"length": 4.0, "angle": 0.0},
            {"length": 3.0, "angle": 90.0},
            {"length": 4.0, "angle": 180.0},
            {"length": 3.0, "angle": 270.0},
        ],
        "diffusers": [
            {"tag": "D1", "x_m": 0.6, "y_m": 0.6, "face_width_m": 0.6,
             "face_height_m": 0.6, "discharge_pattern": "1-way",
             "direction_deg": 45, "rotation_deg": 0},
            {"tag": "D2", "x_m": 1.2, "y_m": 0.6, "face_width_m": 0.6,
             "face_height_m": 0.6, "discharge_pattern": "2-way-opposed",
             "direction_deg": 45, "rotation_deg": 0},
            {"tag": "D3", "x_m": 1.8, "y_m": 0.6, "face_width_m": 0.6,
             "face_height_m": 0.6, "discharge_pattern": "2-way-corner",
             "direction_deg": 45, "rotation_deg": 0},
            {"tag": "D4", "x_m": 2.4, "y_m": 0.6, "face_width_m": 0.6,
             "face_height_m": 0.6, "discharge_pattern": "3-way",
             "blank_side_deg": 180, "direction_deg": 45, "rotation_deg": 0},
            {"tag": "D5", "x_m": 3.0, "y_m": 0.6, "face_width_m": 0.6,
             "face_height_m": 0.6, "discharge_pattern": "4-way",
             "direction_deg": 45, "rotation_deg": 30},
            {"tag": "D6", "x_m": 3.5, "y_m": 1.5, "face_width_m": 0.6,
             "face_height_m": 0.3, "neck_width_m": 0.4, "neck_height_m": 0.2,
             "dimensions_basis": "nominal_size_proxy",
             "discharge_pattern": "4-way", "direction_deg": 0, "rotation_deg": 0},
        ],
    }
    path = export_room_dxf(tmp_path / "parametric_scd.dxf", room)
    doc = ezdxf.readfile(path)
    inserts = list(doc.modelspace().query("INSERT"))
    names = [item.dxf.name for item in inserts]
    assert names == [
        "SCDP_600_1W_45_9999",
        "SCDP_600_2O_45_9999",
        "SCDP_600_2C_45_9999",
        "SCDP_600_3W_45_180",
        "SCDP_600_4W_45_9999",
        "SCDPR_600x300_N400x200_4W_0_9999",
    ]
    assert [item.dxf.rotation for item in inserts] == pytest.approx([0, 0, 0, 0, 30])
    for item in inserts:
        assert len(list(doc.blocks.get(item.dxf.name))) > 0
        assert symbol_primitives_for_block_name(item.dxf.name) is not None


def test_rectangular_block_catalog_rebuilds_separate_neck_opening():
    primitives = symbol_primitives_for_block_name(
        "SCDPR_600X300_N400X200_4W_0_9999"
    )
    assert primitives is not None
    assert any(
        primitive.kind == "poly"
        and round(max(abs(x) for x, _ in primitive.pts), 6) == 0.2
        and round(max(abs(y) for _, y in primitive.pts), 6) == 0.1
        for primitive in primitives
    )


def test_round_ccd_placement_exports_radial_block(tmp_path):
    room = {
        "name": "Round CCD Room",
        "walls": [
            {"length": 4.0, "angle": 0.0},
            {"length": 3.0, "angle": 90.0},
            {"length": 4.0, "angle": 180.0},
            {"length": 3.0, "angle": 270.0},
        ],
        "diffusers": [
            {"tag": "D1", "x_m": 2.0, "y_m": 1.5,
             "family_id": "round_ccd_supply", "face_width_m": 0.30,
             "face_height_m": 0.30, "rotation_deg": 25.0},
        ],
    }
    doc = ezdxf.readfile(export_room_dxf(tmp_path / "round_ccd.dxf", room))
    insert = list(doc.modelspace().query("INSERT"))[0]
    assert insert.dxf.name == "CCD360_300"
    assert insert.dxf.rotation == pytest.approx(25.0)
    assert symbol_primitives_for_block_name("CCD360_300") is not None
