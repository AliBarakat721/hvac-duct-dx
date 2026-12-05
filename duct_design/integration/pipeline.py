"""Phase 4 network design pipeline (reuses the existing engines).

``design_network`` is a thin orchestration layer:

1. translate the Phase 3.1 project + explicit topology into an imperial network
   (:func:`duct_design.integration.network_builder.build_duct_network`);
2. run the existing :func:`duct_design.network.calculate_duct_network` sizing and
   flow solver;
3. run the existing :func:`duct_design.network.analyze_critical_path` pressure
   analysis for supply networks.

No sizing, friction, flow, or pressure algorithm is reimplemented here. The
result is a report of what the existing engines produced plus the integration
diagnostics that explain what could not be computed.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from ..contracts.models import DiagnosticSeverity, DuctDesignDiagnostic, DuctDesignProject
from ..engine import DuctDesignOptions as SizingOptions
from ..network import (
    CriticalPathAnalysisResult,
    DuctNetworkCalculationError,
    DuctNetworkResult,
    DuctNetworkValidationError,
    NetworkValidationPolicy,
    analyze_critical_path,
    calculate_duct_network,
)
from ..network.models import DiagnosticSeverity as NetworkSeverity
from .network_builder import NetworkBuildResult, build_duct_network
from .topology_spec import NetworkKind, NetworkSpec

_SEVERITY_MAP = {
    NetworkSeverity.INFO: DiagnosticSeverity.INFO,
    NetworkSeverity.WARNING: DiagnosticSeverity.WARNING,
    NetworkSeverity.ERROR: DiagnosticSeverity.ERROR,
}


@dataclass(frozen=True)
class NetworkDesignResult:
    """Integration envelope around the existing network engines."""

    build: NetworkBuildResult
    network_result: DuctNetworkResult | None
    critical_path: CriticalPathAnalysisResult | None
    diagnostics: tuple[DuctDesignDiagnostic, ...]
    validation_status: str
    calculation_status: str

    @property
    def is_valid(self) -> bool:
        return self.validation_status != "error"


def _status(diagnostics: tuple[DuctDesignDiagnostic, ...]) -> str:
    if any(item.severity is DiagnosticSeverity.ERROR for item in diagnostics):
        return "error"
    if any(item.severity is DiagnosticSeverity.WARNING for item in diagnostics):
        return "warning"
    return "passed"


def _network_diagnostics(items) -> list[DuctDesignDiagnostic]:
    return [
        DuctDesignDiagnostic(
            code=item.code,
            severity=_SEVERITY_MAP.get(item.severity, DiagnosticSeverity.INFO),
            message=item.message,
            terminal_id=item.element_id,
            source_reference="duct_design.network",
        )
        for item in items
    ]


def design_network(
    project: DuctDesignProject,
    spec: NetworkSpec,
    *,
    sizing_options: SizingOptions | None = None,
    validation_policy: NetworkValidationPolicy | None = None,
    analyze_pressure: bool = True,
) -> NetworkDesignResult:
    """Build, calculate, and analyse one duct network from the Phase 3.1 project."""
    build = build_duct_network(project, spec)
    diagnostics = list(build.diagnostics)
    if build.network is None:
        return NetworkDesignResult(
            build=build, network_result=None, critical_path=None,
            diagnostics=tuple(diagnostics), validation_status=_status(tuple(diagnostics)),
            calculation_status="not_run",
        )

    try:
        network_result = calculate_duct_network(
            build.network,
            sizing_options or SizingOptions(),
            validation_policy or NetworkValidationPolicy(),
        )
    except (DuctNetworkValidationError, DuctNetworkCalculationError) as exc:
        details = getattr(exc, "diagnostics", None) or ()
        diagnostics.extend(_network_diagnostics(details))
        if not details:
            diagnostics.append(DuctDesignDiagnostic(
                "network_calculation_error", DiagnosticSeverity.ERROR, str(exc),
                source_reference="duct_design.network"))
        return NetworkDesignResult(
            build=build, network_result=None, critical_path=None,
            diagnostics=tuple(diagnostics), validation_status=_status(tuple(diagnostics)),
            calculation_status="validation_failed",
        )

    diagnostics.extend(_network_diagnostics(network_result.validation.diagnostics))
    for segment in network_result.segments:
        diagnostics.extend(_network_diagnostics(segment.diagnostics))

    critical_path = None
    if analyze_pressure and spec.kind is NetworkKind.SUPPLY:
        try:
            critical_path = analyze_critical_path(build.network, network_result)
        except DuctNetworkCalculationError as exc:
            diagnostics.append(DuctDesignDiagnostic(
                "critical_path_error", DiagnosticSeverity.ERROR, str(exc),
                source_reference="duct_design.network.pressure_analysis"))

    status = _status(tuple(diagnostics))
    calculation_status = {
        "error": "validation_failed",
        "warning": "complete_with_warnings",
        "passed": "complete",
    }[status]
    return NetworkDesignResult(
        build=build, network_result=network_result, critical_path=critical_path,
        diagnostics=tuple(diagnostics), validation_status=status,
        calculation_status=calculation_status,
    )


def summarize(result: NetworkDesignResult) -> Mapping[str, object]:
    """Small, stable summary for UI and reporting layers (no engineering logic)."""
    network_result = result.network_result
    return {
        "network_id": result.build.network.network_id if result.build.network else None,
        "validation_status": result.validation_status,
        "calculation_status": result.calculation_status,
        "segment_count": len(network_result.segments) if network_result else 0,
        "terminal_count": len(network_result.terminals) if network_result else 0,
        "calculated_source_airflow_cfm": (
            network_result.calculated_airflow_cfm if network_result else None),
        "critical_path_loss_inwg": (
            result.critical_path.critical_path_pressure_loss_inwg if result.critical_path else None),
        "critical_terminal_id": (
            result.critical_path.critical_terminal_id if result.critical_path else None),
        "diagnostic_count": len(result.diagnostics),
        "error_count": sum(
            1 for item in result.diagnostics if item.severity is DiagnosticSeverity.ERROR),
        "warning_count": sum(
            1 for item in result.diagnostics if item.severity is DiagnosticSeverity.WARNING),
    }


__all__ = ["NetworkDesignResult", "design_network", "summarize"]
