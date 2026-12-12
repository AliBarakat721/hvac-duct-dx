"""Momentum-based jet interaction screening, not a jet-merging/CFD solver."""
from __future__ import annotations
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class JetMomentum:
    airflow_m3_s: float
    density_kg_m3: float
    velocity_x_m_s: float
    velocity_y_m_s: float
    velocity_z_m_s: float


@dataclass(frozen=True)
class CombinedJetMomentum:
    mass_flow_kg_s: float
    momentum_x_n: float
    momentum_y_n: float
    momentum_z_n: float
    mixed_velocity_x_m_s: float
    mixed_velocity_y_m_s: float
    mixed_velocity_z_m_s: float
    verification_status: str = "momentum_screening_approximation"


@dataclass(frozen=True)
class JetOverlapScreen:
    centerline_separation_m: float
    combined_half_width_m: float
    overlap: bool
    verification_status: str = "geometric_overlap_screen_only"


def _finite(name: str, value: float) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be finite numeric")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be finite numeric") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite numeric")
    return number


def combine_jet_momentum(jets: tuple[JetMomentum, ...]) -> CombinedJetMomentum:
    """Return mass-flow-weighted velocity for ideal mixing at a common plane.

    Momentum flux is approximated as mdot*V for each stream. The result assumes
    a common comparison plane and negligible external pressure/force effects;
    it does not solve the spatial collision, entrainment, turbulence, or
    downstream merged-jet decay.
    """
    if not jets:
        raise ValueError("at least one jet is required")
    mass_flows: list[float] = []
    velocities: list[tuple[float, float, float]] = []
    for jet in jets:
        flow = _finite("airflow_m3_s", jet.airflow_m3_s)
        density = _finite("density_kg_m3", jet.density_kg_m3)
        velocity = tuple(_finite(name, value) for name, value in (
            ("velocity_x_m_s", jet.velocity_x_m_s),
            ("velocity_y_m_s", jet.velocity_y_m_s),
            ("velocity_z_m_s", jet.velocity_z_m_s),
        ))
        if flow <= 0 or density <= 0:
            raise ValueError("airflow and density must be positive")
        mass_flows.append(flow * density)
        velocities.append(velocity)

    total_mass_flow = sum(mass_flows)
    if not math.isfinite(total_mass_flow) or total_mass_flow <= 0:
        raise ValueError("total mass flow must be finite and positive")
    momentum = tuple(
        sum(mass_flow * velocity[axis] for mass_flow, velocity in zip(mass_flows, velocities))
        for axis in range(3)
    )
    mixed_velocity = tuple(component / total_mass_flow for component in momentum)
    return CombinedJetMomentum(
        total_mass_flow, *momentum, *mixed_velocity
    )


def screen_jet_overlap(
    *,
    centerline_separation_m: float,
    half_width_a_m: float,
    half_width_b_m: float,
) -> JetOverlapScreen:
    """Screen cross-section overlap; no deflection or entrainment is calculated."""
    separation, a, b = tuple(_finite(name, value) for name, value in (
        ("centerline_separation_m", centerline_separation_m),
        ("half_width_a_m", half_width_a_m),
        ("half_width_b_m", half_width_b_m),
    ))
    if separation < 0 or a < 0 or b < 0:
        raise ValueError("separation and half-widths must be non-negative")
    return JetOverlapScreen(separation, a + b, separation <= a + b)
