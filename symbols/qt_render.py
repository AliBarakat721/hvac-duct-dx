"""Draw symbol primitives with QPainter in the 2D plan (cached QPainterPaths)."""
from __future__ import annotations

import math
from functools import lru_cache

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QPainterPath, QPen, QTransform

from . import damper, indoor_unit, return_4way, round_ccd, supply_4way
from .primitives import LAYER_COLORS, bbox as primitive_bbox

MIN_SYMBOL_PX = 14.0     # outer square smaller than this -> caller draws simple marker
MIN_ARROWS_PX = 28.0     # arrows hidden below this size (they would clutter)


def _build_paths(prims):
    """-> list[(layer, outline_path, fill_kind, fill_path)] in metres."""
    out = []
    for p in prims:
        path = QPainterPath()
        if p.kind == "circle":
            (cx, cy), r = p.pts[0], p.radius
            path.addEllipse(cx - r, cy - r, 2 * r, 2 * r)
        else:
            path.moveTo(*p.pts[0])
            for q in p.pts[1:]:
                path.lineTo(*q)
            if p.closed:
                path.closeSubpath()
        out.append((p.layer, path, p.fill))
    return out


@lru_cache(maxsize=512)
def _supply_paths(half_key, blank, arrows, pattern, direction_millideg):
    return _build_paths(supply_4way.build(
        half_key / 10000.0, blank, arrows,
        pattern=pattern, direction_deg=direction_millideg / 1000.0,
    ))


@lru_cache(maxsize=128)
def _round_supply_paths(radius_key, arrows, arrow_count):
    return _build_paths(round_ccd.build(
        radius_key / 10000.0, arrows=arrows, arrow_count=arrow_count,
    ))


def draw_round_supply_symbol(
    painter, center, px_per_m, radius_m, show_arrows=True, rotation_deg=0.0,
) -> bool:
    """Draw a radial 360-degree round CCD supply outlet."""
    outer_px = 2 * radius_m * px_per_m
    if outer_px < MIN_SYMBOL_PX:
        return False
    paths = _round_supply_paths(
        round(radius_m * 10000), _arrows_ok(show_arrows, outer_px), 8,
    )
    draw_paths(painter, paths, center, px_per_m, rotation_deg)
    return True


@lru_cache(maxsize=256)
def _return_paths(half_key, arrows):
    return _build_paths(return_4way.build(half_key / 10000.0, arrows))


@lru_cache(maxsize=64)
def _damper_paths(scale_key):
    prims = damper.build(scale_key / 10000.0)
    return _center_paths(_build_paths(prims), prims)


@lru_cache(maxsize=64)
def _indoor_unit_paths(scale_key):
    prims = indoor_unit.build(scale_key / 10000.0)
    return _center_paths(_build_paths(prims), prims)


def _center_paths(paths, prims):
    min_x, min_y, max_x, max_y = primitive_bbox(prims)
    dx, dy = -(min_x + max_x) / 2, -(min_y + max_y) / 2
    for _layer, path, _fill in paths:
        path.translate(dx, dy)
    return paths


def component_local_bounds(kind, scale=1.0):
    """Return centered local bounds (metres) for a placed component symbol."""
    if kind == "damper":
        bounds = primitive_bbox(damper.build(0.0025 * scale))
    elif kind == "indoor_unit":
        bounds = primitive_bbox(indoor_unit.build(0.005))
    else:
        raise ValueError(f"unknown component kind: {kind}")
    min_x, min_y, max_x, max_y = bounds
    cx, cy = (min_x + max_x) / 2, (min_y + max_y) / 2
    return min_x - cx, min_y - cy, max_x - cx, max_y - cy


def legacy_origin_offset(kind, scale=1.0):
    """Center offset from the legacy symbol origin, preserving old saved placement."""
    if kind == "damper":
        min_x, min_y, max_x, max_y = primitive_bbox(damper.build(0.0025 * scale))
    elif kind == "indoor_unit":
        min_x, min_y, max_x, max_y = primitive_bbox(indoor_unit.build(0.005))
    else:
        raise ValueError(f"unknown component kind: {kind}")
    return (min_x + max_x) / 2, (min_y + max_y) / 2


def draw_paths(painter, paths, center, px_per_m, rotation_deg=0.0):
    painter.save()
    painter.translate(center)
    painter.scale(px_per_m, -px_per_m)            # metres, y up
    if rotation_deg:
        painter.rotate(-rotation_deg)
    for layer, path, fill in paths:
        color = QColor(*LAYER_COLORS[layer])
        pen = QPen(color, 1.2)
        pen.setCosmetic(True)                      # constant 1.2 px lines
        painter.setPen(pen)
        if fill == "solid":
            painter.setBrush(QBrush(color))
        elif fill == "cross":
            painter.setBrush(QBrush(color, Qt.DiagCrossPattern))
        else:
            painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
    painter.restore()


def _arrows_ok(show_arrows, outer_px):
    return bool(show_arrows) and outer_px >= MIN_ARROWS_PX


def draw_supply_symbol(
    painter, center, px_per_m, half_m, blank_side_deg=None, show_arrows=True,
    pattern=None, direction_deg=0.0, rotation_deg=0.0,
    neck_half_m: tuple[float, float] | None = None,
) -> bool:
    """Draw a parametric SCD symbol; omitted pattern preserves legacy 3/4-way behavior."""
    if isinstance(half_m, (tuple, list)) and len(half_m) == 2:
        half_width_m, half_height_m = float(half_m[0]), float(half_m[1])
    else:
        half_width_m = half_height_m = float(half_m)
    if (
        not all(math.isfinite(value) and value > 0
                for value in (half_width_m, half_height_m))
    ):
        return False
    base_half_m = max(half_width_m, half_height_m)
    outer_px = 2 * base_half_m * px_per_m
    if outer_px < MIN_SYMBOL_PX:
        return False
    blank = None if blank_side_deg is None else int(round(blank_side_deg)) % 360
    direction_key = round(float(direction_deg) * 1000)
    paths = _supply_paths(
        round(base_half_m * 10000), blank, _arrows_ok(show_arrows, outer_px),
        pattern, direction_key,
    )
    if abs(half_width_m - half_height_m) > 1e-9:
        transform = QTransform()
        transform.scale(half_width_m / base_half_m, half_height_m / base_half_m)
        paths = [
            (layer, transform.map(path), fill)
            for layer, path, fill in paths
        ]
    if neck_half_m is not None:
        neck_half_width, neck_half_height = map(float, neck_half_m)
        if not all(math.isfinite(value) and value > 0
                   for value in (neck_half_width, neck_half_height)):
            return False
        if neck_half_width > half_width_m or neck_half_height > half_height_m:
            return False
        neck_path = QPainterPath()
        neck_path.moveTo(-neck_half_width, -neck_half_height)
        neck_path.lineTo(neck_half_width, -neck_half_height)
        neck_path.lineTo(neck_half_width, neck_half_height)
        neck_path.lineTo(-neck_half_width, neck_half_height)
        neck_path.closeSubpath()
        paths.append(("SUPPLY_DIFFUSER", neck_path, None))
    draw_paths(painter, paths, center, px_per_m, rotation_deg)
    return True


def draw_return_symbol(painter, center, px_per_m, half_m, show_arrows=True) -> bool:
    outer_px = 2 * half_m * px_per_m
    if outer_px < MIN_SYMBOL_PX:
        return False
    paths = _return_paths(round(half_m * 10000), _arrows_ok(show_arrows, outer_px))
    draw_paths(painter, paths, center, px_per_m)
    return True


def draw_damper_symbol(painter, center, px_per_m, scale=1.0,
                       rotation_deg=0.0) -> bool:
    """Draw centered damper; scale is relative to its standard CAD size."""
    if scale <= 0:
        return False
    paths = _damper_paths(round(0.0025 * scale * 10000))
    draw_paths(painter, paths, center, px_per_m, rotation_deg)
    return True


def draw_indoor_unit_symbol(painter, center, px_per_m,
                            rotation_deg=0.0) -> bool:
    """Draw centered unit at reference size; equipment selection can set size later."""
    paths = _indoor_unit_paths(round(0.005 * 10000))
    draw_paths(painter, paths, center, px_per_m, rotation_deg)
    return True
