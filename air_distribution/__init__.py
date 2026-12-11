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
    AirDistributionError,
    JetFamily,
    JetThrowResult,
    calculate_centerline_velocity,
    calculate_throw,
    cfm_to_m3s,
)
from .geometry import (
    GeometricCoverageResult,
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

__all__ = [
    "GENERIC_KC3", "AirDistributionError", "JetFamily", "JetThrowResult",
    "calculate_centerline_velocity", "calculate_throw", "cfm_to_m3s",
    "AshraeAreaResolution", "CatalogAreaEvidence", "catalog_area_evidence",
    "resolve_ashrae_ao", "GeometricCoverageResult", "JetCone3D", "Room3D",
    "calculate_3d_geometric_coverage", "CombinedJetMomentum", "JetMomentum",
    "JetOverlapScreen", "combine_jet_momentum", "screen_jet_overlap",
    "JetSpreadEstimate", "VelocityProfileResult", "estimate_jet_spread",
    "gaussian_velocity_profile",
]
