"""4-way return diffuser symbol.  Origin = centre.  half_m = half outer square."""
from __future__ import annotations

import math

from .primitives import line, poly

SQUARE_HALF = (53.5, 45.5, 37.0, 29.0, 19.0, 10.0)
TIP_S, HEAD_BASE_S = 98.0, 120.0
HEAD_HALF_W, SHAFT_HALF_W = 13.0, 5.5
SHAFT_1, TAIL = (120.0, 146.0), (172.0, 206.0)
BREAK = [(-19, 172), (2, 172), (-2, 146), (21, 146)]
REF_OUTER_HALF = 53.5


def _rot(t, s, angle_deg, k):
    a = math.radians(angle_deg)
    return ((t * math.cos(a) - s * math.sin(a)) * k,
            (t * math.sin(a) + s * math.cos(a)) * k)


def build(half_m: float, arrows: bool = True):
    k = half_m / REF_OUTER_HALF
    prims = []
    for h in SQUARE_HALF:
        h *= k
        prims.append(poly([(-h, -h), (h, -h), (h, h), (-h, h)], "RETURN_DIFFUSER"))
    ho, hi = SQUARE_HALF[0] * k, SQUARE_HALF[-1] * k
    for sx, sy in ((1, 1), (-1, 1), (-1, -1), (1, -1)):
        prims.append(line((sx * ho, sy * ho), (sx * hi, sy * hi), "RETURN_DIFFUSER"))
    prims.append(line((-hi, -hi), (hi, hi), "RETURN_DIFFUSER"))
    prims.append(line((-hi, hi), (hi, -hi), "RETURN_DIFFUSER"))
    if not arrows:
        return prims
    for angle in (0, 90, 180, 270):
        def solid(pts):
            prims.append(poly([_rot(t, s, angle, k) for t, s in pts],
                              "RETURN_ARROWS", fill="solid"))
        solid([(0, TIP_S), (HEAD_HALF_W, HEAD_BASE_S), (-HEAD_HALF_W, HEAD_BASE_S)])
        solid([(-SHAFT_HALF_W, SHAFT_1[0]), (SHAFT_HALF_W, SHAFT_1[0]),
               (SHAFT_HALF_W, SHAFT_1[1]), (-SHAFT_HALF_W, SHAFT_1[1])])
        solid([(-SHAFT_HALF_W, TAIL[0]), (SHAFT_HALF_W, TAIL[0]),
               (SHAFT_HALF_W, TAIL[1]), (-SHAFT_HALF_W, TAIL[1])])
        prims.append(poly([_rot(t, s, angle, k) for t, s in BREAK],
                          "RETURN_ARROWS", closed=False))
    return prims
