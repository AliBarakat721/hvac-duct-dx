"""Jet spread and velocity profiles with measured inputs separated from approximations."""
from __future__ import annotations
from dataclasses import dataclass
import math

@dataclass(frozen=True)
class VelocityProfileResult:
    centerline_velocity_m_s: float
    radial_distance_m: float
    half_velocity_radius_m: float
    local_velocity_m_s: float
    method: str = "gaussian_half_velocity_profile"
    verification_status: str = "model_form_requires_validation"

@dataclass(frozen=True)
class JetSpreadEstimate:
    distance_m: float
    initial_half_velocity_radius_m: float
    divergence_angle_deg: float
    estimated_half_velocity_radius_m: float
    method: str = "linear_conical_spread_approximation"
    verification_status: str = "engineering_approximation_not_product_verified"

def gaussian_velocity_profile(*, centerline_velocity_m_s: float,
    radial_distance_m: float, half_velocity_radius_m: float) -> VelocityProfileResult:
    """Evaluate V(r)=Vcl*exp(-ln(2)*(r/r0.5)^2); r0.5 must be validated input."""
    values = (centerline_velocity_m_s, radial_distance_m, half_velocity_radius_m)
    if any(isinstance(v, bool) or not math.isfinite(float(v)) for v in values):
        raise ValueError("profile inputs must be finite numeric values")
    vcl, radius, half_radius = map(float, values)
    if vcl < 0 or radius < 0 or half_radius <= 0:
        raise ValueError("centerline velocity/radial distance must be non-negative and half radius positive")
    velocity = vcl * math.exp(-math.log(2.0) * (radius / half_radius) ** 2)
    return VelocityProfileResult(vcl, radius, half_radius, velocity)

def estimate_jet_spread(*, distance_m: float, initial_half_velocity_radius_m: float,
    divergence_angle_deg: float) -> JetSpreadEstimate:
    """Approximate r0.5(x)=r0.5(0)+x*tan(theta/2); angle is explicit assumption."""
    values = (distance_m, initial_half_velocity_radius_m, divergence_angle_deg)
    if any(isinstance(v, bool) or not math.isfinite(float(v)) for v in values):
        raise ValueError("spread inputs must be finite numeric values")
    distance, initial, angle = map(float, values)
    if distance < 0 or initial <= 0 or not 0 < angle < 90:
        raise ValueError("distance must be non-negative, initial radius positive, angle between 0 and 90 degrees")
    radius = initial + distance * math.tan(math.radians(angle / 2.0))
    return JetSpreadEstimate(distance, initial, angle, radius)
