"""Connected duct-network data models, validation, and calculation API."""

from .flow_solver import AirflowSolution, solve_network_airflow
from .models import (
    AirflowSource,
    CalculationStatus,
    DiagnosticSeverity,
    DuctNetwork,
    DuctNetworkResult,
    DuctNetworkSegment,
    DuctNetworkSegmentResult,
    DuctShape,
    DuctShape,
    DuctNode,
    DuctTerminal,
    DuctTerminalResult,
    NetworkDiagnostic,
    NetworkPressureStatus,
    NetworkType,
    NetworkValidationPolicy,
    NetworkValidationResult,
    NodeType,
    ValidationStatus,
)
from .network_engine import calculate_duct_network
from .balancing import (
    PressureBalancingResult,
    PressureBalancingStatus,
    TerminalBalancingRequirement,
    analyze_pressure_balancing,
)
from .pressure_analysis import (
    CriticalPathAnalysisResult,
    PressureAnalysisStatus,
    PressureSegmentResult,
    PressureTerminalPath,
    analyze_critical_path,
)
from .topology import NetworkTopology, build_network_topology
from .validation import (
    DuctNetworkCalculationError,
    DuctNetworkValidationError,
    validate_network,
)

__all__ = [
    "AirflowSolution",
    "AirflowSource",
    "CalculationStatus",
    "DiagnosticSeverity",
    "DuctNetwork",
    "DuctNetworkCalculationError",
    "DuctNetworkResult",
    "DuctNetworkSegment",
    "DuctNetworkSegmentResult",
    "DuctShape",
    "DuctShape",
    "DuctNetworkValidationError",
    "DuctNode",
    "DuctTerminal",
    "DuctTerminalResult",
    "NetworkDiagnostic",
    "NetworkPressureStatus",
    "NetworkTopology",
    "NetworkType",
    "NetworkValidationPolicy",
    "NetworkValidationResult",
    "NodeType",
    "CriticalPathAnalysisResult",
    "PressureAnalysisStatus",
    "PressureSegmentResult",
    "PressureTerminalPath",
    "PressureBalancingResult",
    "PressureBalancingStatus",
    "TerminalBalancingRequirement",
    "ValidationStatus",
    "analyze_critical_path",
    "analyze_pressure_balancing",
    "build_network_topology",
    "calculate_duct_network",
    "solve_network_airflow",
    "validate_network",
]
