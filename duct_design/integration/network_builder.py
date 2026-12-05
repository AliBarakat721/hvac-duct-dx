"""Build an imperial :class:`DuctNetwork` from Phase 3.1 contracts (Phase 4).

This module is the single conversion boundary between the canonical SI contracts
and the existing imperial network engine. It reuses
``duct_design.network.DuctNetwork`` and friends; it does not define a second
network model.

Rules enforced here:

* Topology is explicit. Nothing is inferred from room count or geometry.
* Terminal airflow is explicit. It is taken from the specification or from an
  explicit Phase 3.1 ``DuctTerminalInput``; it is never split from room airflow.
* A room/terminal airflow mismatch is reported, never corrected silently.
* Missing required values produce errors and no network, rather than a partial
  network with invented numbers.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Mapping

from ..contracts.models import DiagnosticSeverity, DuctDesignDiagnostic, DuctDesignProject
from ..network.models import (
    DuctNetwork,
    DuctNetworkSegment,
    DuctNode,
    DuctTerminal,
    NetworkType,
    NodeType,
)
from .topology_spec import NetworkKind, NetworkSpec, NodeRole
from .units import m3s_to_cfm, m_to_ft, m_to_in

#: Relative tolerance when comparing summed terminal airflow to room airflow.
DEFAULT_AIRFLOW_TOLERANCE = 0.05

_ROLE_TO_NODE_TYPE = {
    NodeRole.SOURCE: NodeType.SOURCE,
    NodeRole.JUNCTION: NodeType.JUNCTION,
    NodeRole.TERMINAL: NodeType.TERMINAL,
    NodeRole.END: NodeType.END,
}

_KIND_TO_NETWORK_TYPE = {
    NetworkKind.SUPPLY: NetworkType.SUPPLY,
    NetworkKind.RETURN: NetworkType.RETURN,
}


@dataclass(frozen=True)
class NetworkBuildResult:
    """Outcome of translating a specification into a network."""

    network: DuctNetwork | None
    diagnostics: tuple[DuctDesignDiagnostic, ...]
    terminal_airflow_m3_s: Mapping[str, float]
    source_airflow_m3_s: float | None

    @property
    def is_valid(self) -> bool:
        return self.network is not None and not any(
            item.severity is DiagnosticSeverity.ERROR for item in self.diagnostics
        )


def _error(code: str, message: str, **kwargs) -> DuctDesignDiagnostic:
    return DuctDesignDiagnostic(code, DiagnosticSeverity.ERROR, message, **kwargs)


def _warning(code: str, message: str, **kwargs) -> DuctDesignDiagnostic:
    return DuctDesignDiagnostic(code, DiagnosticSeverity.WARNING, message, **kwargs)


def _duplicates(values: list[str]) -> set[str]:
    seen: set[str] = set()
    duplicates: set[str] = set()
    for value in values:
        if value in seen:
            duplicates.add(value)
        seen.add(value)
    return duplicates


def _resolve_terminal_airflow(
    spec: NetworkSpec, project: DuctDesignProject,
) -> tuple[dict[str, float], list[DuctDesignDiagnostic]]:
    """Resolve explicit terminal airflow without inventing or splitting values."""
    diagnostics: list[DuctDesignDiagnostic] = []
    contract_terminals = {item.terminal_id: item for item in project.terminals}
    resolved: dict[str, float] = {}
    for terminal in spec.terminals:
        if terminal.airflow_m3_s is not None:
            resolved[terminal.terminal_id] = float(terminal.airflow_m3_s)
            continue
        contract_terminal = contract_terminals.get(terminal.terminal_id)
        value = None
        if contract_terminal is not None and contract_terminal.design_airflow_m3_s is not None:
            value = contract_terminal.design_airflow_m3_s.value
        if value is None:
            diagnostics.append(_error(
                "missing_terminal_airflow",
                f"Terminal {terminal.terminal_id!r} has no explicit design airflow; "
                "room airflow is never divided among terminals.",
                terminal_id=terminal.terminal_id, room_id=terminal.room_id,
                suggested_action="State the terminal airflow in the specification or the contract.",
            ))
            continue
        resolved[terminal.terminal_id] = float(value)
    return resolved, diagnostics


def build_duct_network(
    project: DuctDesignProject,
    spec: NetworkSpec,
    *,
    airflow_tolerance: float = DEFAULT_AIRFLOW_TOLERANCE,
) -> NetworkBuildResult:
    """Translate ``spec`` plus the Phase 3.1 ``project`` into a ``DuctNetwork``."""
    diagnostics: list[DuctDesignDiagnostic] = []
    rooms = {room.room_id: room for room in project.rooms}

    for duplicate in sorted(_duplicates([node.node_id for node in spec.nodes])):
        diagnostics.append(_error("duplicate_node_id", f"Node {duplicate!r} is duplicated."))
    for duplicate in sorted(_duplicates([segment.segment_id for segment in spec.segments])):
        diagnostics.append(_error("duplicate_segment_id", f"Segment {duplicate!r} is duplicated."))
    for duplicate in sorted(_duplicates([item.terminal_id for item in spec.terminals])):
        diagnostics.append(_error("duplicate_terminal_id", f"Terminal {duplicate!r} is duplicated."))

    nodes = {node.node_id: node for node in spec.nodes}
    source = nodes.get(spec.source_node_id)
    if source is None:
        diagnostics.append(_error(
            "unknown_source_node", f"Source node {spec.source_node_id!r} is not defined."))
    elif source.role is not NodeRole.SOURCE:
        diagnostics.append(_error(
            "source_node_not_source", f"Node {source.node_id!r} is not a SOURCE node."))

    for segment in spec.segments:
        for endpoint in (segment.start_node_id, segment.end_node_id):
            if endpoint not in nodes:
                diagnostics.append(_error(
                    "unknown_segment_endpoint",
                    f"Segment {segment.segment_id!r} references unknown node {endpoint!r}.",
                ))
    for terminal in spec.terminals:
        node = nodes.get(terminal.node_id)
        if node is None:
            diagnostics.append(_error(
                "unknown_terminal_node",
                f"Terminal {terminal.terminal_id!r} references unknown node {terminal.node_id!r}.",
                terminal_id=terminal.terminal_id))
        elif node.role is not NodeRole.TERMINAL:
            diagnostics.append(_error(
                "terminal_node_not_terminal",
                f"Node {node.node_id!r} for terminal {terminal.terminal_id!r} is not a TERMINAL node.",
                terminal_id=terminal.terminal_id))
        if terminal.room_id is not None and terminal.room_id not in rooms:
            diagnostics.append(_error(
                "unknown_terminal_room",
                f"Terminal {terminal.terminal_id!r} references unknown room {terminal.room_id!r}.",
                terminal_id=terminal.terminal_id, room_id=terminal.room_id))

    resolved, airflow_diagnostics = _resolve_terminal_airflow(spec, project)
    diagnostics.extend(airflow_diagnostics)

    # Report room/terminal airflow balance; never adjust either side.
    by_room: dict[str, float] = defaultdict(float)
    terminals_per_room: dict[str, int] = defaultdict(int)
    for terminal in spec.terminals:
        if terminal.room_id is None or terminal.terminal_id not in resolved:
            continue
        by_room[terminal.room_id] += resolved[terminal.terminal_id]
        terminals_per_room[terminal.room_id] += 1
    for room in project.rooms:
        if room.supply_airflow_m3_s is None:
            continue
        assigned = by_room.get(room.room_id, 0.0)
        if terminals_per_room.get(room.room_id, 0) == 0:
            diagnostics.append(_warning(
                "room_without_terminal",
                f"Room {room.room_id!r} has supply airflow but no terminal in this network.",
                room_id=room.room_id))
            continue
        supply = room.supply_airflow_m3_s.value
        if supply <= 0:
            continue
        deviation = abs(assigned - supply) / supply
        if deviation > airflow_tolerance:
            diagnostics.append(_warning(
                "room_terminal_airflow_mismatch",
                f"Room {room.room_id!r} supply {supply:.6g} m\u00b3/s differs from assigned "
                f"terminal airflow {assigned:.6g} m\u00b3/s by {deviation:.1%}.",
                room_id=room.room_id,
                suggested_action="Confirm the terminal schedule; the contract does not rebalance it.",
            ))

    if any(item.severity is DiagnosticSeverity.ERROR for item in diagnostics):
        return NetworkBuildResult(None, tuple(diagnostics), resolved, None)

    network = DuctNetwork(
        network_id=spec.network_id,
        network_type=_KIND_TO_NETWORK_TYPE[spec.kind],
        nodes=tuple(
            DuctNode(node.node_id, _ROLE_TO_NODE_TYPE[node.role], node.name)
            for node in spec.nodes
        ),
        segments=tuple(
            DuctNetworkSegment(
                segment_id=segment.segment_id,
                start_node_id=segment.start_node_id,
                end_node_id=segment.end_node_id,
                length_ft=m_to_ft(segment.length_m),
                airflow_cfm=(m3s_to_cfm(segment.airflow_m3_s)
                             if segment.airflow_m3_s is not None else None),
                width_in=(m_to_in(segment.width_m) if segment.width_m is not None else None),
                height_in=(m_to_in(segment.height_m) if segment.height_m is not None else None),
                fitting_k=segment.fitting_k,
            )
            for segment in spec.segments
        ),
        terminals=tuple(
            DuctTerminal(
                terminal_id=terminal.terminal_id,
                node_id=terminal.node_id,
                required_airflow_cfm=m3s_to_cfm(resolved[terminal.terminal_id]),
                room_id=terminal.room_id,
            )
            for terminal in spec.terminals
        ),
        source_node_id=spec.source_node_id,
        source_airflow_cfm=(m3s_to_cfm(spec.source_airflow_m3_s)
                            if spec.source_airflow_m3_s is not None else None),
        sink_node_id=spec.sink_node_id,
    )
    return NetworkBuildResult(network, tuple(diagnostics), resolved, spec.source_airflow_m3_s)


__all__ = ["DEFAULT_AIRFLOW_TOLERANCE", "NetworkBuildResult", "build_duct_network"]
