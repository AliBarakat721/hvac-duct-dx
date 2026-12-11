"""Shared air-density value and unit validation for connected HVAC calculations.

The canonical engineering unit is kilograms per cubic metre (kg/m3). This
module owns the accepted input spellings so every calculation layer enforces
the same contract.
"""
from __future__ import annotations

import math


_DENSITY_UNIT_ALIASES = frozenset({
    "kg/m3",
    "kg/m^3",
    "kg/m³",
    "kg·m-3",
    "kgm-3",
})


def normalize_air_density_unit(unit: object) -> str:
    """Return the canonical density unit or reject an unsupported spelling."""
    if not isinstance(unit, str):
        raise ValueError("Air density unit must be a string expressed in kg/m3.")
    normalized = unit.strip().lower().replace(" ", "")
    if normalized not in _DENSITY_UNIT_ALIASES:
        raise ValueError(
            f"Air density unit must be kg/m3; received {unit!r}."
        )
    return "kg/m3"


def validate_air_density(value: object, unit: object = "kg/m3") -> float:
    """Validate a finite positive density and return it as a float in kg/m3."""
    normalize_air_density_unit(unit)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Air density must be a finite positive number in kg/m3.")
    try:
        numeric_value = float(value)
    except (OverflowError, TypeError, ValueError) as exc:
        raise ValueError(
            "Air density must be a finite positive number in kg/m3."
        ) from exc
    if not math.isfinite(numeric_value) or numeric_value <= 0:
        raise ValueError("Air density must be a finite positive number in kg/m3.")
    return numeric_value
