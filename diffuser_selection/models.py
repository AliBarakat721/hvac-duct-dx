"""Typed Phase 4 diffuser selection contracts."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Mapping


class DiffuserSelectionStatus(StrEnum):
    SELECTED = "selected"
    PRELIMINARY = "preliminary"
    NO_CANDIDATE = "no_candidate"
    INVALID_REQUEST = "invalid_request"
    AIRFLOW_MISMATCH = "airflow_mismatch"


@dataclass(frozen=True)
class DiffuserSelectionRequest:
    """Selection inputs with explicit equipment/room airflow separation."""

    room_id: str
    equipment_id: str
    room_airflow_cfm: float
    equipment_airflow_cfm: float
    diffuser_type: str = "supply"
    catalog_id: str | None = None
    family: str | None = None
    quantity: int = 1
    max_nc: float | None = None
    max_pressure_drop_inwg: float | None = None
    required_throw_ft: float | None = None
    neck_size: str | None = None
    allow_additional_diffusers: bool = True
    max_quantity: int = 8
    tolerance_cfm: float = 1.0
    metadata: Mapping[str, Any] = field(default_factory=dict)
    # Appended to preserve the positional order of the pre-existing request API.
    pressure_basis: str = "total"
    pressure_limit_mode: str | None = None


@dataclass(frozen=True)
class DiffuserSelectionResult:
    """One auditable diffuser decision or a structured rejection."""

    status: DiffuserSelectionStatus
    room_id: str
    equipment_id: str
    catalog_id: str | None
    catalog_version: str | None
    model_id: str | None
    family: str | None
    quantity: int
    room_airflow_cfm: float
    equipment_airflow_cfm: float
    airflow_per_diffuser_cfm: float | None
    catalog_airflow_cfm: float | None
    neck_size: str | None
    throw_max_ft: float | None
    pressure_drop_inwg: float | None
    nc_numeric: float | None
    warnings: tuple[str, ...] = ()
    rejection_reasons: tuple[str, ...] = ()
    provenance: Mapping[str, Any] = field(default_factory=dict)
    candidate: Mapping[str, Any] = field(default_factory=dict)
    input_fingerprint: str | None = None
    result_fingerprint: str | None = None
    dependency_status: str = "CURRENT"
    dependency_reason: str | None = None
    dependency_revisions: Mapping[str, int] = field(default_factory=dict)

    @property
    def selected(self) -> bool:
        return self.status is DiffuserSelectionStatus.SELECTED

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "room_id": self.room_id,
            "equipment_id": self.equipment_id,
            "catalog_id": self.catalog_id,
            "catalog_version": self.catalog_version,
            "model_id": self.model_id,
            "family": self.family,
            "quantity": self.quantity,
            "room_airflow_cfm": self.room_airflow_cfm,
            "equipment_airflow_cfm": self.equipment_airflow_cfm,
            "airflow_per_diffuser_cfm": self.airflow_per_diffuser_cfm,
            "catalog_airflow_cfm": self.catalog_airflow_cfm,
            "neck_size": self.neck_size,
            "throw_max_ft": self.throw_max_ft,
            "pressure_drop_inwg": self.pressure_drop_inwg,
            "nc_numeric": self.nc_numeric,
            "warnings": list(self.warnings),
            "rejection_reasons": list(self.rejection_reasons),
            "provenance": dict(self.provenance),
            "candidate": dict(self.candidate),
            "input_fingerprint": self.input_fingerprint,
            "result_fingerprint": self.result_fingerprint,
            "dependency_status": self.dependency_status,
            "dependency_reason": self.dependency_reason,
            "dependency_revisions": dict(self.dependency_revisions),
        }
