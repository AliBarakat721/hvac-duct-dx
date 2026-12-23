"""Export placed room geometry and HVAC symbol blocks to a metre-based DXF."""
from __future__ import annotations

import math
from collections.abc import Mapping
from pathlib import Path

import ezdxf

from room_geometry import RoomGeometry

from . import return_4way, round_ccd, supply_4way
from .dxf_render import insert, write_block
from . import damper, indoor_unit
from .primitives import centered

_METRES_TO_INCHES = 1.0 / 0.0254
DX_DAMPER = "DX_DAMPER"
DX_INDOOR_UNIT = "DX_INDOOR_UNIT"


def _room_data(room):
    if hasattr(room, "to_dict"):
        room = room.to_dict()
    if not isinstance(room, Mapping):
        raise TypeError("room must be a Room object or a room dictionary")
    return room


def _value(record, name, default=None):
    return record.get(name, default) if isinstance(record, Mapping) else getattr(record, name, default)


def _finite(value, label):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{label} must be finite")
    return result


def _openings_for_wall(openings, wall_index, wall_length):
    intervals = []
    records = []
    for opening in openings:
        index = int(_value(opening, "wall_index", -1))
        if index != wall_index:
            continue
        offset = _finite(_value(opening, "offset", 0), "opening offset")
        width = _finite(_value(opening, "width", 0), "opening width")
        kind = str(_value(opening, "kind", "OPENING")).upper()
        if width <= 0 or offset < 0 or offset + width > wall_length + 1e-8:
            raise ValueError(f"Opening {kind} does not fit on wall {wall_index + 1}")
        stop = min(wall_length, offset + width)
        intervals.append((offset, stop))
        records.append((kind, offset, stop))
    intervals.sort()
    merged = []
    for start, stop in intervals:
        if merged and start <= merged[-1][1] + 1e-8:
            merged[-1] = (merged[-1][0], max(merged[-1][1], stop))
        else:
            merged.append((start, stop))
    return merged, records


def _point_at(start, unit, distance):
    return start[0] + unit[0] * distance, start[1] + unit[1] * distance


def _write_walls_and_openings(msp, data, geometry):
    vertices = list(geometry.vertices)
    edge_count = len(vertices) if geometry.is_closed else max(0, len(vertices) - 1)
    openings = data.get("openings", []) or []
    if edge_count < 1:
        raise ValueError("room has no wall segments")
    for opening in openings:
        wall_index = int(_value(opening, "wall_index", -1))
        if not 0 <= wall_index < edge_count:
            raise ValueError(f"Opening references missing wall {wall_index + 1}")
    any_openings = bool(openings)
    if not any_openings:
        msp.add_lwpolyline(vertices, close=geometry.is_closed,
                           dxfattribs={"layer": "ROOM_WALLS"})
        return

    for wall_index in range(edge_count):
        start = vertices[wall_index]
        end = vertices[(wall_index + 1) % len(vertices)]
        dx, dy = end[0] - start[0], end[1] - start[1]
        wall_length = math.hypot(dx, dy)
        if wall_length <= 1e-9:
            continue
        unit = dx / wall_length, dy / wall_length
        gaps, records = _openings_for_wall(openings, wall_index, wall_length)
        cursor = 0.0
        for gap_start, gap_end in gaps:
            if gap_start - cursor > 1e-8:
                msp.add_lwpolyline(
                    [_point_at(start, unit, cursor), _point_at(start, unit, gap_start)],
                    dxfattribs={"layer": "ROOM_WALLS"})
            cursor = max(cursor, gap_end)
        if wall_length - cursor > 1e-8:
            msp.add_lwpolyline(
                [_point_at(start, unit, cursor), _point_at(start, unit, wall_length)],
                dxfattribs={"layer": "ROOM_WALLS"})

        normal = -unit[1], unit[0]
        for kind, gap_start, gap_end in records:
            for distance in (gap_start, gap_end):
                center = _point_at(start, unit, distance)
                half_tick = 0.07
                msp.add_line(
                    (center[0] - normal[0] * half_tick,
                     center[1] - normal[1] * half_tick),
                    (center[0] + normal[0] * half_tick,
                     center[1] + normal[1] * half_tick),
                    dxfattribs={"layer": "ROOM_OPENINGS"})
            label_point = _point_at(start, unit, (gap_start + gap_end) / 2)
            label_point = (label_point[0] + normal[0] * 0.12,
                           label_point[1] + normal[1] * 0.12)
            msp.add_text(kind, dxfattribs={
                "layer": "ROOM_OPENINGS", "height": 0.12,
                "insert": label_point,
            })


def _supply_block_name(diffuser, half_m):
    if isinstance(half_m, (tuple, list)) and len(half_m) == 2:
        half_width_m, half_height_m = float(half_m[0]), float(half_m[1])
    else:
        half_width_m = half_height_m = float(half_m)
    face_width_mm = max(1, round(2.0 * half_width_m * 1000))
    face_height_mm = max(1, round(2.0 * half_height_m * 1000))
    is_rectangular = face_width_mm != face_height_mm
    face_mm = max(face_width_mm, face_height_mm)
    neck_width = _value(diffuser, "neck_width_m")
    neck_height = _value(diffuser, "neck_height_m")
    neck_half_m = None
    neck_width_mm = neck_height_mm = None
    if neck_width is not None or neck_height is not None:
        neck_width_m = _finite(neck_width if neck_width is not None else neck_height, "diffuser neck width")
        neck_height_m = _finite(neck_height if neck_height is not None else neck_width, "diffuser neck height")
        neck_width_mm = max(1, round(neck_width_m * 1000))
        neck_height_mm = max(1, round(neck_height_m * 1000))
        if (
            neck_width_mm != face_width_mm
            or neck_height_mm != face_height_mm
        ):
            neck_half_m = (neck_width_m / 2.0, neck_height_m / 2.0)
    has_distinct_neck = neck_half_m is not None
    family_id = str(_value(diffuser, "family_id", "") or "").strip().lower()
    if family_id == "round_ccd_supply" or family_id.startswith("round_ccd_"):
        if is_rectangular:
            raise ValueError("Round CCD blocks require equal face width and height.")
        return f"CCD360_{face_mm}", round_ccd.build(half_width_m)
    pattern = str(_value(diffuser, "discharge_pattern", "") or "").lower()
    legacy_pattern = str(_value(diffuser, "pattern", "") or "").lower()
    blank = _value(diffuser, "blank_side_deg")
    direction = round(_finite(_value(diffuser, "direction_deg", 0.0), "diffuser direction")) % 360
    if not pattern or (
        pattern == "4-way" and legacy_pattern == "3-way" and blank is not None
    ):
        pattern = "3-way" if legacy_pattern == "3-way" and blank is not None else "4-way"
    blank_deg = None if blank is None else round(_finite(blank, "blank side angle")) % 360
    rotation = round(_finite(_value(diffuser, "rotation_deg", 0.0), "diffuser rotation")) % 360

    # Preserve the established block names for unchanged legacy 3/4-way files.
    if pattern == "3-way" and blank_deg is not None and direction == 0 and not is_rectangular and not has_distinct_neck:
        return f"SCD3_{face_mm}_{blank_deg}", supply_4way.build(half_m, blank_deg)
    if pattern == "4-way" and direction == 0 and not is_rectangular and not has_distinct_neck:
        return f"SCD4_{face_mm}", supply_4way.build(half_m)

    pattern_code = {
        "1-way": "1W", "2-way-opposed": "2O",
        "2-way-corner": "2C", "3-way": "3W", "4-way": "4W",
    }.get(pattern)
    if pattern_code is None:
        raise ValueError(f"Unsupported diffuser discharge pattern: {pattern!r}")
    blank_key = 9999 if blank_deg is None else blank_deg
    if is_rectangular:
        size_token = f"SCDPR_{face_width_mm}x{face_height_mm}"
    elif has_distinct_neck:
        size_token = f"SCDPN_{face_mm}"
    else:
        size_token = f"SCDP_{face_mm}"
    neck_token = (
        f"_N{neck_width_mm}x{neck_height_mm}"
        if has_distinct_neck else ""
    )
    name = f"{size_token}{neck_token}_{pattern_code}_{direction}_{blank_key}"
    primitives = supply_4way.build(
        (half_width_m, half_height_m), blank_side_deg=blank_deg,
        pattern=pattern, direction_deg=direction, neck_half_m=neck_half_m,
    )
    return name, primitives


def _return_block_name(return_item):
    size_in = _finite(_value(return_item, "size_in", 0) or 0, "return size")
    half_m = size_in * 0.0254 / 2.0 if size_in > 0 else 0.30
    face_mm = max(1, round(2.0 * half_m * 1000))
    return f"RETURN4_{face_mm}", return_4way.build(half_m)


def _component_insert(msp, name, primitives, x_m, y_m, rotation_deg):
    write_block(msp.doc, name, centered(primitives))
    insert(msp, name, x_m, y_m, rotation_deg)


def export_room_dxf(path: str | Path, room, *, face_half_extent_m: float | None = None,
                    overwrite: bool = False) -> Path:
    """Export room walls, openings, and placed HVAC symbol blocks.

    Room geometry, placement coordinates and block shapes use metres. If no face
    extent is supplied, supply diffusers use the documented 0.30 m fallback.
    """
    destination = Path(path)
    if destination.exists() and not overwrite:
        raise FileExistsError(
            f"Refusing to overwrite existing DXF file: {destination}. "
            "Pass overwrite=True after confirming with the user.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    data = _room_data(room)
    geometry = RoomGeometry.from_dict(dict(data))
    if not geometry.vertices:
        raise ValueError("room has no boundary geometry")
    if face_half_extent_m is None:
        default_half = 0.30
    else:
        default_half = _finite(face_half_extent_m, "diffuser face half extent")
        if default_half <= 0:
            raise ValueError("diffuser face half extent must be positive")

    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 6  # metres
    for layer in ("ROOM_WALLS", "ROOM_OPENINGS"):
        if layer not in doc.layers:
            doc.layers.add(layer)
    msp = doc.modelspace()
    _write_walls_and_openings(msp, data, geometry)

    for diffuser in data.get("diffusers", []) or []:
        face_width = _value(diffuser, "face_width_m")
        face_height = _value(diffuser, "face_height_m")
        if face_width is not None or face_height is not None:
            width = _finite(face_width if face_width is not None else face_height, "diffuser face width")
            height = _finite(face_height if face_height is not None else face_width, "diffuser face height")
            half_m = (width / 2.0, height / 2.0)
        else:
            half_extent = _finite(_value(diffuser, "face_half_extent_m", default_half),
                                  "diffuser face half extent")
            half_m = (half_extent, half_extent)
        if min(half_m) <= 0:
            half_m = (default_half, default_half)
        name, primitives = _supply_block_name(diffuser, half_m)
        write_block(doc, name, primitives)
        x = _finite(_value(diffuser, "x_m"), "diffuser x")
        y = _finite(_value(diffuser, "y_m"), "diffuser y")
        rotation = _finite(_value(diffuser, "rotation_deg", 0.0), "diffuser rotation")
        insert(msp, name, x, y, rotation)

    for return_item in data.get("returns", []) or []:
        name, primitives = _return_block_name(return_item)
        write_block(doc, name, primitives)
        x = _finite(_value(return_item, "x_m"), "return x")
        y = _finite(_value(return_item, "y_m"), "return y")
        insert(msp, name, x, y)

    for item in data.get("dampers", []) or []:
        scale = _finite(_value(item, "scale", 1.0), "damper scale")
        if scale <= 0 or scale > 10:
            raise ValueError("damper scale must be greater than 0 and at most 10")
        rotation = _finite(_value(item, "rotation_deg", 0.0),
                           "damper rotation")
        key = round(scale * 1000)
        name = DX_DAMPER if key == 1000 else f"DX_DAMPER_SCALE_{key}"
        primitives = damper.build(0.0025 * key / 1000.0)
        _component_insert(
            msp, name, primitives,
            _finite(_value(item, "x_m"), "damper x"),
            _finite(_value(item, "y_m"), "damper y"), rotation)

    for item in data.get("indoor_units", []) or []:
        rotation = _finite(_value(item, "rotation_deg", 0.0),
                           "indoor unit rotation")
        _component_insert(
            msp, DX_INDOOR_UNIT, indoor_unit.build(),
            _finite(_value(item, "x_m"), "indoor unit x"),
            _finite(_value(item, "y_m"), "indoor unit y"), rotation)

    doc.saveas(destination)
    return destination
