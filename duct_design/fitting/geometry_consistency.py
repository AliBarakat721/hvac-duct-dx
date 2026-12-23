"""Fail-closed equivalence checks between ASHRAE inputs and network geometry."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping

from .models import FittingGeometry


class GeometryConsistencyError(ValueError):
    """An equation input cannot be proven equivalent to network geometry."""


@dataclass(frozen=True)
class GeometryBinding:
    """Explicit source-variable to canonical geometry-field binding.

    source_unit is the unit recorded by the source evaluation. Geometry fields
    use inches for dimensions and degrees for angles.
    """

    variable: str
    geometry_field: str
    source_unit: str


@dataclass(frozen=True)
class GeometryConsistencyResult:
    checked_variables: tuple[str, ...]
    normalized_values: tuple[tuple[str, float], ...]


# Convert source input values into the canonical units used by FittingGeometry.
_UNIT_FACTORS: dict[tuple[str, str], float] = {
    ("in", "in"): 1.0, ('"', "in"): 1.0,
    ("mm", "in"): 1.0 / 25.4,
    ("cm", "in"): 1.0 / 2.54,
    ("m", "in"): 1.0 / 0.0254,
    ("ft", "in"): 12.0,
    ("deg", "deg"): 1.0, ("degree", "deg"): 1.0,
    ("degrees", "deg"): 1.0,
}


def _normalize_unit(value: str) -> str:
    normalized = str(value).strip().lower().replace(" ", "")
    while normalized.startswith("(") and normalized.endswith(")") and len(normalized) > 2:
        normalized = normalized[1:-1]
    aliases = {
        "inch": "in", "inches": "in", "in.": "in",
        "millimeter": "mm", "millimeters": "mm", "mm.": "mm",
        "centimeter": "cm", "centimeters": "cm",
        "meter": "m", "meters": "m",
        "foot": "ft", "feet": "ft",
        "degree": "deg", "degrees": "deg", "°": "deg",
    }
    return aliases.get(normalized, normalized)


_GEOMETRY_UNITS = {
    "inlet_width_in": "in", "inlet_height_in": "in",
    "outlet_width_in": "in", "outlet_height_in": "in",
    "inlet_diameter_in": "in", "outlet_diameter_in": "in",
    "branch_width_in": "in", "branch_height_in": "in",
    "branch_diameter_in": "in", "radius_in": "in",
    "transition_length_in": "in", "angle_deg": "deg",
}


def validate_geometry_consistency(
    evaluation_inputs: Mapping[str, float],
    evaluation_input_units: Mapping[str, str | None],
    geometry: FittingGeometry,
    bindings: tuple[GeometryBinding, ...] | list[GeometryBinding],
    *,
    relative_tolerance: float = 1e-6,
    absolute_tolerance: float = 1e-6,
) -> GeometryConsistencyResult:
    """Require a complete, explicit, unit-safe and numerically matching binding.

    Missing bindings, unknown fields, unsupported units, non-finite values,
    duplicate variable bindings, or mismatches are rejected. No variable-name
    heuristics or user confirmation can substitute for a binding.
    """
    if not evaluation_inputs:
        raise GeometryConsistencyError("ASHRAE evaluation has no inputs to bind.")
    if not math.isfinite(relative_tolerance) or relative_tolerance < 0:
        raise GeometryConsistencyError("Relative tolerance must be finite and non-negative.")
    if not math.isfinite(absolute_tolerance) or absolute_tolerance < 0:
        raise GeometryConsistencyError("Absolute tolerance must be finite and non-negative.")

    by_variable: dict[str, GeometryBinding] = {}
    for binding in bindings:
        if not isinstance(binding, GeometryBinding):
            raise GeometryConsistencyError("Every geometry binding must be an explicit GeometryBinding.")
        if not binding.variable or binding.variable in by_variable:
            raise GeometryConsistencyError("Geometry bindings contain an empty or duplicate equation variable.")
        if binding.geometry_field != "__non_geometry__" and binding.geometry_field not in _GEOMETRY_UNITS:
            raise GeometryConsistencyError(
                f"Unsupported network geometry field: {binding.geometry_field!r}."
            )
        by_variable[binding.variable] = binding

    missing = sorted(set(evaluation_inputs) - set(by_variable))
    extra = sorted(set(by_variable) - set(evaluation_inputs))
    if missing or extra:
        details = []
        if missing:
            details.append("unbound equation inputs: " + ", ".join(missing))
        if extra:
            details.append("bindings for absent equation inputs: " + ", ".join(extra))
        raise GeometryConsistencyError("; ".join(details))

    normalized: list[tuple[str, float]] = []
    for variable, raw_value in evaluation_inputs.items():
        if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)) or not math.isfinite(raw_value):
            raise GeometryConsistencyError(f"Equation input {variable!r} is not a finite number.")
        binding = by_variable[variable]
        source_unit = (evaluation_input_units or {}).get(variable)
        if source_unit is None or _normalize_unit(str(source_unit)) != _normalize_unit(binding.source_unit):
            raise GeometryConsistencyError(
                f"Source unit for {variable!r} is missing or differs from its declared binding."
            )
        if binding.geometry_field == "__non_geometry__":
            # Derived/operating inputs are explicitly classified but are not
            # claimed to have passed a geometry comparison.
            continue
        expected_unit = _GEOMETRY_UNITS[binding.geometry_field]
        factor = _UNIT_FACTORS.get((_normalize_unit(binding.source_unit), expected_unit))
        if factor is None:
            raise GeometryConsistencyError(
                f"Unsupported unit conversion for {variable!r}: "
                f"{binding.source_unit!r} to {expected_unit!r}."
            )
        actual = getattr(geometry, binding.geometry_field)
        if actual is None or isinstance(actual, bool) or not isinstance(actual, (int, float)) or not math.isfinite(actual):
            raise GeometryConsistencyError(
                f"Network geometry field {binding.geometry_field!r} is missing or invalid."
            )
        converted = float(raw_value) * factor
        if not math.isclose(converted, float(actual), rel_tol=relative_tolerance, abs_tol=absolute_tolerance):
            raise GeometryConsistencyError(
                f"Geometry mismatch for {variable!r} -> {binding.geometry_field}: "
                f"source={converted:g} {expected_unit}, network={actual:g} {expected_unit}."
            )
        normalized.append((variable, converted))

    return GeometryConsistencyResult(
        checked_variables=tuple(sorted(evaluation_inputs)),
        normalized_values=tuple(sorted(normalized)),
    )
