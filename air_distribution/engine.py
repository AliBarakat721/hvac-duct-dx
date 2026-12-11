"""Traceable isothermal jet screening based on ASHRAE Fundamentals.

Equation used for the Zone 3 centerline velocity:
    Vx = Kc3 * Q / (X * sqrt(Ao))

Q: m³/s, X: m, Ao: m², Vx: m/s.
The coefficient is diffuser-configuration-specific. Ao must use the basis
specified by ASHRAE Table 1 for that outlet pattern (free, core, or neck area),
or a Standard 70 effective area with a compatible Kc3. Catalog face area,
uncertified 'effective area' labels, and AK are not silently substituted.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math


class AirDistributionError(ValueError):
    """Invalid or unsupported air-distribution calculation input."""


class JetFamily(str, Enum):
    """Only configurations with a defensible generic ASHRAE Kc3 are enabled."""

    CCD_RADIAL = "ccd_radial"
    FOUR_WAY_CEILING = "four_way_ceiling"
    THREE_WAY_CEILING = "three_way_ceiling"
    UNKNOWN = "unknown"


# Generic ASHRAE Fundamentals table values; these are not vendor coefficients.
GENERIC_KC3: dict[JetFamily, float] = {
    JetFamily.CCD_RADIAL: 1.1,
    JetFamily.FOUR_WAY_CEILING: 3.8,
}


@dataclass(frozen=True)
class JetThrowResult:
    airflow_m3_s: float
    effective_outlet_area_m2: float
    target_velocity_m_s: float
    kc3: float
    throw_m: float
    throw_ft: float
    method: str
    verification_status: str
    warnings: tuple[str, ...]


def _positive_finite(name: str, value: float) -> float:
    if isinstance(value, bool):
        raise AirDistributionError(f"{name} must be a finite positive number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise AirDistributionError(f"{name} must be numeric") from exc
    if not math.isfinite(number) or number <= 0.0:
        raise AirDistributionError(f"{name} must be finite and greater than zero")
    return number


def cfm_to_m3s(airflow_cfm: float) -> float:
    """Convert cubic feet per minute to cubic metres per second."""
    return _positive_finite("airflow_cfm", airflow_cfm) / 2118.880003


def _coefficient(family: JetFamily | str, kc3: float | None) -> tuple[float, str]:
    try:
        resolved = family if isinstance(family, JetFamily) else JetFamily(family)
    except ValueError as exc:
        raise AirDistributionError(f"unsupported jet family: {family!r}") from exc

    # An explicit coefficient is valid for any recognized family, including
    # UNKNOWN and THREE_WAY_CEILING. In that case it is caller-supplied evidence,
    # not a generic family default; callers remain responsible for its source.
    if kc3 is not None:
        value = _positive_finite("kc3", kc3)
        return value, "user_supplied_coefficient"

    if resolved in (JetFamily.THREE_WAY_CEILING, JetFamily.UNKNOWN):
        raise AirDistributionError(
            f"no generic Kc3 is configured for {resolved.value}; "
            "manufacturer data or a validated model is required"
        )
    return GENERIC_KC3[resolved], "generic_ashrae_reference"


def calculate_centerline_velocity(
    *,
    airflow_cfm: float,
    effective_outlet_area_m2: float,
    distance_m: float,
    family: JetFamily | str,
    kc3: float | None = None,
) -> float:
    """Estimate Zone 3 isothermal jet centerline velocity in m/s."""
    q = cfm_to_m3s(airflow_cfm)
    area = _positive_finite("effective_outlet_area_m2", effective_outlet_area_m2)
    distance = _positive_finite("distance_m", distance_m)
    coefficient, _ = _coefficient(family, kc3)
    return coefficient * q / (distance * math.sqrt(area))


def calculate_throw(
    *,
    airflow_cfm: float,
    effective_outlet_area_m2: float,
    target_velocity_m_s: float,
    family: JetFamily | str,
    kc3: float | None = None,
) -> JetThrowResult:
    """Calculate Zone 3 throw to a specified isothermal centerline velocity.

    This is not a prediction of room comfort, occupied-zone coverage, ADPI,
    or Standard 55 compliance. It is invalid if the target point lies outside
    the Zone 3 applicability of the source correlation.
    """
    q = cfm_to_m3s(airflow_cfm)
    area = _positive_finite("effective_outlet_area_m2", effective_outlet_area_m2)
    target = _positive_finite("target_velocity_m_s", target_velocity_m_s)
    coefficient, coefficient_source = _coefficient(family, kc3)
    distance = coefficient * q / (target * math.sqrt(area))

    warnings = [
        "Zone 3 correlation only; confirm that the calculated point is in Zone 3.",
        "Ao must follow ASHRAE Table 1 (free/core/neck by outlet pattern) or a verified Standard 70 effective-area basis; face area and AK are not interchangeable.",
        "Generic Kc3 is a screening reference, not a manufacturer performance coefficient.",
        "No jet interaction, buoyancy, Coanda attachment, room geometry, or occupied-zone comfort is solved.",
    ]
    if coefficient_source == "user_supplied_coefficient":
        warnings.append("Kc3 was supplied by the caller and was not independently verified.")

    return JetThrowResult(
        airflow_m3_s=q,
        effective_outlet_area_m2=area,
        target_velocity_m_s=target,
        kc3=coefficient,
        throw_m=distance,
        throw_ft=distance / 0.3048,
        method="ASHRAE_Fundamentals_Zone_3_centerline_velocity",
        verification_status="engineering_estimate_not_product_verified",
        warnings=tuple(warnings),
    )
