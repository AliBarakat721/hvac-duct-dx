"""Fixed-design-flow pressure-balancing requirements for explicit duct networks."""
from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum

from .models import (
    DiagnosticSeverity,
    DuctNetwork,
    DuctNetworkResult,
    NetworkDiagnostic,
    NetworkType,
)
from .pressure_analysis import PressureAnalysisStatus, analyze_critical_path


class PressureBalancingStatus(StrEnum):
    """Outcome of a terminal-path balancing requirement analysis."""

    COMPLETE = "COMPLETE"
    INVALID = "INVALID"
    UNSUPPORTED = "UNSUPPORTED"


@dataclass(frozen=True)
class TerminalBalancingRequirement:
    """Additional modeled loss required to equalize one design-flow path."""

    terminal_id: str
    node_id: str
    segment_ids: tuple[str, ...]
    current_path_loss_inwg: float | None
    required_additional_loss_inwg: float | None
    equalized_path_loss_inwg: float | None
    is_critical: bool


@dataclass(frozen=True)
class PressureBalancingResult:
    """Per-terminal fixed-flow loss requirements relative to the critical path."""

    network_id: str
    network_type: NetworkType
    pressure_unit: str
    critical_terminal_id: str | None
    critical_path_pressure_loss_inwg: float | None
    terminal_requirements: tuple[TerminalBalancingRequirement, ...]
    diagnostics: tuple[NetworkDiagnostic, ...]
    status: PressureBalancingStatus


def analyze_pressure_balancing(
    network: DuctNetwork,
    network_result: DuctNetworkResult,
    *,
    pressure_unit: str = "in.w.g.",
    component_tolerance: float = 1e-9,
) -> PressureBalancingResult:
    """Calculate additional terminal-path loss needed at prescribed design flows.

    The critical modeled path is the reference. For each complete terminal path,
    the additional loss requirement is ``critical_loss - current_path_loss``.
    This is a fixed-flow pressure budget only: it does not predict flow changes,
    calculate damper coefficients or settings, or model field balancing.
    """
    critical = analyze_critical_path(
        network,
        network_result,
        pressure_unit=pressure_unit,
        component_tolerance=component_tolerance,
    )
    diagnostics = list(critical.diagnostics)
    target = critical.critical_path_pressure_loss_inwg

    if critical.status is PressureAnalysisStatus.COMPLETE and target is None:
        diagnostics.append(NetworkDiagnostic(
            DiagnosticSeverity.ERROR,
            "no_complete_terminal_paths",
            "No complete terminal pressure path is available as a balancing reference.",
            network.network_id,
        ))

    requirements: list[TerminalBalancingRequirement] = []
    for path in critical.terminal_paths:
        current = path.total_loss_inwg
        if current is None or target is None:
            additional = equalized = None
        else:
            additional = target - current
            if additional < 0 and math.isclose(
                additional, 0.0, rel_tol=component_tolerance, abs_tol=component_tolerance
            ):
                additional = 0.0
            if additional < 0:
                diagnostics.append(NetworkDiagnostic(
                    DiagnosticSeverity.ERROR,
                    "negative_balancing_loss",
                    f"Terminal {path.terminal_id} exceeds the selected critical-path loss.",
                    path.terminal_id,
                ))
                additional = equalized = None
            else:
                try:
                    equalized = math.fsum((current, additional))
                except (OverflowError, ValueError):
                    equalized = None
                if equalized is not None and not math.isfinite(equalized):
                    equalized = None
                if equalized is None:
                    diagnostics.append(NetworkDiagnostic(
                        DiagnosticSeverity.ERROR,
                        "balancing_path_overflow",
                        f"Equalized path loss for terminal {path.terminal_id} is not finite.",
                        path.terminal_id,
                    ))
        requirements.append(TerminalBalancingRequirement(
            terminal_id=path.terminal_id,
            node_id=path.node_id,
            segment_ids=path.segment_ids,
            current_path_loss_inwg=current,
            required_additional_loss_inwg=additional,
            equalized_path_loss_inwg=equalized,
            is_critical=path.terminal_id == critical.critical_terminal_id,
        ))

    ordered_diagnostics = tuple(sorted(
        diagnostics,
        key=lambda item: (item.code, item.element_id or "", item.message),
    ))
    if critical.status is PressureAnalysisStatus.UNSUPPORTED:
        status = PressureBalancingStatus.UNSUPPORTED
    elif ordered_diagnostics:
        status = PressureBalancingStatus.INVALID
    else:
        status = PressureBalancingStatus.COMPLETE

    return PressureBalancingResult(
        network_id=network.network_id,
        network_type=NetworkType(network.network_type),
        pressure_unit=critical.pressure_unit,
        critical_terminal_id=critical.critical_terminal_id,
        critical_path_pressure_loss_inwg=target,
        terminal_requirements=tuple(requirements),
        diagnostics=ordered_diagnostics,
        status=status,
    )


__all__ = [
    "PressureBalancingResult",
    "PressureBalancingStatus",
    "TerminalBalancingRequirement",
    "analyze_pressure_balancing",
]
