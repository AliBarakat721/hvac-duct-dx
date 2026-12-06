"""Name-based reconstruction for the size-specific HVAC symbol blocks we export."""
from __future__ import annotations

import re

from . import return_4way, supply_4way

_SUPPLY_4 = re.compile(r"^SCD4_(\d+)$")
_SUPPLY_3 = re.compile(r"^SCD3_(\d+)_(\d+)$")
_RETURN_4 = re.compile(r"^RETURN4_(\d+)$")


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
    return None
