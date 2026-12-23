"""ADPI calculation from measured or validated occupied-zone air samples.

Current ADPI criteria: 2023 ASHRAE Handbook—HVAC Applications, Chapter 58.
Cooling effective-draft-temperature relationship cross-checked against
2015 Chapter 57, Equation (2); the 2015 comfort limits are not used.

This module deliberately does not infer air temperature or velocity from
diffuser count, T50, Kc3, or idealized geometric throw envelopes.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from collections.abc import Iterable


class ADPIError(ValueError):
    """Invalid occupied-zone measurement or simulation sample."""


@dataclass(frozen=True)
class OccupiedZonePoint:
    """A traceable occupied-zone sample from measurement or a validated model."""

    point_id: str
    x_m: float
    y_m: float
    z_m: float
    local_temperature_c: float
    local_velocity_m_s: float


@dataclass(frozen=True)
class ADPIResult:
    adpi_percent: float
    comfortable_points: int
    total_points: int
    target_percent: float
    application: str
    status: str
    effective_draft_temperatures_c: tuple[float, ...]
    sample_point_ids: tuple[str, ...]
    reference: str = (
        "2023 ASHRAE Handbook—HVAC Applications, Chapter 58, ADPI criteria; "
        "cooling equation cross-checked with 2015 Chapter 57, Equation (2)"
    )


def effective_draft_temperature_c(
    *,
    local_temperature_c: float,
    control_temperature_c: float,
    local_velocity_m_s: float,
) -> float:
    """Calculate ted = (tx - tc) - 7.73 * (Vx - 0.15), in °C."""
    values = {
        "local_temperature_c": local_temperature_c,
        "control_temperature_c": control_temperature_c,
        "local_velocity_m_s": local_velocity_m_s,
    }
    normalized: dict[str, float] = {}
    for name, value in values.items():
        if isinstance(value, bool):
            raise ADPIError(f"{name} must be a finite number")
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ADPIError(f"{name} must be numeric") from exc
        if not math.isfinite(number):
            raise ADPIError(f"{name} must be finite")
        normalized[name] = number
    if normalized["local_velocity_m_s"] < 0:
        raise ADPIError("local_velocity_m_s cannot be negative")
    return (
        normalized["local_temperature_c"]
        - normalized["control_temperature_c"]
        - 7.73 * (normalized["local_velocity_m_s"] - 0.15)
    )


def calculate_adpi(
    points: Iterable[OccupiedZonePoint],
    *,
    control_temperature_c: float,
    application: str,
    target_percent: float = 80.0,
) -> ADPIResult:
    """Calculate ADPI from a complete set of occupied-zone samples.

    A point is counted as comfortable when -1.7 < ted < +1.1 K and
    local air velocity is strictly below 0.36 m/s. The supplied points must
    represent the intended occupied-zone sampling grid; this function does
    not generate samples or establish that a CFD model is valid.
    """
    if application != "mixed_air_cooling":
        raise ADPIError(
            "ADPI is implemented here only for mixed-air cooling applications"
        )
    if isinstance(target_percent, bool):
        raise ADPIError("target_percent must be between 0 and 100")
    try:
        target = float(target_percent)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ADPIError("target_percent must be numeric") from exc
    if not math.isfinite(target) or not 0.0 <= target <= 100.0:
        raise ADPIError("target_percent must be finite and between 0 and 100")

    try:
        samples = tuple(points)
    except TypeError as exc:
        raise ADPIError("points must be an iterable of OccupiedZonePoint values") from exc
    if not samples:
        raise ADPIError("at least one occupied-zone sample is required")

    draft_temperatures: list[float] = []
    point_ids: list[str] = []
    comfortable = 0
    for index, point in enumerate(samples):
        if not isinstance(point, OccupiedZonePoint):
            raise ADPIError(
                f"point {index + 1} must be an OccupiedZonePoint; "
                "unstructured or partial samples are not accepted"
            )
        point_id = point.point_id
        if not isinstance(point_id, str) or not point_id.strip():
            raise ADPIError(f"point {index + 1} must have a non-empty point_id")
        if point_id in point_ids:
            raise ADPIError(f"duplicate occupied-zone point_id: {point_id}")
        point_ids.append(point_id)
        for coordinate_name in ("x_m", "y_m", "z_m"):
            coordinate = getattr(point, coordinate_name)
            if isinstance(coordinate, bool):
                raise ADPIError(f"point {point_id} {coordinate_name} must be finite")
            try:
                coordinate = float(coordinate)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ADPIError(f"point {point_id} {coordinate_name} must be numeric") from exc
            if not math.isfinite(coordinate):
                raise ADPIError(f"point {point_id} {coordinate_name} must be finite")
        velocity = point.local_velocity_m_s
        if isinstance(velocity, bool):
            raise ADPIError(f"point {index + 1} velocity must be finite")
        try:
            velocity = float(velocity)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ADPIError(f"point {index + 1} velocity must be numeric") from exc
        if not math.isfinite(velocity) or velocity < 0:
            raise ADPIError(f"point {index + 1} velocity must be finite and non-negative")
        ted = effective_draft_temperature_c(
            local_temperature_c=point.local_temperature_c,
            control_temperature_c=control_temperature_c,
            local_velocity_m_s=velocity,
        )
        draft_temperatures.append(ted)
        if -1.7 < ted < 1.1 and velocity < 0.36:
            comfortable += 1

    percentage = comfortable / len(samples) * 100.0
    return ADPIResult(
        adpi_percent=percentage,
        comfortable_points=comfortable,
        total_points=len(samples),
        target_percent=target,
        application=application,
        status="meets_target" if percentage >= target else "below_target",
        effective_draft_temperatures_c=tuple(draft_temperatures),
        sample_point_ids=tuple(point_ids),
    )


def uncalculated_air_distribution_assessment() -> dict[str, str]:
    """Explicit status for data that the current room workflow does not calculate."""
    return {
        "coverage_status": "not_calculated",
        "geometric_coverage_status": "not_calculated",
        "occupied_zone_velocity_status": "not_calculated",
        "vertical_temperature_gradient_status": "not_calculated",
        "adpi_status": "not_calculated",
        "jet_interaction_status": "not_verified",
        "engineering_status": "PRELIMINARY",
    }


__all__ = [
    "ADPIError",
    "ADPIResult",
    "OccupiedZonePoint",
    "calculate_adpi",
    "effective_draft_temperature_c",
    "uncalculated_air_distribution_assessment",
]
