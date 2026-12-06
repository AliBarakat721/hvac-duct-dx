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
    assert not draw_return_symbol(painter, QPointF(10, 10), 10, 0.3)
    painter.end()
    assert not img.isNull()
