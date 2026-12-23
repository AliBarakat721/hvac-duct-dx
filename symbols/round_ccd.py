"""Parametric radial 360-degree round ceiling diffuser supply symbol."""
from __future__ import annotations

import math

from .primitives import circle, line, poly


def build(radius_m: float, arrows: bool = True, arrow_count: int = 8):
    radius = float(radius_m)
    if not math.isfinite(radius) or radius <= 0:
        raise ValueError("round diffuser radius must be finite and positive")
    if isinstance(arrow_count, bool) or int(arrow_count) < 4 or int(arrow_count) > 32:
        raise ValueError("radial arrow_count must be between 4 and 32")
    primitives = [
        circle((0.0, 0.0), radius, "SUPPLY_DIFFUSER"),
        circle((0.0, 0.0), radius * 0.82, "SUPPLY_DIFFUSER"),
        circle((0.0, 0.0), radius * 0.58, "SUPPLY_DIFFUSER"),
        circle((0.0, 0.0), radius * 0.24, "SUPPLY_DIFFUSER"),
    ]
    if not arrows:
        return primitives
    # Radial arrows are drawn just inside the face boundary and point outwards.
    for index in range(int(arrow_count)):
        angle = 2.0 * math.pi * index / int(arrow_count)
        ux, uy = math.cos(angle), math.sin(angle)
        tx, ty = -uy, ux
        tail = radius * 0.46
        base = radius * 0.70
        tip = radius * 0.91
        half_shaft = radius * 0.035
        half_head = radius * 0.10
        primitives.append(line(
            (ux * tail, uy * tail), (ux * base, uy * base), "SUPPLY_ARROWS"
        ))
        primitives.append(poly([
            (ux * base + tx * half_head, uy * base + ty * half_head),
            (ux * base - tx * half_head, uy * base - ty * half_head),
            (ux * tip, uy * tip),
        ], "SUPPLY_ARROWS", fill="solid"))
    return primitives
