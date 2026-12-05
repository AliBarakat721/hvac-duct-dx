"""Phase 4 duct network integration (Qt-independent).

Bridges the Phase 3.1 SI contracts to the existing imperial duct network,
sizing, pressure, and fan engines without duplicating any of them.
"""
from .network_builder import NetworkBuildResult, build_duct_network
from .pipeline import NetworkDesignResult, design_network, summarize
from .topology_spec import (
    NetworkKind,
    NetworkSpec,
    NodeRole,
    NodeSpec,
    SegmentSpec,
    TerminalSpec,
)
from .units import (
    CFM_TO_M3S,
    FT_TO_M,
    INWG_TO_PA,
    M3S_TO_CFM,
    M_TO_FT,
    PA_TO_INWG,
    cfm_to_m3s,
    ft_to_m,
    inwg_to_pa,
    m3s_to_cfm,
    m_to_ft,
    m_to_in,
    ms_to_fpm,
    pa_per_m_to_inwg_per_100ft,
    pa_to_inwg,
)

__all__ = [
    "CFM_TO_M3S",
    "FT_TO_M",
    "INWG_TO_PA",
    "M3S_TO_CFM",
    "M_TO_FT",
    "PA_TO_INWG",
    "NetworkBuildResult",
    "NetworkDesignResult",
    "NetworkKind",
    "NetworkSpec",
    "NodeRole",
    "NodeSpec",
    "SegmentSpec",
    "TerminalSpec",
    "build_duct_network",
    "cfm_to_m3s",
    "design_network",
    "ft_to_m",
    "inwg_to_pa",
    "m3s_to_cfm",
    "m_to_ft",
    "m_to_in",
    "ms_to_fpm",
    "pa_per_m_to_inwg_per_100ft",
    "pa_to_inwg",
    "summarize",
]
