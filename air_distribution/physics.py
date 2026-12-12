"""ASHRAE Chapter 20 jet relations with explicit applicability and unit boundaries.

Standard-based equations are separated from empirical estimates. No function in
this module predicts a manufacturer-specific diffuser performance curve.
"""
from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class ScalarEstimate:
    value: float
    unit: str
    method: str
    verification_status: str
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class JetDirection:
    x: float
    y: float
    z: float
    method: str = "geometric_yaw_pitch_direction"
    verification_status: str = "kinematic_geometry_not_fluid_dynamic_deflection"


def _finite(name: str, value: float) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be finite")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be numeric") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite")
    return result


def _positive(name: str, value: float) -> float:
    result = _finite(name, value)
    if result <= 0:
        raise ValueError(f"{name} must be positive")
    return result


def zone3_jet_decay(
    *, airflow_m3_s: float, centerline_constant: float,
    outlet_area_m2: float, distance_m: float,
) -> ScalarEstimate:
    """ASHRAE Fundamentals 2025 Ch.20 Eq. (4), Zone 3 centerline velocity."""
    airflow = _positive("airflow_m3_s", airflow_m3_s)
    kc = _positive("centerline_constant", centerline_constant)
    area = _positive("outlet_area_m2", outlet_area_m2)
    distance = _positive("distance_m", distance_m)
    velocity = kc * airflow / (distance * math.sqrt(area))
    return ScalarEstimate(
        velocity, "m/s", "ASHRAE_Fundamentals_2025_Ch20_Eq4",
        "standard_based_zone3_centerline_decay",
        ("Valid only in Zone 3 with the applicable outlet family, Kc3 and Ao basis.",),
    )


def ashrae_zone3_velocity_profile(
    *, centerline_velocity_m_s: float, radial_distance_m: float,
    half_velocity_radius_m: float,
) -> ScalarEstimate:
    """ASHRAE Fundamentals 2025 Ch.20 Eq. (6): (r/r0.5)^2 = 3.3 log10(Vx/V)."""
    v_center = _positive("centerline_velocity_m_s", centerline_velocity_m_s)
    radius = _finite("radial_distance_m", radial_distance_m)
    half_radius = _positive("half_velocity_radius_m", half_velocity_radius_m)
    if radius < 0:
        raise ValueError("radial_distance_m must be non-negative")
    ratio = 10.0 ** (-((radius / half_radius) ** 2) / 3.3)
    return ScalarEstimate(
        v_center * ratio, "m/s", "ASHRAE_Fundamentals_2025_Ch20_Eq6",
        "standard_based_zone3_profile_approximation",
        ("Applies to the Zone 3 cross-sectional profile; half-velocity radius must be measured or validated.",),
    )


def circular_jet_entrainment_ratio(
    *, distance_m: float, centerline_constant: float, outlet_area_m2: float,
) -> ScalarEstimate:
    """ASHRAE Fundamentals 2025 Ch.20 Eq. (7), circular jet in Zone 3.

    Qx/Qo = 2 X / (Kc sqrt(Ao)); all inputs are SI and the result is dimensionless.
    """
    distance = _positive("distance_m", distance_m)
    kc = _positive("centerline_constant", centerline_constant)
    area = _positive("outlet_area_m2", outlet_area_m2)
    ratio = 2.0 * distance / (kc * math.sqrt(area))
    return ScalarEstimate(
        ratio, "dimensionless", "ASHRAE_Fundamentals_2025_Ch20_Eq7",
        "standard_based_zone3_circular_jet_relation",
        ("Use only for a circular jet in Zone 3; Ao must follow the source definition or Standard 70 effective-area basis.",),
    )


def slot_jet_entrainment_ratio(
    *, distance_m: float, centerline_constant: float, outlet_slot_height_m: float,
) -> ScalarEstimate:
    """ASHRAE Fundamentals 2025 Ch.20 Eq. (9), continuous slot in Zone 3.

    Qx/Qo = sqrt((2/Kc3) * (X/Ho)).
    """
    distance = _positive("distance_m", distance_m)
    kc = _positive("centerline_constant", centerline_constant)
    height = _positive("outlet_slot_height_m", outlet_slot_height_m)
    ratio = math.sqrt((2.0 / kc) * (distance / height))
    return ScalarEstimate(
        ratio, "dimensionless", "ASHRAE_Fundamentals_2025_Ch20_Eq9",
        "standard_based_zone3_slot_jet_relation",
        ("Applicability is limited to the continuous-slot arrangement described by the source.",),
    )


def archimedes_number(
    *, gravity_m_s2: float = 9.80665, characteristic_length_m: float,
    jet_temperature_k: float, ambient_temperature_k: float,
    initial_velocity_m_s: float,
) -> ScalarEstimate:
    """ASHRAE Fundamentals 2025 Ch.20 Eq. (11), SI form.

    Ar = g L0 (Tjet - Tamb) / (V0^2 Tamb). Positive denotes a warmer jet.
    L0 must be the diffuser outlet hydraulic diameter, not an arbitrary room
    length or face dimension.
    """
    gravity = _positive("gravity_m_s2", gravity_m_s2)
    length = _positive("characteristic_length_m", characteristic_length_m)
    jet_temp = _positive("jet_temperature_k", jet_temperature_k)
    ambient_temp = _positive("ambient_temperature_k", ambient_temperature_k)
    velocity = _positive("initial_velocity_m_s", initial_velocity_m_s)
    value = gravity * length * (jet_temp - ambient_temp) / (velocity ** 2 * ambient_temp)
    return ScalarEstimate(
        value, "dimensionless", "ASHRAE_Fundamentals_2025_Ch20_Eq11",
        "standard_based_buoyancy_to_momentum_parameter",
        ("characteristic_length_m must be the outlet hydraulic diameter L0.", "Ar is a buoyancy-to-momentum indicator; it does not by itself calculate jet trajectory or ceiling separation."),
    )


def coanda_separation_distance(
    *, outlet_type: str, centerline_constant: float, room_jet_delta_t_f: float,
    mean_room_temperature_rankine: float, airflow_cfm: float,
    diffuser_static_pressure_inwg: float, separation_coefficient: float = 1.2,
) -> ScalarEstimate:
    """ASHRAE Fundamentals 2025 Ch.20 Eq. (13), original IP-unit correlation.

    x_s = 11.91 Cs Kc^0.5 (|dT|/T)^-0.5 Q^0.25 dP^0.375 [ft].
    Source applicability is slot and round diffusers. Inputs intentionally retain
    the source's IP units to avoid silently mixing dimensional constants.
    """
    kind = outlet_type.strip().lower()
    if kind not in {"slot", "round"}:
        raise ValueError("ASHRAE Eq. (13) is restricted here to slot or round outlets")
    kc = _positive("centerline_constant", centerline_constant)
    delta_t = abs(_finite("room_jet_delta_t_f", room_jet_delta_t_f))
    if delta_t == 0:
        raise ValueError("nonzero room-to-jet temperature difference is required")
    temp_r = _positive("mean_room_temperature_rankine", mean_room_temperature_rankine)
    airflow = _positive("airflow_cfm", airflow_cfm)
    pressure = _positive("diffuser_static_pressure_inwg", diffuser_static_pressure_inwg)
    cs = _positive("separation_coefficient", separation_coefficient)
    value = (
        11.91 * cs * math.sqrt(kc) * math.sqrt(temp_r / delta_t)
        * airflow ** 0.25 * pressure ** 0.375
    )
    return ScalarEstimate(
        value, "ft", "ASHRAE_Fundamentals_2025_Ch20_Eq13",
        "empirical_source_correlation_requires_product_applicability_review",
        ("Use only for slot/round outlets with the source's IP units and definitions; verify Kc, static pressure and product applicability.",),
    )


def direction_from_yaw_pitch(*, yaw_deg: float, pitch_deg: float) -> JetDirection:
    """Convert mechanical outlet orientation angles to a unit direction vector.

    Yaw is measured in XY from +X; pitch is elevation from the horizontal plane.
    This represents outlet orientation only, not a prediction of fluid deflection.
    """
    yaw = math.radians(_finite("yaw_deg", yaw_deg))
    pitch_value = _finite("pitch_deg", pitch_deg)
    pitch = math.radians(pitch_value)
    if not -90.0 <= pitch_value <= 90.0:
        raise ValueError("pitch_deg must be between -90 and 90")
    return JetDirection(
        math.cos(pitch) * math.cos(yaw),
        math.cos(pitch) * math.sin(yaw),
        math.sin(pitch),
    )


def zone4_50fpm_throw_estimate(zone3_throw_m: float) -> ScalarEstimate:
    """ASHRAE Ch.20 accepted approximation: reduce Zone 3 50 fpm throw by 30%.

    This is conditional: only use when the 50 fpm point is known to lie in Zone 4.
    """
    distance = _positive("zone3_throw_m", zone3_throw_m)
    return ScalarEstimate(
        0.70 * distance, "m", "ASHRAE_Fundamentals_2025_Ch20_Zone4_50fpm_approximation",
        "conditional_engineering_approximation",
        ("Apply only when the 50 fpm terminal point is in Zone 4; not a universal correction.",),
    )
