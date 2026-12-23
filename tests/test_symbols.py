"""Stable geometry snapshots plus optional comparisons with source DXF scripts."""
import os
import subprocess
import sys

import ezdxf
import pytest
from ezdxf import bbox as ezbbox

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from symbols import damper, indoor_unit, outdoor_unit, return_4way, supply_4way
from symbols.primitives import bbox

SRC = os.environ.get("BLOCK_SCRIPTS", "/mnt/user-data/uploads")


def original_block(script, block, tmp_path):
    subprocess.run([sys.executable, os.path.join(SRC, script)], cwd=tmp_path, check=True,
                   capture_output=True)
    doc = ezdxf.readfile(tmp_path / (script[:-3] + ".dxf"))
    blk = doc.blocks.get(block)
    ents = [e for e in blk if e.dxftype() != "HATCH"]
    ext = ezbbox.extents(ents)
    return (ext.extmin.x, ext.extmin.y, ext.extmax.x, ext.extmax.y), len(ents)


# Fixed snapshots keep CI coverage independent of the optional original scripts.
SNAPSHOTS = [
    ("supply", lambda: supply_4way.build(0.3), 16, (-0.85, -0.85, 0.85, 0.85)),
    ("return", lambda: return_4way.build(0.3), 28,
     (-1.1551, -1.1551, 1.1551, 1.1551)),
    ("damper", lambda: damper.build(), 16, (-0.12, -0.0863, 1.15, 0.0912)),
    ("indoor", lambda: indoor_unit.build(), 104, (-0.105, -0.155, 0.92, 1.705)),
    ("outdoor", lambda: outdoor_unit.build(), 30, (-0.012, 0.0, 1.028, 0.962)),
]


@pytest.mark.parametrize("name,make,count,expected_bbox", SNAPSHOTS)
def test_symbol_snapshot(name, make, count, expected_bbox):
    prims = make()
    assert len(prims) == count, name
    assert bbox(prims) == pytest.approx(expected_bbox, abs=0.0001), name


ORIGINAL_CASES = [
    ("supply_diffuser.py", "SUPPLY_DIFFUSER", lambda: supply_4way.build(0.3)),
    ("return_diffuser.py", "RETURN_DIFFUSER", lambda: return_4way.build(0.3)),
    ("damper.py", "DAMPER", lambda: damper.build()),
    ("indoor_unit.py", "INDOOR_UNIT", lambda: indoor_unit.build()),
    ("outdoor_unit.py", "OUTDOOR_UNIT", lambda: outdoor_unit.build()),
]


@pytest.mark.parametrize("script,block,make", ORIGINAL_CASES)
@pytest.mark.skipif(
    not all(os.path.exists(os.path.join(SRC, script))
            for script, _block, _make in ORIGINAL_CASES),
    reason="original reference scripts are not available",
)
def test_matches_original(script, block, make, tmp_path):
    ref_bbox, ref_n = original_block(script, block, tmp_path)
    prims = make()
    for actual, expected in zip(bbox(prims), ref_bbox):
        assert actual == pytest.approx(expected, abs=0.01)
    if block != "OUTDOOR_UNIT":  # source uses spline entities sampled by the port
        assert len(prims) == ref_n


def test_blank_side_removes_one_arrow():
    full = supply_4way.build(0.3)
    three = supply_4way.build(0.3, blank_side_deg=180)
    arrows = lambda prims: [p for p in prims if p.layer == "SUPPLY_ARROWS"]
    assert len(arrows(full)) == 4 and len(arrows(three)) == 3
    assert min(q[0] for p in arrows(three) for q in p.pts) > -0.3


def test_dxf_roundtrip(tmp_path):
    from symbols.dxf_render import insert, write_block

    doc = ezdxf.new("R2010", setup=True)
    write_block(doc, "SUPPLY_DIFFUSER", supply_4way.build(0.3))
    insert(doc.modelspace(), "SUPPLY_DIFFUSER", 2.0, 3.0, 90)
    path = tmp_path / "t.dxf"
    doc.saveas(path)
    loaded = ezdxf.readfile(path)
    assert loaded.blocks.get("SUPPLY_DIFFUSER")
    assert len(loaded.modelspace().query('INSERT[name=="SUPPLY_DIFFUSER"]')) == 1


def test_qt_offscreen():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtWidgets import QApplication
    from symbols.qt_render import draw_return_symbol, draw_supply_symbol

    app = QApplication.instance() or QApplication([])
    assert app is not None
    img = QImage(300, 300, QImage.Format_ARGB32)
    img.fill(0xFF1E222A)
    painter = QPainter(img)
    assert draw_supply_symbol(painter, QPointF(90, 150), 200, 0.3, None, True)
    assert draw_supply_symbol(painter, QPointF(210, 150), 200, 0.3, 180, True)
    assert draw_supply_symbol(
        painter, QPointF(330, 150), 200, (0.30, 0.15), None, True,
        pattern="4-way", neck_half_m=(0.20, 0.10),
    )
    assert not draw_return_symbol(painter, QPointF(10, 10), 10, 0.3)
    painter.end()
    assert not img.isNull()


def test_parametric_supply_patterns_create_exact_directional_arrow_counts():
    for pattern, expected in (
        ("1-way", 1),
        ("2-way-opposed", 2),
        ("2-way-corner", 2),
        ("3-way", 3),
        ("4-way", 4),
    ):
        blank = 180 if pattern == "3-way" else None
        primitives = supply_4way.build(
            0.30, blank_side_deg=blank, pattern=pattern, direction_deg=45,
        )
        assert sum(p.layer == "SUPPLY_ARROWS" for p in primitives) == expected


def test_parametric_supply_pattern_requires_explicit_three_way_blank_side():
    import pytest

    with pytest.raises(ValueError, match="explicit blank-side"):
        supply_4way.build(0.30, pattern="3-way")


def test_parametric_dxf_block_names_reconstruct_pattern_and_direction():
    from symbols.block_catalog import symbol_primitives_for_block_name

    for code, expected in (("1W", 1), ("2O", 2), ("2C", 2), ("3W", 3), ("4W", 4)):
        name = f"SCDP_600_{code}_45_{180 if code == '3W' else 9999}"
        primitives = symbol_primitives_for_block_name(name)
        assert primitives is not None
        assert sum(p.layer == "SUPPLY_ARROWS" for p in primitives) == expected


def test_round_ccd_symbol_is_radial_and_reconstructable():
    from symbols import round_ccd
    from symbols.block_catalog import symbol_primitives_for_block_name

    primitives = round_ccd.build(0.30)
    assert sum(p.layer == "SUPPLY_ARROWS" for p in primitives) == 16
    assert sum(p.kind == "circle" for p in primitives) == 4
    restored = symbol_primitives_for_block_name("CCD360_600")
    assert restored is not None
    assert sum(p.layer == "SUPPLY_ARROWS" for p in restored) == 16
