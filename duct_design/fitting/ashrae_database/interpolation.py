"""Strict numeric parsing and interpolation for ASHRAE coefficient tables."""
from __future__ import annotations
import math
import re
import sqlite3
from typing import Any
from .models import AshraeEvaluationError

def _finite_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise AshraeEvaluationError(f"{label} must be a finite numeric value")
    return float(value)


def _interpolate_axis(samples: list[tuple[float, float]], x: float) -> float:
    samples = sorted(samples)
    if not samples:
        raise AshraeEvaluationError("Cannot interpolate an empty coefficient table")
    if len(samples) == 1:
        if not math.isclose(x, samples[0][0], rel_tol=1e-9, abs_tol=1e-9):
            raise AshraeEvaluationError("Requested value is outside a single-point table")
        return samples[0][1]
    if x < samples[0][0] or x > samples[-1][0]:
        raise AshraeEvaluationError(
            f"Requested table coordinate {x:g} is outside [{samples[0][0]:g}, {samples[-1][0]:g}]; extrapolation is disabled"
        )
    for (x0, y0), (x1, y1) in zip(samples, samples[1:]):
        if x0 <= x <= x1:
            if math.isclose(x0, x1):
                return y0
            ratio = (x - x0) / (x1 - x0)
            return y0 + ratio * (y1 - y0)
    return samples[-1][1]


def _bounds(samples: list[float], value: float) -> tuple[float, float]:
    axis = sorted(set(samples))
    if not axis:
        raise AshraeEvaluationError("Coefficient table has an empty coordinate axis")
    if len(axis) == 1:
        if not math.isclose(value, axis[0], rel_tol=1e-9, abs_tol=1e-9):
            raise AshraeEvaluationError("Requested value is outside a single-point table")
        return axis[0], axis[0]
    if value < axis[0] or value > axis[-1]:
        raise AshraeEvaluationError(
            f"Requested table coordinate {value:g} is outside [{axis[0]:g}, {axis[-1]:g}]; extrapolation is disabled"
        )
    for low, high in zip(axis, axis[1:]):
        if low <= value <= high:
            return low, high
    return axis[-1], axis[-1]


def _linear(v0: float, v1: float, x0: float, x1: float, x: float) -> float:
    if math.isclose(x0, x1):
        return v0
    return v0 + (x - x0) * (v1 - v0) / (x1 - x0)


def _parse_coordinate(raw: Any, imperial: bool) -> float:
    text = str(raw).strip()
    if "(" in text and ")" in text:
        text = text.split("(", 1)[0 if imperial else 1].split(")", 1)[0].strip()
    match = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)\s+(\d+)/(\d+)", text)
    if match:
        whole, numerator, denominator = map(float, match.groups())
        if denominator == 0:
            raise ValueError("zero denominator")
        return whole + math.copysign(numerator / denominator, whole if whole else 1)
    fraction = re.fullmatch(r"([+-]?\d+)/(\d+)", text)
    if fraction:
        numerator, denominator = map(float, fraction.groups())
        if denominator == 0:
            raise ValueError("zero denominator")
        return numerator / denominator
    return float(text)


def _interpolate_table(
    points: list[sqlite3.Row], x: float, y: float | None, z: float | None = None,
    *, imperial: bool = True,
) -> float:
    parsed: list[tuple[tuple[float, ...], float]] = []
    for row in points:
        try:
            coords = [_parse_coordinate(row["ColKey"], imperial)]
            if row["RowKey1"] is not None:
                coords.append(_parse_coordinate(row["RowKey1"], imperial))
            if row["RowKey2"] is not None:
                coords.append(_parse_coordinate(row["RowKey2"], imperial))
            parsed.append((tuple(coords), float(row["Value"])))
        except (TypeError, ValueError):
            continue
    if not parsed:
        scalar_values = [
            float(row["Value"]) for row in points
            if row["Value"] is not None
            and row["ColKey"] is None and row["RowKey1"] is None and row["RowKey2"] is None
        ]
        if len(scalar_values) == 1:
            return scalar_values[0]
        raise AshraeEvaluationError("Coefficient table has no numeric coordinates")
    dimensions = max(len(coords) for coords, _ in parsed)
    if any(len(coords) != dimensions for coords, _ in parsed):
        raise AshraeEvaluationError("Coefficient table has inconsistent coordinate dimensions")
    coordinate_keys = [coords for coords, _ in parsed]
    if len(set(coordinate_keys)) != len(coordinate_keys):
        raise AshraeEvaluationError("Coefficient table contains duplicate coordinate cells")
    axes = [sorted({coords[index] for coords, _ in parsed}) for index in range(dimensions)]
    expected_cells = math.prod(len(axis) for axis in axes)
    if expected_cells != len(parsed):
        raise AshraeEvaluationError(
            f"Coefficient table grid is incomplete: {len(parsed)} of {expected_cells} coordinate cells are stored"
        )
    requested = [x] + ([y] if dimensions >= 2 else []) + ([z] if dimensions >= 3 else [])
    if len(requested) != dimensions or any(v is None for v in requested):
        raise AshraeEvaluationError("The fcn() argument count does not match the table dimensions")
    if dimensions == 1:
        return _interpolate_axis([(c[0], v) for c, v in parsed], x)
    if dimensions == 2:
        axis = sorted({c[1] for c, _ in parsed})
        lo, hi = _bounds(axis, float(y))
        vlo = _interpolate_axis([(c[0], v) for c, v in parsed if c[1] == lo], x)
        vhi = _interpolate_axis([(c[0], v) for c, v in parsed if c[1] == hi], x)
        return _linear(vlo, vhi, lo, hi, float(y))
    if dimensions == 3:
        z_axis = sorted({c[2] for c, _ in parsed})
        zlo, zhi = _bounds(z_axis, float(z))
        def at_z(zv: float) -> float:
            subset = [(c, v) for c, v in parsed if c[2] == zv]
            y_axis = sorted({c[1] for c, _ in subset})
            ylo, yhi = _bounds(y_axis, float(y))
            vlo = _interpolate_axis([(c[0], v) for c, v in subset if c[1] == ylo], x)
            vhi = _interpolate_axis([(c[0], v) for c, v in subset if c[1] == yhi], x)
            return _linear(vlo, vhi, ylo, yhi, float(y))
        return _linear(at_z(zlo), at_z(zhi), zlo, zhi, float(z))
    raise AshraeEvaluationError(f"Unsupported {dimensions}-dimensional coefficient table")
