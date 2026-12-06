"""Backend-neutral drawing primitives (all coordinates in METERS, y up).

Every symbol module returns a list[Prim].  qt_render.py draws them in the 2D
plan and dxf_render.py writes them as DXF BLOCKs, so the shape is defined once.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

# layer -> RGB (same colours as the original block scripts)
LAYER_COLORS: dict[str, tuple[int, int, int]] = {
    "SUPPLY_DIFFUSER": (255, 255, 0),
    "SUPPLY_ARROWS": (0, 255, 0),
    "RETURN_DIFFUSER": (255, 176, 176),
    "RETURN_ARROWS": (255, 176, 176),
    "DAMPER": (0, 255, 255),
    "UNIT_BODY": (255, 0, 0),
    "UNIT_COIL": (255, 255, 0),
    "UNIT_COIL_FRAME": (0, 0, 255),
    "UNIT_AIRFLOW": (255, 0, 0),
}


@dataclass(frozen=True)
class Prim:
    kind: str                       # "poly" | "line" | "circle"
    pts: tuple                      # ((x, y), ...) ; circle -> (centre,)
    layer: str
    closed: bool = False
    fill: str | None = None         # None | "solid" | "cross"
    radius: float = 0.0             # circle only


def poly(pts, layer, closed=True, fill=None):
    return Prim("poly", tuple(map(tuple, pts)), layer, closed, fill)


def line(a, b, layer):
    return Prim("line", (tuple(a), tuple(b)), layer)


def circle(c, r, layer, fill=None):
    return Prim("circle", (tuple(c),), layer, False, fill, r)


def bbox(prims):
    xs, ys = [], []
    for p in prims:
        if p.kind == "circle":
            (cx, cy), r = p.pts[0], p.radius
            xs += [cx - r, cx + r]
            ys += [cy - r, cy + r]
        else:
            xs += [q[0] for q in p.pts]
            ys += [q[1] for q in p.pts]
    return min(xs), min(ys), max(xs), max(ys)


def centered(prims):
    """Return primitives translated so their overall geometric bbox is centered at 0,0."""
    prims = list(prims)
    min_x, min_y, max_x, max_y = bbox(prims)
    cx, cy = (min_x + max_x) / 2, (min_y + max_y) / 2
    return [replace(
        prim, pts=tuple((x - cx, y - cy) for x, y in prim.pts))
        for prim in prims]


def catmull_rom(pts, per_seg=8):
    """Smooth curve through fit points (replaces DXF splines)."""
    P = [pts[0], *pts, pts[-1]]
    out = [tuple(pts[0])]
    for i in range(1, len(P) - 2):
        p0, p1, p2, p3 = P[i - 1], P[i], P[i + 1], P[i + 2]
        for k in range(1, per_seg + 1):
            t = k / per_seg
            t2, t3 = t * t, t * t * t
            out.append(tuple(
                0.5 * ((2 * p1[j]) + (-p0[j] + p2[j]) * t
                       + (2 * p0[j] - 5 * p1[j] + 4 * p2[j] - p3[j]) * t2
                       + (-p0[j] + 3 * p1[j] - 3 * p2[j] + p3[j]) * t3)
                for j in (0, 1)))
    return out
