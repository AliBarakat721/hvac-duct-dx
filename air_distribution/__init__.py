"""ASHRAE-based air-distribution screening primitives.

These calculations are estimates, not product certification or CFD.
"""
from .engine import (
    GENERIC_KC3,
    AirDistributionError,
    JetFamily,
    JetThrowResult,
    calculate_centerline_velocity,
    calculate_throw,
    cfm_to_m3s,
)

__all__ = [
    "GENERIC_KC3", "AirDistributionError", "JetFamily", "JetThrowResult",
    "calculate_centerline_velocity", "calculate_throw", "cfm_to_m3s",
]
