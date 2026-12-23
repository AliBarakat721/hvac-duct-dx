"""Parametric square/rectangular supply diffuser (SCD) symbol. Origin = centre.

build(half_m) : scalar half-size or (half-width, half-height), metres.
neck_half_m   : optional independent neck half-width/half-height in metres.
blank_side_deg: world angle (0/90/180/270) of a blanked side -> that arrow is
                omitted (3-way pattern).  None = true 4-way.
"""
from __future__ import annotations

import math
from dataclasses import replace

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


def _scale_primitives(primitives, scale_x: float, scale_y: float):
    if abs(scale_x - 1.0) < 1e-9 and abs(scale_y - 1.0) < 1e-9:
        return primitives
    return [
        replace(
            primitive,
            pts=tuple((x * scale_x, y * scale_y) for x, y in primitive.pts),
            radius=primitive.radius * max(scale_x, scale_y),
        )
        for primitive in primitives
    ]


def build(
    half_m: float | tuple[float, float],
    blank_side_deg: int | float | None = None,
    arrows: bool = True,
    *,
    pattern: str | None = None,
    direction_deg: float = 0.0,
    neck_half_m: tuple[float, float] | None = None,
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
    if isinstance(half_m, (tuple, list)) and len(half_m) == 2:
        half_width_m, half_height_m = float(half_m[0]), float(half_m[1])
    else:
        half_width_m = half_height_m = float(half_m)
    if not all(math.isfinite(value) and value > 0 for value in (half_width_m, half_height_m)):
        raise ValueError("diffuser half-width and half-height must be finite and positive")
    base_half_m = max(half_width_m, half_height_m)
    scale_x, scale_y = half_width_m / base_half_m, half_height_m / base_half_m
    k = base_half_m / REF_OUTER_HALF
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
        scaled = _scale_primitives(prims, scale_x, scale_y)
        if neck_half_m is not None:
            neck_half_width, neck_half_height = map(float, neck_half_m)
            if not all(math.isfinite(value) and value > 0 for value in (neck_half_width, neck_half_height)):
                raise ValueError("neck half-width and half-height must be finite and positive")
            if neck_half_width > half_width_m or neck_half_height > half_height_m:
                raise ValueError("neck dimensions cannot exceed diffuser face dimensions")
            scaled.append(poly([
                (-neck_half_width, -neck_half_height),
                (neck_half_width, -neck_half_height),
                (neck_half_width, neck_half_height),
                (-neck_half_width, neck_half_height),
            ], "SUPPLY_DIFFUSER"))
        return scaled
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
    scaled = _scale_primitives(prims, scale_x, scale_y)
    if neck_half_m is not None:
        neck_half_width, neck_half_height = map(float, neck_half_m)
        if not all(math.isfinite(value) and value > 0 for value in (neck_half_width, neck_half_height)):
            raise ValueError("neck half-width and half-height must be finite and positive")
        if neck_half_width > half_width_m or neck_half_height > half_height_m:
            raise ValueError("neck dimensions cannot exceed diffuser face dimensions")
        scaled.append(poly([
            (-neck_half_width, -neck_half_height),
            (neck_half_width, -neck_half_height),
            (neck_half_width, neck_half_height),
            (-neck_half_width, neck_half_height),
        ], "SUPPLY_DIFFUSER"))
    return scaled
