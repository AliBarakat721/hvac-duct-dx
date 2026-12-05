"""Qt-independent Phase 3.1 engineering contracts.

The contracts are deliberately limited to integration and validation inputs. They
are not a duct-network solver and do not claim that sizing or fan calculations
have run.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any, Mapping

CONTRACT_VERSION = "duct-design/v1"


class DiagnosticSeverity(StrEnum):
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


class ValueSource(StrEnum):
    HAP_IMPORT = "hap_import"
    USER_INPUT = "user_input"
    USER_OVERRIDE = "user_override"
    CALCULATED = "calculated"
    DEFAULT_ASSUMPTION = "default_assumption"


@dataclass(frozen=True)
class DuctDesignDiagnostic:
    code: str
    severity: DiagnosticSeverity
    message: str
    room_id: str | None = None
    terminal_id: str | None = None
    source_reference: str | None = None
    suggested_action: str | None = None

    def __post_init__(self) -> None:
        if not self.code.strip() or not self.message.strip():
            raise ValueError("Diagnostic code and message are required.")

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "severity": self.severity.value,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DuctDesignDiagnostic":
        return cls(
            code=str(data["code"]), severity=DiagnosticSeverity(data["severity"]),
            message=str(data["message"]), room_id=data.get("room_id"),
            terminal_id=data.get("terminal_id"), source_reference=data.get("source_reference"),
            suggested_action=data.get("suggested_action"),
        )


@dataclass(frozen=True)
class DuctDesignValue:
    """A canonical value with preserved source and optional override metadata."""

    value: float
    unit: str
    source: ValueSource
    raw_value: Any = None
    raw_unit: str | None = None
    source_report: str | None = None
    source_section: str | None = None
    source_line: int | None = None
    room_id: str | None = None
    override_reason: str | None = None
    revision_id: str | None = None

    def __post_init__(self) -> None:
        if not math.isfinite(self.value):
            raise ValueError("Engineering values must be finite.")
        if not self.unit.strip():
            raise ValueError("Engineering value unit is required.")

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["source"] = self.source.value
        return result

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DuctDesignValue":
        return cls(**{**data, "source": ValueSource(data["source"])})


@dataclass(frozen=True)
class DuctDesignRoomInput:
    room_id: str
    room_name: str
    system_id: str | None = None
    zone_id: str | None = None
    area_m2: DuctDesignValue | None = None
    volume_m3: DuctDesignValue | None = None
    sensible_cooling_w: DuctDesignValue | None = None
    latent_cooling_w: DuctDesignValue | None = None
    total_cooling_w: DuctDesignValue | None = None
    heating_w: DuctDesignValue | None = None
    supply_airflow_m3_s: DuctDesignValue | None = None
    outdoor_airflow_m3_s: DuctDesignValue | None = None
    imported_supply_airflow_m3_s: DuctDesignValue | None = None
    imported_outdoor_airflow_m3_s: DuctDesignValue | None = None
    provenance: Mapping[str, Any] = field(default_factory=dict)
    diagnostics: tuple[DuctDesignDiagnostic, ...] = ()

    def __post_init__(self) -> None:
        if not self.room_id.strip() or not self.room_name.strip():
            raise ValueError("Room ID and room name are required.")

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        for key in (
            "area_m2", "volume_m3", "sensible_cooling_w", "latent_cooling_w",
            "total_cooling_w", "heating_w", "supply_airflow_m3_s",
            "outdoor_airflow_m3_s", "imported_supply_airflow_m3_s",
            "imported_outdoor_airflow_m3_s",
        ):
            result[key] = getattr(self, key).to_dict() if getattr(self, key) else None
        result["diagnostics"] = [item.to_dict() for item in self.diagnostics]
        return result

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DuctDesignRoomInput":
        value_fields = (
            "area_m2", "volume_m3", "sensible_cooling_w", "latent_cooling_w",
            "total_cooling_w", "heating_w", "supply_airflow_m3_s",
            "outdoor_airflow_m3_s", "imported_supply_airflow_m3_s",
            "imported_outdoor_airflow_m3_s",
        )
        values = {key: DuctDesignValue.from_dict(data[key]) if data.get(key) else None for key in value_fields}
        return cls(
            room_id=str(data["room_id"]), room_name=str(data["room_name"]),
            system_id=data.get("system_id"), zone_id=data.get("zone_id"), **values,
            provenance=dict(data.get("provenance", {})),
            diagnostics=tuple(DuctDesignDiagnostic.from_dict(item) for item in data.get("diagnostics", [])),
        )


@dataclass(frozen=True)
class DuctTerminalInput:
    terminal_id: str
    room_id: str | None = None
    terminal_type: str | None = None
    design_airflow_m3_s: DuctDesignValue | None = None
    assignment_source: ValueSource | None = None
    provenance: Mapping[str, Any] = field(default_factory=dict)
    diagnostics: tuple[DuctDesignDiagnostic, ...] = ()

    @property
    def assignment_status(self) -> str:
        return "assigned" if self.room_id and self.design_airflow_m3_s else "unassigned"

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["assignment_source"] = self.assignment_source.value if self.assignment_source else None
        result["design_airflow_m3_s"] = self.design_airflow_m3_s.to_dict() if self.design_airflow_m3_s else None
        result["diagnostics"] = [item.to_dict() for item in self.diagnostics]
        return result

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DuctTerminalInput":
        return cls(
            terminal_id=str(data["terminal_id"]), room_id=data.get("room_id"),
            terminal_type=data.get("terminal_type"),
            design_airflow_m3_s=(DuctDesignValue.from_dict(data["design_airflow_m3_s"])
                                 if data.get("design_airflow_m3_s") else None),
            assignment_source=(ValueSource(data["assignment_source"])
                               if data.get("assignment_source") else None),
            provenance=dict(data.get("provenance", {})),
            diagnostics=tuple(DuctDesignDiagnostic.from_dict(item) for item in data.get("diagnostics", [])),
        )


@dataclass(frozen=True)
class DuctDesignOptions:
    """Versioned design assumptions, each with an explicit unit.

    ``None`` means "no assumption was made". The contract never supplies an
    implicit engineering default: a downstream solver must either receive an
    explicit value here or report the assumption as missing. ``values`` is kept
    for forward-compatible extension and is not interpreted by Phase 3.1.
    """

    contract_version: str = CONTRACT_VERSION
    #: Target friction rate in Pa per metre of duct.
    default_friction_rate_pa_per_m: float | None = None
    #: Upper velocity limit in metres per second.
    default_max_velocity_m_s: float | None = None
    #: Allowed relative deviation between room and terminal airflow (ratio).
    terminal_airflow_tolerance_ratio: float | None = None
    values: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in (
            "default_friction_rate_pa_per_m",
            "default_max_velocity_m_s",
            "terminal_airflow_tolerance_ratio",
        ):
            value = getattr(self, name)
            if value is None:
                continue
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_version": self.contract_version,
            "default_friction_rate_pa_per_m": self.default_friction_rate_pa_per_m,
            "default_max_velocity_m_s": self.default_max_velocity_m_s,
            "terminal_airflow_tolerance_ratio": self.terminal_airflow_tolerance_ratio,
            "values": dict(self.values),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DuctDesignOptions":
        return cls(
            contract_version=str(data.get("contract_version", CONTRACT_VERSION)),
            default_friction_rate_pa_per_m=data.get("default_friction_rate_pa_per_m"),
            default_max_velocity_m_s=data.get("default_max_velocity_m_s"),
            terminal_airflow_tolerance_ratio=data.get("terminal_airflow_tolerance_ratio"),
            values=dict(data.get("values", {})),
        )


@dataclass(frozen=True)
class DuctDesignProject:
    project_id: str
    source_room_result_reference: str | None
    rooms: tuple[DuctDesignRoomInput, ...]
    terminals: tuple[DuctTerminalInput, ...] = ()
    design_options: DuctDesignOptions = field(default_factory=DuctDesignOptions)
    diagnostics: tuple[DuctDesignDiagnostic, ...] = ()
    contract_version: str = CONTRACT_VERSION
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "contract_version": self.contract_version,
            "source_room_result_reference": self.source_room_result_reference,
            "rooms": [item.to_dict() for item in self.rooms],
            "terminals": [item.to_dict() for item in self.terminals],
            "design_options": self.design_options.to_dict(),
            "diagnostics": [item.to_dict() for item in self.diagnostics],
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DuctDesignProject":
        return cls(
            project_id=str(data["project_id"]), contract_version=str(data.get("contract_version", "")),
            source_room_result_reference=data.get("source_room_result_reference"),
            rooms=tuple(DuctDesignRoomInput.from_dict(item) for item in data.get("rooms", [])),
            terminals=tuple(DuctTerminalInput.from_dict(item) for item in data.get("terminals", [])),
            design_options=DuctDesignOptions.from_dict(data.get("design_options", {})),
            diagnostics=tuple(DuctDesignDiagnostic.from_dict(item) for item in data.get("diagnostics", [])),
            metadata=dict(data.get("metadata", {})),
        )


@dataclass(frozen=True)
class DuctDesignResult:
    project: DuctDesignProject
    validation_status: str
    diagnostics: tuple[DuctDesignDiagnostic, ...] = ()
    calculation_status: str = "not_run"
    contract_version: str = CONTRACT_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract": self.contract_version,
            "validation_status": self.validation_status,
            "calculation_status": self.calculation_status,
            "project": self.project.to_dict(),
            "diagnostics": [item.to_dict() for item in self.diagnostics],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DuctDesignResult":
        contract = str(data.get("contract", ""))
        if contract != CONTRACT_VERSION:
            raise ValueError(f"Unsupported duct-design contract {contract!r}.")
        return cls(
            project=DuctDesignProject.from_dict(data["project"]),
            validation_status=str(data["validation_status"]),
            diagnostics=tuple(DuctDesignDiagnostic.from_dict(item) for item in data.get("diagnostics", [])),
            calculation_status=str(data.get("calculation_status", "not_run")),
            contract_version=contract,
        )
