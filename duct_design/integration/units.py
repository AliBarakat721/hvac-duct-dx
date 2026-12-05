"""Explicit SI <-> imperial conversions for the duct network layer.

The Phase 2/3.1 contracts are canonical SI (m, m\u00b3/s, Pa, m/s). The existing
duct sizing, network, pressure, and fan engines in :mod:`duct_design` are
imperial (ft, CFM, in.w.g., fpm). Phase 4 converts at exactly one boundary and
nowhere else, so no engine silently mixes unit systems.

Every factor below is derived from an exact definition or a documented
standard, never from a rounded rule of thumb.
"""
from __future__ import annotations

import math

#: 1 m\u00b3/s = 1 / 0.00047194745 CFM (1 CFM = 0.00047194745 m\u00b3/s, exact).
M3S_TO_CFM = 1.0 / 0.00047194745
CFM_TO_M3S = 0.00047194745

#: 1 ft = 0.3048 m (exact).
M_TO_FT = 1.0 / 0.3048
FT_TO_M = 0.3048

#: 1 m/s = 60 ft/min.
MS_TO_FPM = M_TO_FT * 60.0
FPM_TO_MS = 1.0 / MS_TO_FPM

#: 1 in.w.g. = 249.08891 Pa at 4 \u00b0C reference water density.
PA_TO_INWG = 1.0 / 249.08891
INWG_TO_PA = 249.08891

#: 1 Pa/m expressed as in.w.g. per 100 ft.
PA_PER_M_TO_INWG_PER_100FT = PA_TO_INWG * FT_TO_M * 100.0
INWG_PER_100FT_TO_PA_PER_M = 1.0 / PA_PER_M_TO_INWG_PER_100FT


def _finite(name: str, value: float) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise TypeError(f"{name} must be a real number, got {type(value).__name__}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite, got {number!r}")
    return number


def m3s_to_cfm(value: float) -> float:
    """Convert volumetric airflow from m\u00b3/s to CFM."""
    return _finite("airflow_m3_s", value) * M3S_TO_CFM


def cfm_to_m3s(value: float) -> float:
    """Convert volumetric airflow from CFM to m\u00b3/s."""
    return _finite("airflow_cfm", value) * CFM_TO_M3S


def m_to_ft(value: float) -> float:
    """Convert a length from metres to feet."""
    return _finite("length_m", value) * M_TO_FT


def ft_to_m(value: float) -> float:
    """Convert a length from feet to metres."""
    return _finite("length_ft", value) * FT_TO_M


def m_to_in(value: float) -> float:
    """Convert a length from metres to inches."""
    return _finite("length_m", value) * M_TO_FT * 12.0


def ms_to_fpm(value: float) -> float:
    """Convert a velocity from m/s to ft/min."""
    return _finite("velocity_m_s", value) * MS_TO_FPM


def pa_to_inwg(value: float) -> float:
    """Convert a pressure from Pa to in.w.g."""
    return _finite("pressure_pa", value) * PA_TO_INWG


def inwg_to_pa(value: float) -> float:
    """Convert a pressure from in.w.g. to Pa."""
    return _finite("pressure_inwg", value) * INWG_TO_PA


def pa_per_m_to_inwg_per_100ft(value: float) -> float:
    """Convert a friction rate from Pa/m to in.w.g. per 100 ft."""
    return _finite("friction_pa_per_m", value) * PA_PER_M_TO_INWG_PER_100FT


def inwg_per_100ft_to_pa_per_m(value: float) -> float:
    """Convert a friction rate from in.w.g. per 100 ft to Pa/m."""
    return _finite("friction_inwg_per_100ft", value) * INWG_PER_100FT_TO_PA_PER_M


__all__ = [
    "M3S_TO_CFM",
    "CFM_TO_M3S",
    "M_TO_FT",
    "FT_TO_M",
    "MS_TO_FPM",
    "FPM_TO_MS",
    "PA_TO_INWG",
    "INWG_TO_PA",
    "PA_PER_M_TO_INWG_PER_100FT",
    "INWG_PER_100FT_TO_PA_PER_M",
    "m3s_to_cfm",
    "cfm_to_m3s",
    "m_to_ft",
    "ft_to_m",
    "m_to_in",
    "ms_to_fpm",
    "pa_to_inwg",
    "inwg_to_pa",
    "pa_per_m_to_inwg_per_100ft",
    "inwg_per_100ft_to_pa_per_m",
]
