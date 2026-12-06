"""Name-based reconstruction for the size-specific HVAC symbol blocks we export."""
from __future__ import annotations

import re

from . import damper, indoor_unit, return_4way, supply_4way
from .primitives import centered

_SUPPLY_4 = re.compile(r"^SCD4_(\d+)$")
_SUPPLY_3 = re.compile(r"^SCD3_(\d+)_(\d+)$")
_RETURN_4 = re.compile(r"^RETURN4_(\d+)$")
_DAMPER_SCALE = re.compile(r"^DAMPER_SCALE_(\d+)$")
_DX_DAMPER_SCALE = re.compile(r"^DX_DAMPER_SCALE_(\d+)$")

# DX-prefixed names are canonical for files emitted by this application. The
# unprefixed aliases remain accepted for files exported by older releases.
DX_DAMPER = "DX_DAMPER"
DX_INDOOR_UNIT = "DX_INDOOR_UNIT"


def symbol_primitives_for_block_name(name: str):
    """Build known block geometry in metres; return ``None`` for unknown names."""
    normalized = str(name or "").upper()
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
