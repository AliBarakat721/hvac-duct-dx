"""ASHRAE-based air-distribution screening primitives.

These calculations are estimates, not product certification or CFD.
"""
from .catalog_adapter import (
    AshraeAreaResolution,
    CatalogAreaEvidence,
    catalog_area_evidence,
    resolve_ashrae_ao,
)
from .engine import (
    GENERIC_KC3,
    GENERIC_KC3_AO_BASIS,
    ao_basis_for_family,
    high_sidewall_linear_family,
    AirDistributionError,
    JetFamily,
    JetThrowResult,
    calculate_centerline_velocity,
    calculate_throw,
    cfm_to_m3s,
)
from .geometry import (
    GeometricCoverageResult,
    Obstacle3D,
    JetCone3D,
    Room3D,
    calculate_3d_geometric_coverage,
)
from .interaction import (
    CombinedJetMomentum,
    JetMomentum,
    JetOverlapScreen,
    combine_jet_momentum,
    screen_jet_overlap,
)
from .jet_models import (
    JetSpreadEstimate,
    VelocityProfileResult,
    estimate_jet_spread,
    gaussian_velocity_profile,
)
from .selection import evaluate_selected_diffuser_screening
from .physics import (
    JetDirection,
    ScalarEstimate,
    archimedes_number,
    ashrae_zone3_velocity_profile,
    circular_jet_entrainment_ratio,
    coanda_separation_distance,
    direction_from_yaw_pitch,
    slot_jet_entrainment_ratio,
    zone3_jet_decay,
    zone4_50fpm_throw_estimate,
)

__all__ = [
    "GENERIC_KC3", "GENERIC_KC3_AO_BASIS", "ao_basis_for_family",
    "high_sidewall_linear_family",
    "AirDistributionError", "JetFamily", "JetThrowResult",
    "calculate_centerline_velocity", "calculate_throw", "cfm_to_m3s",
    "AshraeAreaResolution", "CatalogAreaEvidence", "catalog_area_evidence",
    "resolve_ashrae_ao", "GeometricCoverageResult", "JetCone3D", "Room3D",
    "calculate_3d_geometric_coverage", "Obstacle3D", "CombinedJetMomentum", "JetMomentum",
    "JetOverlapScreen", "combine_jet_momentum", "screen_jet_overlap",
    "JetSpreadEstimate", "VelocityProfileResult", "estimate_jet_spread",
    "gaussian_velocity_profile", "JetDirection", "ScalarEstimate",
    "archimedes_number", "ashrae_zone3_velocity_profile",
    "circular_jet_entrainment_ratio", "coanda_separation_distance",
    "direction_from_yaw_pitch", "slot_jet_entrainment_ratio",
    "zone3_jet_decay", "zone4_50fpm_throw_estimate",
    "evaluate_selected_diffuser_screening",
    "maximum_vertical_temperature_gradient_k_per_m",
]
