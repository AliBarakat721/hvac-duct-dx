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


def build(
    half_m: float,
    blank_side_deg: int | float | None = None,
    arrows: bool = True,
    *,
    pattern: str | None = None,
    direction_deg: float = 0.0,
):
    """Build a parametric square supply symbol.

    pattern accepts 1-way, 2-way-opposed, 2-way-corner, 3-way, or 4-way.
    direction_deg is the local discharge direction for one/two-way patterns.
    The legacy blank-side argument remains supported for existing 3-way blocks.
    """
    resolved_pattern = str(pattern or ("3-way" if blank_side_deg is not None else "4-way")).lower()
    aliases = {"1": "1-way", "2": "2-way-opposed", "3": "3-way", "4": "4-way"}
    resolved_pattern = aliases.get(resolved_pattern, resolved_pattern)
    if resolved_pattern not in {"1-way", "2-way-opposed", "2-way-corner", "3-way", "4-way"}:
        raise ValueError(f"unsupported square supply discharge pattern: {resolved_pattern!r}")
    if not math.isfinite(float(direction_deg)):
        raise ValueError("direction_deg must be finite")
    if blank_side_deg is not None and resolved_pattern != "3-way":
        raise ValueError("blank_side_deg is only valid for a 3-way discharge pattern")
    if resolved_pattern == "3-way" and blank_side_deg is None:
        raise ValueError("3-way discharge requires an explicit blank-side direction")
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
    base_directions = (0, 90, 180, 270)
    if resolved_pattern == "4-way":
        directions = base_directions
    elif resolved_pattern == "3-way":
        blank = None if blank_side_deg is None else round(float(blank_side_deg)) % 360
        directions = tuple(
            angle for angle in base_directions
            if blank is None or angle != blank
        )
    elif resolved_pattern == "2-way-opposed":
        directions = (float(direction_deg) % 360, (float(direction_deg) + 180) % 360)
    elif resolved_pattern == "2-way-corner":
        directions = (float(direction_deg) % 360, (float(direction_deg) + 90) % 360)
    else:
        directions = (float(direction_deg) % 360,)
    for direction in directions:
        # Existing arrow geometry points at angle + 90 degrees.
        angle = direction - 90
        prims.append(poly([_rot(t, s, angle, k) for t, s in pts],
                          "SUPPLY_ARROWS", fill="solid"))
    return prims
