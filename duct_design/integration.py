"""Integration boundary from selected equipment/diffusers to duct networks.

This module owns workflow translation and reconciliation only.  It delegates
airflow propagation, segment sizing, and critical-path pressure calculations to
the existing network engines.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any, Mapping, Sequence

from .engine import DuctDesignOptions
from .fan.models import FanCalculationStatus, FanPressureResult
from .network import (
    CriticalPathAnalysisResult,
    DuctNetwork,
    DuctNetworkResult,
    DuctNetworkSegment,
    DuctNode,
    DuctTerminal,
    NetworkType,
    NodeType,
    NetworkValidationPolicy,
    calculate_duct_network,
)
from .network.pressure_analysis import PressureAnalysisStatus, analyze_critical_path


class EspVerificationStatus(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    UNVERIFIED = "unverified"


@dataclass(frozen=True)
class NetworkTerminalInput:
    """One explicit diffuser-to-terminal allocation and its duct geometry."""

    terminal_id: str
    room_id: str
    length_ft: float
    airflow_cfm: float | None = None
    diffuser_selection: Any = None
    width_in: float | None = None
    height_in: float | None = None
    fitting_k: float = 0.0
    pressure_loss_inwg: float | None = None


@dataclass(frozen=True)
class EspVerification:
    """ESP comparison result; PASS/FAIL applies to modeled duct path only."""

    status: EspVerificationStatus
    available_esp_inwg: float | None
    critical_path_pressure_inwg: float | None
    margin_inwg: float | None
    reasons: tuple[str, ...] = ()
    scope_note: str = (
        "DUCT-PATH SCREENING ONLY: compares available catalog ESP with modeled "
        "critical duct-path loss. It does not verify complete system pressure, "
        "fan external static pressure, equipment internals, construction, leakage, "
        "or acoustic compliance; engineering review is required."
    )


@dataclass(frozen=True)
class IntegratedNetworkResult:
    """Single result snapshot for equipment → diffusers → duct calculations."""

    equipment_id: str
    network: DuctNetwork
    network_result: DuctNetworkResult
    critical_path: CriticalPathAnalysisResult
    equipment_airflow_cfm: float
    allocated_airflow_cfm: float
    unallocated_airflow_cfm: float
    airflow_reconciliation: str
    esp_verification: EspVerification


def _finite(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _value(source: Any, key: str, default: Any = None) -> Any:
    if isinstance(source, Mapping):
        return source.get(key, default)
    return getattr(source, key, default)


def _selection_airflow(selection: Any) -> float | None:
    """Extract actual selected diffuser flow, never an unselected candidate."""
    if selection is None:
        return None
    status = _value(selection, "status")
    status_value = getattr(status, "value", status)
    if status_value is not None and str(status_value) not in {"selected", "SELECTED"}:
        return None
    direct = _finite(_value(selection, "terminal_airflow_cfm"))
    if direct is not None:
        return direct
    per = _finite(_value(selection, "airflow_per_diffuser_cfm"))
    quantity = _finite(_value(selection, "quantity", 1))
    if per is not None and quantity is not None and quantity >= 1:
        return per * quantity
    return _finite(_value(selection, "airflow_cfm"))


def _terminal_airflow(item: NetworkTerminalInput) -> float:
    value = _finite(item.airflow_cfm)
    if value is None:
        value = _selection_airflow(item.diffuser_selection)
    if value is None or value <= 0:
        raise ValueError(f"terminal {item.terminal_id!r} requires a positive selected diffuser airflow")
    return value


def _terminal_pressure_loss(item: NetworkTerminalInput) -> float | None:
    """Return the selected terminal loss, without inventing a default."""
    value = item.pressure_loss_inwg
    if value is None:
        value = _value(item.diffuser_selection, "pressure_drop_inwg")
    if value is None:
        return None
    result = _finite(value)
    if result is None or result < 0:
        raise ValueError(
            f"terminal {item.terminal_id!r} requires a finite non-negative pressure_loss_inwg"
        )
    return result


def build_network_from_equipment(
    equipment: Mapping[str, Any],
    terminals: Sequence[NetworkTerminalInput],
    *,
    network_id: str | None = None,
    network_type: NetworkType = NetworkType.SUPPLY,
    airflow_tolerance_cfm: float = 1.0,
) -> DuctNetwork:
    """Build a rooted branch network from explicit diffuser allocations.

    No length, airflow, or terminal is invented.  A rated equipment airflow is
    used as a capacity check; the network source flow is the sum of selected
    diffuser allocations so unused rated capacity remains visible.
    """
    if network_type is not NetworkType.SUPPLY:
        raise ValueError("equipment-to-diffuser integration currently supports SUPPLY networks only")
    equipment_id = str(equipment.get("selected_equipment_id") or equipment.get("equipment_id") or "")
    if not equipment_id:
        raise ValueError("equipment contract requires selected_equipment_id")
    equipment_airflow = _finite(equipment.get("rated_airflow_cfm", equipment.get("equipment_airflow_cfm")))
    if equipment_airflow is None or equipment_airflow <= 0:
        raise ValueError("equipment contract requires positive rated_airflow_cfm")
    if not terminals:
        raise ValueError("at least one diffuser terminal is required")
    if airflow_tolerance_cfm < 0 or not math.isfinite(airflow_tolerance_cfm):
        raise ValueError("airflow_tolerance_cfm must be finite and non-negative")

    terminal_rows = []
    seen: set[str] = set()
    for item in terminals:
        if item.terminal_id in seen:
            raise ValueError(f"duplicate terminal_id {item.terminal_id!r}")
        seen.add(item.terminal_id)
        airflow = _terminal_airflow(item)
        pressure_loss = _terminal_pressure_loss(item)
        if item.length_ft <= 0 or not math.isfinite(item.length_ft):
            raise ValueError(f"terminal {item.terminal_id!r} requires positive finite length_ft")
        terminal_rows.append((item, airflow, pressure_loss))
    allocated = math.fsum(flow for _, flow, _ in terminal_rows)
    if allocated > equipment_airflow + airflow_tolerance_cfm:
        raise ValueError(
            f"allocated diffuser airflow {allocated:g} CFM exceeds equipment airflow "
            f"{equipment_airflow:g} CFM"
        )
    source_id = f"{equipment_id}:SUPPLY"
    nodes = [DuctNode(source_id, NodeType.SOURCE)]
    segments = []
    duct_terminals = []
    for item, airflow, pressure_loss in terminal_rows:
        node_id = f"{item.terminal_id}:NODE"
        nodes.append(DuctNode(node_id, NodeType.TERMINAL, name=item.room_id))
        segments.append(DuctNetworkSegment(
            segment_id=f"{item.terminal_id}:DUCT", start_node_id=source_id,
            end_node_id=node_id, length_ft=item.length_ft, airflow_cfm=None,
            width_in=item.width_in, height_in=item.height_in, fitting_k=item.fitting_k,
        ))
        duct_terminals.append(DuctTerminal(
            item.terminal_id, node_id, airflow, item.room_id, pressure_loss,
        ))
    return DuctNetwork(
        network_id=network_id or f"{equipment_id}:NETWORK", network_type=network_type,
        nodes=tuple(nodes), segments=tuple(segments), terminals=tuple(duct_terminals),
        source_node_id=source_id, source_airflow_cfm=allocated,
    )


def verify_equipment_esp(
    equipment: Mapping[str, Any], critical_path: CriticalPathAnalysisResult,
    *, tolerance_inwg: float = 0.005,
) -> EspVerification:
    """Compare modeled critical duct loss with the equipment ESP contract."""
    available = _finite(equipment.get("available_esp_inwg"))
    evidence = equipment.get("available_esp_provenance")
    critical = critical_path.critical_path_pressure_loss_inwg
    if tolerance_inwg < 0 or not math.isfinite(tolerance_inwg):
        raise ValueError("tolerance_inwg must be finite and non-negative")
    if critical_path.status is not PressureAnalysisStatus.COMPLETE or critical is None:
        return EspVerification(EspVerificationStatus.UNVERIFIED, available, None, None,
                               ("critical path pressure is unavailable",))
    if not critical_path.pressure_budget_complete:
        return EspVerification(
            EspVerificationStatus.UNVERIFIED, available, critical, None,
            ("terminal pressure budget is incomplete; diffuser/terminal pressure loss is unavailable",),
        )
    if (
        available is None
        or available < 0
        or not isinstance(evidence, Mapping)
        or evidence.get("status") != "VERIFIED_CATALOG_OPERATING_POINT"
        or _finite(evidence.get("value_inwg")) != available
    ):
        return EspVerification(EspVerificationStatus.UNVERIFIED, None, critical, None,
                               ("verified airflow operating-point ESP evidence is unavailable or inconsistent",))
    margin = available - critical
    if critical > available + tolerance_inwg:
        return EspVerification(EspVerificationStatus.FAIL, available, critical, margin,
                               ("critical duct pressure exceeds available equipment ESP",))
    return EspVerification(EspVerificationStatus.PASS, available, critical, margin)


def verify_complete_system_esp(
    equipment: Mapping[str, Any],
    fan_result: FanPressureResult,
    *,
    tolerance_inwg: float = 0.005,
) -> EspVerification:
    """Compare verified equipment ESP with the modeled complete Supply+Return circuit.

    PASS/FAIL is a screening comparison only. It is withheld when the complete
    external pressure budget, equipment ESP provenance, or fan component evidence
    is incomplete. Missing fan boundary velocities alone do not invalidate an
    otherwise complete external-static comparison because they affect total
    pressure velocity correction, not the external-only component sum.
    """
    if tolerance_inwg < 0 or not math.isfinite(tolerance_inwg):
        raise ValueError("tolerance_inwg must be finite and non-negative")
    available = _finite(equipment.get("available_esp_inwg"))
    required = fan_result.fan_external_static_pressure_inwg
    evidence = equipment.get("available_esp_provenance")
    unresolved = tuple(
        item for item in fan_result.diagnostics
        if item.code != "missing_boundary_velocity"
    )
    scope = (
        "COMPLETE-CIRCUIT SCREENING ONLY: compares verified equipment ESP with "
        "the modeled external Supply plus Return pressure budget. It does not "
        "certify fan selection or include unmodeled equipment internals, "
        "construction leakage, field conditions, or acoustic compliance."
    )
    if (
        fan_result.status not in {
            FanCalculationStatus.COMPLETE_MODELLED,
            FanCalculationStatus.PRELIMINARY,
        }
        or required is None
        or unresolved
    ):
        reasons = tuple(item.message for item in unresolved) or (
            "complete external Supply/Return pressure budget is unavailable",
        )
        return EspVerification(
            EspVerificationStatus.UNVERIFIED, available, required, None,
            reasons, scope,
        )
    evidence_airflow = _finite(evidence.get("airflow_cfm")) if isinstance(evidence, Mapping) else None
    if (
        available is None
        or available <= 0
        or not isinstance(evidence, Mapping)
        or evidence.get("status") != "VERIFIED_CATALOG_OPERATING_POINT"
        or _finite(evidence.get("value_inwg")) != available
        or evidence_airflow is None
        or not math.isclose(
            evidence_airflow, fan_result.design_airflow_cfm,
            rel_tol=1e-3, abs_tol=1.0,
        )
    ):
        return EspVerification(
            EspVerificationStatus.UNVERIFIED, None, required, None,
            ("verified equipment ESP evidence at the calculated fan airflow is unavailable or inconsistent",),
            scope,
        )
    margin = available - required
    status = (
        EspVerificationStatus.FAIL
        if required > available + tolerance_inwg
        else EspVerificationStatus.PASS
    )
    reasons = (
        ("complete modeled external circuit pressure exceeds available equipment ESP",)
        if status is EspVerificationStatus.FAIL else ()
    )
    return EspVerification(status, available, required, margin, reasons, scope)


def calculate_integrated_network(
    equipment: Mapping[str, Any], terminals: Sequence[NetworkTerminalInput],
    options: DuctDesignOptions, *, network_id: str | None = None,
    network_type: NetworkType = NetworkType.SUPPLY,
    airflow_tolerance_cfm: float = 1.0,
    esp_tolerance_inwg: float = 0.005,
) -> IntegratedNetworkResult:
    """Run dynamic airflow, sizing, critical-path pressure, and ESP verification."""
    network = build_network_from_equipment(
        equipment, terminals, network_id=network_id, network_type=network_type,
        airflow_tolerance_cfm=airflow_tolerance_cfm,
    )
    result = calculate_duct_network(
        network, options,
        validation_policy=NetworkValidationPolicy(
            absolute_tolerance_cfm=airflow_tolerance_cfm,
            relative_tolerance=0.0,
        ),
    )
    critical = analyze_critical_path(network, result)
    esp = verify_equipment_esp(equipment, critical, tolerance_inwg=esp_tolerance_inwg)
    legacy_k_segments = tuple(
        segment.segment_id for segment in network.segments if segment.fitting_k > 0
    )
    if legacy_k_segments:
        esp = replace(
            esp,
            status=EspVerificationStatus.UNVERIFIED,
            reasons=(
                *esp.reasons,
                "legacy aggregate ΣK lacks fitting-specific source and "
                "applicability evidence on segment(s): "
                + ", ".join(sorted(legacy_k_segments)),
            ),
        )
    equipment_airflow = _finite(equipment.get("rated_airflow_cfm", equipment.get("equipment_airflow_cfm")))
    assert equipment_airflow is not None
    allocated = result.calculated_airflow_cfm
    delta = equipment_airflow - allocated
    reconciliation = "MATCH" if abs(delta) <= airflow_tolerance_cfm else "UNALLOCATED"
    return IntegratedNetworkResult(
        equipment_id=str(equipment.get("selected_equipment_id") or equipment.get("equipment_id")),
        network=network, network_result=result, critical_path=critical,
        equipment_airflow_cfm=equipment_airflow, allocated_airflow_cfm=allocated,
        unallocated_airflow_cfm=max(delta, 0.0), airflow_reconciliation=reconciliation,
        esp_verification=esp,
    )


__all__ = [
    "EspVerification", "EspVerificationStatus", "IntegratedNetworkResult",
    "NetworkTerminalInput", "build_network_from_equipment", "calculate_integrated_network",
    "verify_equipment_esp",
    "verify_complete_system_esp",
]
