"""4-way supply diffuser (SCD) symbol.  Origin = diffuser centre.

build(half_m) : half_m = half of the OUTER square side (metres), i.e. the same
                value as diffuser_face_half_extent_m(spec).
blank_side_deg: world angle (0/90/180/270) of a blanked side -> that arrow is
                omitted (3-way pattern).  None = true 4-way.
"""
from __future__ import annotations

import math

from .primitives import line, poly

SQUARE_HALF = (54.0, 46.0, 37.5, 29.5, 19.5, 10.0)   # reference units
TAIL_S, HEAD_BASE_S, TIP_S = 72.0, 132.0, 153.0
SHAFT_HALF_W, HEAD_HALF_W = 5.0, 12.5
REF_OUTER_HALF = 54.0
ARROW_OUTWARD_FACTOR = TIP_S / REF_OUTER_HALF         # tip distance / half size


def _rot(t, s, angle_deg, k):
    a = math.radians(angle_deg)
    return ((t * math.cos(a) - s * math.sin(a)) * k,
            (t * math.sin(a) + s * math.cos(a)) * k)


def build(half_m: float, blank_side_deg: int | float | None = None,
          arrows: bool = True):
    k = half_m / REF_OUTER_HALF
    prims = []
    for h in SQUARE_HALF:
        h *= k
        prims.append(poly([(-h, -h), (h, -h), (h, h), (-h, h)], "SUPPLY_DIFFUSER"))
    ho, hi = SQUARE_HALF[0] * k, SQUARE_HALF[-1] * k
    for sx, sy in ((1, 1), (-1, 1), (-1, -1), (1, -1)):
        prims.append(line((sx * ho, sy * ho), (sx * hi, sy * hi), "SUPPLY_DIFFUSER"))
    prims.append(line((-hi, -hi), (hi, hi), "SUPPLY_DIFFUSER"))
    prims.append(line((-hi, hi), (hi, -hi), "SUPPLY_DIFFUSER"))
    if not arrows:
        return prims
    pts = [(-SHAFT_HALF_W, TAIL_S), (SHAFT_HALF_W, TAIL_S),
           (SHAFT_HALF_W, HEAD_BASE_S), (HEAD_HALF_W, HEAD_BASE_S),
           (0, TIP_S), (-HEAD_HALF_W, HEAD_BASE_S), (-SHAFT_HALF_W, HEAD_BASE_S)]
    for angle in (0, 90, 180, 270):
        # arrow rotated by `angle` points towards world angle angle + 90
        if blank_side_deg is not None and \
                round((angle + 90) % 360) == round(blank_side_deg % 360):
            continue
        prims.append(poly([_rot(t, s, angle, k) for t, s in pts],
                          "SUPPLY_ARROWS", fill="solid"))
    return prims
