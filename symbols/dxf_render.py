"""Write primitives as DXF BLOCKs (ezdxf) and INSERT them."""
from __future__ import annotations

import ezdxf

from .primitives import LAYER_COLORS


def ensure_layers(doc):
    for name, rgb in LAYER_COLORS.items():
        if name not in doc.layers:
            doc.layers.add(name, true_color=ezdxf.rgb2int(rgb))


def write_block(doc, name, prims):
    """Create block `name` (no-op if it already exists) and return it."""
    if name in doc.blocks:
        return doc.blocks.get(name)
    ensure_layers(doc)
    blk = doc.blocks.new(name=name)
    for p in prims:
        attr = {"layer": p.layer, "color": 256}
        if p.kind == "line":
            blk.add_line(p.pts[0], p.pts[1], dxfattribs=attr)
        elif p.kind == "circle":
            blk.add_circle(p.pts[0], p.radius, dxfattribs=attr)
            if p.fill:
                _hatch(blk, [(p.pts[0][0] - p.radius, p.pts[0][1]),
                             (p.pts[0][0] + p.radius, p.pts[0][1])], p.fill, attr, arc=True)
        else:
            blk.add_lwpolyline(list(p.pts), close=p.closed, dxfattribs=attr)
            if p.fill and p.closed:
                _hatch(blk, list(p.pts), p.fill, attr)
    return blk


def _hatch(blk, pts, fill, attr, arc=False):
    h = blk.add_hatch(dxfattribs=attr)
    if fill == "solid":
        h.set_solid_fill()
    else:
        h.set_pattern_fill("ANSI37", scale=0.06)
    if arc:
        h.paths.add_polyline_path([(*pts[0], 1), (*pts[1], 1)], is_closed=True)
    else:
        h.paths.add_polyline_path(pts, is_closed=True)


def insert(msp, name, x, y, rotation_deg=0.0):
    return msp.add_blockref(name, (x, y), dxfattribs={"rotation": rotation_deg})
