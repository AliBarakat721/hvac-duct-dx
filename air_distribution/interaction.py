"""Jet interaction screening; vector momentum is not a CFD collision solution."""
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

def combine_jet_momentum(jets: tuple[JetMomentum, ...]) -> CombinedJetMomentum:
    """Mass-flow-weighted vector velocity at a common comparison plane."""
    if not jets:
        raise ValueError("at least one jet is required")
    mass_flows = []
    for jet in jets:
        values = (jet.airflow_m3_s, jet.density_kg_m3, jet.velocity_x_m_s,
                  jet.velocity_y_m_s, jet.velocity_z_m_s)
        if any(isinstance(v, bool) or not math.isfinite(float(v)) for v in values):
            raise ValueError("jet inputs must be finite")
        if jet.airflow_m3_s <= 0 or jet.density_kg_m3 <= 0:
            raise ValueError("airflow and density must be positive")
        mass_flows.append(jet.airflow_m3_s * jet.density_kg_m3)
    total = sum(mass_flows)
    momentum = tuple(sum(m * getattr(jet, component) for m, jet in zip(mass_flows, jets))
                     for component in ("velocity_x_m_s", "velocity_y_m_s", "velocity_z_m_s"))
    velocity = tuple(value / total for value in momentum)
    return CombinedJetMomentum(total, *momentum, *velocity)

def screen_jet_overlap(*, centerline_separation_m: float,
    half_width_a_m: float, half_width_b_m: float) -> JetOverlapScreen:
    """Screen cross-section overlap; no deflection or entrainment is calculated."""
    values = (centerline_separation_m, half_width_a_m, half_width_b_m)
    if any(isinstance(v, bool) or not math.isfinite(float(v)) for v in values):
        raise ValueError("overlap inputs must be finite")
    separation, a, b = map(float, values)
    if separation < 0 or a < 0 or b < 0:
        raise ValueError("separation and half-widths must be non-negative")
    return JetOverlapScreen(separation, a + b, separation <= a + b)
