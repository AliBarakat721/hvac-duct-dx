"""Name-based reconstruction for the size-specific HVAC symbol blocks we export."""
from __future__ import annotations

import re

from . import damper, indoor_unit, return_4way, round_ccd, supply_4way
from .primitives import centered

_SUPPLY_4 = re.compile(r"^SCD4_(\d+)$")
_SUPPLY_3 = re.compile(r"^SCD3_(\d+)_(\d+)$")
_SUPPLY_PARAM = re.compile(r"^SCDP_(\d+)_(1W|2O|2C|3W|4W)_(\d+)_(\d+)$")
_SUPPLY_RECT_PARAM = re.compile(
    r"^SCDPR_(\d+)X(\d+)(?:_N(\d+)X(\d+))?_(1W|2O|2C|3W|4W)_(\d+)_(\d+)$"
)
_SUPPLY_NECK_PARAM = re.compile(
    r"^SCDPN_(\d+)_N(\d+)X(\d+)_(1W|2O|2C|3W|4W)_(\d+)_(\d+)$"
)
_RETURN_4 = re.compile(r"^RETURN4_(\d+)$")
_ROUND_CCD = re.compile(r"^CCD360_(\d+)$")
_DAMPER_SCALE = re.compile(r"^DAMPER_SCALE_(\d+)$")
_DX_DAMPER_SCALE = re.compile(r"^DX_DAMPER_SCALE_(\d+)$")

# DX-prefixed names are canonical for files emitted by this application. The
# unprefixed aliases remain accepted for files exported by older releases.
DX_DAMPER = "DX_DAMPER"
DX_INDOOR_UNIT = "DX_INDOOR_UNIT"


def symbol_primitives_for_block_name(name: str):
    """Build known block geometry in metres; return ``None`` for unknown names."""
    normalized = str(name or "").upper()
    match = _SUPPLY_RECT_PARAM.fullmatch(normalized)
    if match:
        width_mm, height_mm = int(match.group(1)), int(match.group(2))
        neck_width_mm = int(match.group(3)) if match.group(3) else None
        neck_height_mm = int(match.group(4)) if match.group(4) else None
        code = match.group(5)
        direction_deg = int(match.group(6))
        blank_raw = int(match.group(7))
        if not (1 <= width_mm <= 5000 and 1 <= height_mm <= 5000
                and 0 <= direction_deg <= 359):
            return None
        pattern = {
            "1W": "1-way", "2O": "2-way-opposed",
            "2C": "2-way-corner", "3W": "3-way", "4W": "4-way",
        }[code]
        blank = None if blank_raw == 9999 else blank_raw
        if blank is not None and not 0 <= blank <= 359:
            return None
        neck_half = (
            (neck_width_mm / 2000.0, neck_height_mm / 2000.0)
            if neck_width_mm and neck_height_mm else None
        )
        try:
            return supply_4way.build(
                (width_mm / 2000.0, height_mm / 2000.0),
                blank_side_deg=blank, pattern=pattern,
                direction_deg=direction_deg, neck_half_m=neck_half,
            )
        except ValueError:
            return None

    match = _SUPPLY_NECK_PARAM.fullmatch(normalized)
    if match:
        face_mm = int(match.group(1))
        neck_width_mm, neck_height_mm = int(match.group(2)), int(match.group(3))
        code = match.group(4)
        direction_deg = int(match.group(5))
        blank_raw = int(match.group(6))
        if not (1 <= face_mm <= 5000 and 1 <= neck_width_mm <= 5000
                and 1 <= neck_height_mm <= 5000 and 0 <= direction_deg <= 359):
            return None
        pattern = {
            "1W": "1-way", "2O": "2-way-opposed",
            "2C": "2-way-corner", "3W": "3-way", "4W": "4-way",
        }[code]
        blank = None if blank_raw == 9999 else blank_raw
        if blank is not None and not 0 <= blank <= 359:
            return None
        try:
            return supply_4way.build(
                face_mm / 2000.0, blank_side_deg=blank,
                pattern=pattern, direction_deg=direction_deg,
                neck_half_m=(neck_width_mm / 2000.0, neck_height_mm / 2000.0),
            )
        except ValueError:
            return None

    match = _SUPPLY_PARAM.fullmatch(normalized)
    if match:
        face_mm = int(match.group(1))
        code = match.group(2)
        direction_deg = int(match.group(3))
        blank_raw = int(match.group(4))
        if not 1 <= face_mm <= 5000 or not 0 <= direction_deg <= 359:
            return None
        half_m = face_mm / 2000.0
        pattern = {
            "1W": "1-way", "2O": "2-way-opposed",
            "2C": "2-way-corner", "3W": "3-way", "4W": "4-way",
        }[code]
        blank = None if blank_raw == 9999 else blank_raw
        if blank is not None and not 0 <= blank <= 359:
            return None
        try:
            return supply_4way.build(
                half_m, blank_side_deg=blank, pattern=pattern,
                direction_deg=direction_deg,
            )
        except ValueError:
            return None
    match = _SUPPLY_4.fullmatch(normalized)
    if match:
        face_mm = int(match.group(1))
        if not 1 <= face_mm <= 5000:
            return None
        half_m = face_mm / 2000.0
        return supply_4way.build(half_m)
    match = _SUPPLY_3.fullmatch(normalized)
    if match:
        face_mm = int(match.group(1))
        blank_side_deg = int(match.group(2))
        if not 1 <= face_mm <= 5000 or not 0 <= blank_side_deg <= 359:
            return None
        half_m = face_mm / 2000.0
        return supply_4way.build(half_m, blank_side_deg=blank_side_deg)
    match = _ROUND_CCD.fullmatch(normalized)
    if match:
        face_mm = int(match.group(1))
        if not 1 <= face_mm <= 5000:
            return None
        return round_ccd.build(face_mm / 2000.0)
    match = _RETURN_4.fullmatch(normalized)
    if match:
        face_mm = int(match.group(1))
        if not 1 <= face_mm <= 5000:
            return None
        half_m = face_mm / 2000.0
        return return_4way.build(half_m)
    if normalized in {"DAMPER", DX_DAMPER}:
        return centered(damper.build())
    if normalized in {"INDOOR_UNIT", DX_INDOOR_UNIT}:
        return centered(indoor_unit.build())
    match = (_DAMPER_SCALE.fullmatch(normalized)
             or _DX_DAMPER_SCALE.fullmatch(normalized))
    if match:
        scale_key = int(match.group(1))
        if not 1 <= scale_key <= 10000:
            return None
        return centered(damper.build(0.0025 * scale_key / 1000.0))
    return None
