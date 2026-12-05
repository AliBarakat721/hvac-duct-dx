"""Explicit duct-network topology specification (Phase 4).

Phase 3.1 deliberately does not invent a network. Phase 4 adds topology as an
*explicit input*: the caller states the nodes, segments, and terminal
connections. Nothing here is inferred from room position, room count, or cooling
load.

All geometry and airflow in the specification are SI (m, m\u00b3/s, K unitless),
matching the Phase 2/3.1 contracts. Conversion to the imperial engine happens in
:mod:`duct_design.integration.network_builder`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Mapping


class NodeRole(StrEnum):
    SOURCE = "SOURCE"
    JUNCTION = "JUNCTION"
    TERMINAL = "TERMINAL"
    END = "END"


class NetworkKind(StrEnum):
    SUPPLY = "SUPPLY"
    RETURN = "RETURN"


def _finite(name: str, value: float) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise TypeError(f"{name} must be a real number, got {type(value).__name__}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite, got {number!r}")
    return number


@dataclass(frozen=True)
class NodeSpec:
    node_id: str
    role: NodeRole
    name: str | None = None

    def __post_init__(self) -> None:
        if not self.node_id.strip():
            raise ValueError("Node ID is required.")

    def to_dict(self) -> dict[str, Any]:
        return {"node_id": self.node_id, "role": self.role.value, "name": self.name}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "NodeSpec":
        return cls(str(data["node_id"]), NodeRole(data["role"]), data.get("name"))


@dataclass(frozen=True)
class SegmentSpec:
    """A directed duct segment. ``length_m`` and optional section size are SI."""

    segment_id: str
    start_node_id: str
    end_node_id: str
    length_m: float
    fitting_k: float = 0.0
    width_m: float | None = None
    height_m: float | None = None
    airflow_m3_s: float | None = None

    def __post_init__(self) -> None:
        if not self.segment_id.strip():
            raise ValueError("Segment ID is required.")
        if not self.start_node_id.strip() or not self.end_node_id.strip():
            raise ValueError("Segment endpoints are required.")
        if _finite("length_m", self.length_m) <= 0:
            raise ValueError("Segment length must be positive.")
        if _finite("fitting_k", self.fitting_k) < 0:
            raise ValueError("Fitting K must be non-negative.")
        if self.airflow_m3_s is not None and _finite("airflow_m3_s", self.airflow_m3_s) < 0:
            raise ValueError("Segment airflow must be non-negative.")
        for name in ("width_m", "height_m"):
            value = getattr(self, name)
            if value is not None and _finite(name, value) <= 0:
                raise ValueError(f"{name} must be positive when supplied.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "start_node_id": self.start_node_id,
            "end_node_id": self.end_node_id,
            "length_m": self.length_m,
            "fitting_k": self.fitting_k,
            "width_m": self.width_m,
            "height_m": self.height_m,
            "airflow_m3_s": self.airflow_m3_s,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SegmentSpec":
        return cls(
            str(data["segment_id"]), str(data["start_node_id"]), str(data["end_node_id"]),
            float(data["length_m"]), float(data.get("fitting_k", 0.0)),
            data.get("width_m"), data.get("height_m"), data.get("airflow_m3_s"),
        )


@dataclass(frozen=True)
class TerminalSpec:
    """A terminal connection. Airflow is explicit; it is never split from a room.

    When ``airflow_m3_s`` is ``None`` the builder looks for an explicit value in
    the Phase 3.1 contract (``DuctTerminalInput.design_airflow_m3_s``). If none
    exists the terminal is reported as an error; no value is invented.
    """

    terminal_id: str
    node_id: str
    room_id: str | None = None
    airflow_m3_s: float | None = None
    terminal_type: str | None = None

    def __post_init__(self) -> None:
        if not self.terminal_id.strip() or not self.node_id.strip():
            raise ValueError("Terminal ID and node ID are required.")
        if self.airflow_m3_s is not None and _finite("airflow_m3_s", self.airflow_m3_s) < 0:
            raise ValueError("Terminal airflow must be non-negative.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "terminal_id": self.terminal_id,
            "node_id": self.node_id,
            "room_id": self.room_id,
            "airflow_m3_s": self.airflow_m3_s,
            "terminal_type": self.terminal_type,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "TerminalSpec":
        return cls(
            str(data["terminal_id"]), str(data["node_id"]), data.get("room_id"),
            data.get("airflow_m3_s"), data.get("terminal_type"),
        )


@dataclass(frozen=True)
class NetworkSpec:
    """One independent supply or return network, stated explicitly."""

    network_id: str
    kind: NetworkKind
    source_node_id: str
    nodes: tuple[NodeSpec, ...]
    segments: tuple[SegmentSpec, ...]
    terminals: tuple[TerminalSpec, ...] = ()
    source_airflow_m3_s: float | None = None
    sink_node_id: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.network_id.strip() or not self.source_node_id.strip():
            raise ValueError("Network ID and source node ID are required.")
        if self.source_airflow_m3_s is not None and _finite(
                "source_airflow_m3_s", self.source_airflow_m3_s) < 0:
            raise ValueError("Source airflow must be non-negative.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "network_id": self.network_id,
            "kind": self.kind.value,
            "source_node_id": self.source_node_id,
            "source_airflow_m3_s": self.source_airflow_m3_s,
            "sink_node_id": self.sink_node_id,
            "nodes": [item.to_dict() for item in self.nodes],
            "segments": [item.to_dict() for item in self.segments],
            "terminals": [item.to_dict() for item in self.terminals],
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "NetworkSpec":
        return cls(
            network_id=str(data["network_id"]),
            kind=NetworkKind(data["kind"]),
            source_node_id=str(data["source_node_id"]),
            nodes=tuple(NodeSpec.from_dict(item) for item in data.get("nodes", [])),
            segments=tuple(SegmentSpec.from_dict(item) for item in data.get("segments", [])),
            terminals=tuple(TerminalSpec.from_dict(item) for item in data.get("terminals", [])),
            source_airflow_m3_s=data.get("source_airflow_m3_s"),
            sink_node_id=data.get("sink_node_id"),
            metadata=dict(data.get("metadata", {})),
        )


__all__ = [
    "NetworkKind",
    "NetworkSpec",
    "NodeRole",
    "NodeSpec",
    "SegmentSpec",
    "TerminalSpec",
]
