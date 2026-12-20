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
    HIGH_SIDEWALL_ZERO_DEFLECTION = "high_sidewall_zero_deflection"
    HIGH_SIDEWALL_WIDE_DEFLECTION = "high_sidewall_wide_deflection"
    HIGH_SIDEWALL_LINEAR_CORE_LT_100MM = "high_sidewall_linear_core_lt_100mm"
    HIGH_SIDEWALL_LINEAR_CORE_GT_100MM = "high_sidewall_linear_core_gt_100mm"
    LOW_SIDEWALL_UP_WALL_NO_DEFLECTION = "low_sidewall_up_wall_no_deflection"
    LOW_SIDEWALL_WIDE_DEFLECTION = "low_sidewall_wide_deflection"
    BASEBOARD_UP_WALL_NO_SPREAD = "baseboard_up_wall_no_spread"
    BASEBOARD_WIDE_SPREAD = "baseboard_wide_spread"
    FLOOR_GRILLE_NO_DEFLECTION = "floor_grille_no_deflection"
    FLOOR_GRILLE_WIDE_DEFLECTION = "floor_grille_wide_deflection"
    CEILING_LINEAR_SLOT_SURFACE = "ceiling_linear_slot_surface"
    CEILING_LINEAR_SLOT_FREE_JET = "ceiling_linear_slot_free_jet"
    AIR_CURTAIN_FREE_JET = "air_curtain_free_jet"
    UNKNOWN = "unknown"


# Generic ASHRAE Fundamentals table values; these are not vendor coefficients.
GENERIC_KC3: dict[JetFamily, float] = {
    JetFamily.CCD_RADIAL: 1.1,
    JetFamily.FOUR_WAY_CEILING: 3.8,
    JetFamily.HIGH_SIDEWALL_ZERO_DEFLECTION: 5.7,
    JetFamily.HIGH_SIDEWALL_WIDE_DEFLECTION: 4.2,
    JetFamily.HIGH_SIDEWALL_LINEAR_CORE_LT_100MM: 4.4,
    JetFamily.HIGH_SIDEWALL_LINEAR_CORE_GT_100MM: 5.0,
    JetFamily.LOW_SIDEWALL_UP_WALL_NO_DEFLECTION: 4.5,
    JetFamily.LOW_SIDEWALL_WIDE_DEFLECTION: 3.0,
    JetFamily.BASEBOARD_UP_WALL_NO_SPREAD: 4.0,
    JetFamily.BASEBOARD_WIDE_SPREAD: 2.0,
    JetFamily.FLOOR_GRILLE_NO_DEFLECTION: 4.7,
    JetFamily.FLOOR_GRILLE_WIDE_DEFLECTION: 1.6,
    JetFamily.CEILING_LINEAR_SLOT_SURFACE: 5.5,
    JetFamily.CEILING_LINEAR_SLOT_FREE_JET: 3.9,
    JetFamily.AIR_CURTAIN_FREE_JET: 6.0,
}

GENERIC_KC3_AO_BASIS: dict[JetFamily, str] = {
    JetFamily.CCD_RADIAL: "neck",
    JetFamily.FOUR_WAY_CEILING: "neck",
    JetFamily.HIGH_SIDEWALL_ZERO_DEFLECTION: "free",
    JetFamily.HIGH_SIDEWALL_WIDE_DEFLECTION: "free",
    JetFamily.HIGH_SIDEWALL_LINEAR_CORE_LT_100MM: "free",
    JetFamily.HIGH_SIDEWALL_LINEAR_CORE_GT_100MM: "free",
    JetFamily.LOW_SIDEWALL_UP_WALL_NO_DEFLECTION: "free",
    JetFamily.LOW_SIDEWALL_WIDE_DEFLECTION: "free",
    JetFamily.BASEBOARD_UP_WALL_NO_SPREAD: "core",
    JetFamily.BASEBOARD_WIDE_SPREAD: "core",
    JetFamily.FLOOR_GRILLE_NO_DEFLECTION: "free",
    JetFamily.FLOOR_GRILLE_WIDE_DEFLECTION: "free",
    JetFamily.CEILING_LINEAR_SLOT_SURFACE: "free",
    JetFamily.CEILING_LINEAR_SLOT_FREE_JET: "free",
    JetFamily.AIR_CURTAIN_FREE_JET: "free",
}


def high_sidewall_linear_family(core_height_mm: float) -> JetFamily | None:
    """Resolve Table 1's strict less-than/more-than 100 mm linear grille bands.

    ASHRAE Table 1 does not state a generic coefficient for a core exactly
    100 mm high, so that boundary deliberately returns None.
    """
    if isinstance(core_height_mm, bool):
        raise AirDistributionError("core_height_mm must be finite and positive")
    try:
        height = float(core_height_mm)
    except (TypeError, ValueError) as exc:
        raise AirDistributionError("core_height_mm must be numeric") from exc
    if not math.isfinite(height) or height <= 0:
        raise AirDistributionError("core_height_mm must be finite and positive")
    if height < 100.0:
        return JetFamily.HIGH_SIDEWALL_LINEAR_CORE_LT_100MM
    if height > 100.0:
        return JetFamily.HIGH_SIDEWALL_LINEAR_CORE_GT_100MM
    return None


def ao_basis_for_family(family: JetFamily | str) -> str | None:
    """Return the Table 1 Ao basis; None for user-defined/unsupported families."""
    try:
        resolved = family if isinstance(family, JetFamily) else JetFamily(family)
    except ValueError as exc:
        raise AirDistributionError(f"unsupported jet family: {family!r}") from exc
    return GENERIC_KC3_AO_BASIS.get(resolved)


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
    expected_basis = ao_basis_for_family(family)
    if expected_basis is not None:
        warnings.append(
            f"ASHRAE Table 1 Ao basis for this generic outlet family is {expected_basis!r}; "
            "verify the supplied area uses this basis or a compatible Standard 70 effective area."
        )
    if coefficient_source == "user_supplied_coefficient":
        warnings.append("Kc3 was supplied by the caller and was not independently verified.")
    target_fpm = target * 196.850394
    if math.isclose(target_fpm, 50.0, rel_tol=0.02, abs_tol=0.5):
        warnings.append(
            "ASHRAE notes the 50 fpm terminal point may fall in Zone 4; "
            "when Zone 4 applies, reduce the calculated throw by 30%. "
            "This application does not infer the Zone 3/Zone 4 boundary automatically."
        )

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
