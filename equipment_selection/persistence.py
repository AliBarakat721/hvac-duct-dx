"""Persisted, confirmed equipment selections.

A confirmed selection is the user's decision, not a transient search result. It
records the catalog identity and version it was made against, the requirement it
satisfied, the policy version in force, the engineering comparison, the
provenance of the catalog row, and the confirmation state. That is enough to
reopen a project, show exactly what was chosen and why, and detect when a later
catalog update or room change means the decision should be revalidated.

A confirmed selection is never silently replaced. Staleness is reported; the
user decides.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Mapping

SELECTION_SCHEMA_VERSION = 2

def available_esp_evidence_is_valid(value: Any, provenance: Mapping[str, Any] | None) -> bool:
    """Validate exact or bracket-interpolated catalog ESP evidence.

    Interpolated operating points are accepted only when both airflow and
    cooling values are traceable to exact catalog rows or finite bracketing
    rows at one shared target ESP. No extrapolated values are accepted.
    """
    import math
    import re

    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
        or float(value) < 0
        or not isinstance(provenance, Mapping)
    ):
        return False
    try:
        recorded = float(provenance.get("value_inwg"))
    except (TypeError, ValueError, OverflowError):
        return False
    if not math.isclose(recorded, float(value), rel_tol=0.0, abs_tol=1e-9):
        return False
    status = provenance.get("status")
    evidence = provenance.get("operating_point_evidence")
    if status == "VERIFIED_CATALOG_OPERATING_POINT" and evidence is None:
        # Preserve the pre-existing exact-point contract for legacy projects.
        # Fan routing/export boundaries may impose additional catalog identity
        # checks where their acceptance policy requires them.
        return True
    if status not in {
        "VERIFIED_CATALOG_OPERATING_POINT",
        "INTERPOLATED_CATALOG_OPERATING_POINT",
    }:
        return False
    if not all(
        isinstance(provenance.get(key), str) and provenance.get(key, "").strip()
        for key in ("source", "catalog_id", "catalog_version")
    ):
        return False
    digest = provenance.get("catalog_sha256")
    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-fA-F]{64}", digest) is None:
        return False
    if not isinstance(evidence, Mapping):
        return False
    if status == "VERIFIED_CATALOG_OPERATING_POINT":
        return (
            evidence.get("status") == "CATALOG_EXACT"
            and _valid_operating_point_detail(evidence, float(value))
        )
    return (
        evidence.get("status") == "INTERPOLATED"
        and _valid_operating_point_detail(evidence, float(value))
    )


def _valid_operating_point_detail(evidence: Mapping[str, Any], target_esp: float) -> bool:
    import math

    try:
        target = float(evidence.get("target_esp_inwg"))
        outdoor = float(evidence.get("outdoor_db_c"))
    except (TypeError, ValueError, OverflowError):
        return False
    if (
        not math.isclose(target, target_esp, rel_tol=0.0, abs_tol=1e-9)
        or not math.isfinite(outdoor)
        or not isinstance(evidence.get("fan_speed"), str)
        or not evidence.get("fan_speed", "").strip()
    ):
        return False

    def valid_table(table: Any, value_key: str, count: int) -> bool:
        if not isinstance(table, Mapping):
            return False
        method = table.get("method")
        try:
            lower = float(table.get("lower_esp_inwg"))
            upper = float(table.get("upper_esp_inwg"))
            result = float(table.get(value_key))
        except (TypeError, ValueError, OverflowError):
            return False
        if not all(math.isfinite(v) for v in (lower, upper, result)):
            return False
        if method == "catalog_exact":
            source_values = table.get("source_values")
            if not (
                math.isclose(lower, target, rel_tol=0.0, abs_tol=1e-6)
                and math.isclose(upper, target, rel_tol=0.0, abs_tol=1e-6)
                and isinstance(source_values, (list, tuple))
                and len(source_values) == count
                and all(
                    isinstance(v, (int, float)) and not isinstance(v, bool)
                    and math.isfinite(float(v)) for v in source_values
                )
                and math.isclose(result, float(source_values[0]), rel_tol=1e-9, abs_tol=1e-6)
            ):
                return False
            if count == 2:
                try:
                    sensible = float(table.get("sensible_capacity_btuh"))
                except (TypeError, ValueError, OverflowError):
                    return False
                return math.isclose(sensible, float(source_values[1]), rel_tol=1e-9, abs_tol=1e-6)
            return True
        if method == "linear_bracketed":
            low_values = table.get("lower_source_values")
            high_values = table.get("upper_source_values")
            try:
                fraction = float(table.get("interpolation_fraction"))
            except (TypeError, ValueError, OverflowError):
                return False
            if not (
                lower < target < upper
                and upper > lower
                and 0.0 < fraction < 1.0
                and math.isclose(
                    fraction, (target - lower) / (upper - lower),
                    rel_tol=1e-9, abs_tol=1e-9,
                )
                and isinstance(low_values, (list, tuple))
                and isinstance(high_values, (list, tuple))
                and len(low_values) == count
                and len(high_values) == count
                and all(
                    isinstance(v, (int, float)) and not isinstance(v, bool)
                    and math.isfinite(float(v))
                    for v in (*low_values, *high_values)
                )
            ):
                return False
            interpolated = tuple(
                float(low) + fraction * (float(high) - float(low))
                for low, high in zip(low_values, high_values)
            )
            if not math.isclose(result, interpolated[0], rel_tol=1e-9, abs_tol=1e-6):
                return False
            if count == 2:
                try:
                    sensible = float(table.get("sensible_capacity_btuh"))
                except (TypeError, ValueError, OverflowError):
                    return False
                return math.isclose(sensible, interpolated[1], rel_tol=1e-9, abs_tol=1e-6)
            return True
        return False

    airflow = evidence.get("airflow")
    cooling = evidence.get("cooling")
    try:
        airflow_value = float(airflow.get("airflow_cfm")) if isinstance(airflow, Mapping) else math.nan
        total_capacity = float(cooling.get("total_capacity_btuh")) if isinstance(cooling, Mapping) else math.nan
        sensible_capacity = float(cooling.get("sensible_capacity_btuh")) if isinstance(cooling, Mapping) else math.nan
    except (TypeError, ValueError, OverflowError):
        return False
    return (
        math.isfinite(airflow_value) and airflow_value > 0
        and math.isfinite(total_capacity) and total_capacity > 0
        and math.isfinite(sensible_capacity) and sensible_capacity >= 0
        and valid_table(airflow, "airflow_cfm", 1)
        and valid_table(cooling, "total_capacity_btuh", 2)
    )




class SelectionStaleness(StrEnum):
    """Why a saved selection may need attention."""

    CURRENT = "current"
    CATALOG_MISSING = "catalog_missing"
    CATALOG_VERSION_CHANGED = "catalog_version_changed"
    RECORD_MISSING = "record_missing"
    REQUIREMENT_CHANGED = "requirement_changed"
    NO_LONGER_COMPATIBLE = "no_longer_compatible"
    NEEDS_REVALIDATION = "needs_revalidation"


@dataclass(frozen=True)
class ConfirmedSelection:
    """One user-confirmed equipment assignment for a room or system."""

    selection_id: str
    room_id: str
    room_name: str
    system_id: str
    quantity: int
    catalog_id: str
    catalog_version: str
    catalog_name: str
    catalog_sha256: str
    manufacturer: str | None
    model: str
    equipment_id: str
    category: str | None
    required_total_capacity_btuh: float
    required_sensible_capacity_btuh: float | None
    required_heating_capacity_btuh: float | None
    required_airflow_cfm: float | None
    catalog_total_capacity_btuh: float | None
    catalog_sensible_capacity_btuh: float | None
    catalog_airflow_cfm: float | None
    catalog_max_esp_inwg: float | None
    available_esp_inwg: float | None
    status: str
    warnings: tuple[str, ...]
    ranking_explanation: str
    policy_version: str
    confirmed_at_utc: str
    confirmed_by: str
    design_conditions: Mapping[str, Any] = field(default_factory=dict)
    configuration: Mapping[str, Any] = field(default_factory=dict)
    provenance: Mapping[str, Any] = field(default_factory=dict)
    available_esp_provenance: Mapping[str, Any] = field(default_factory=dict)
    required_esp_provenance: Mapping[str, Any] = field(default_factory=dict)
    requirement_snapshot: Mapping[str, Any] = field(default_factory=dict)
    catalog_record: Mapping[str, Any] = field(default_factory=dict)
    schema_version: int = SELECTION_SCHEMA_VERSION
    input_fingerprint: str | None = None
    result_fingerprint: str | None = None
    dependency_status: str = "CURRENT"
    dependency_reason: str | None = None
    dependency_revisions: Mapping[str, int] = field(default_factory=dict)

    @property
    def key(self) -> tuple[str, str]:
        return (self.system_id, self.room_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "selection_id": self.selection_id,
            "room_id": self.room_id,
            "room_name": self.room_name,
            "system_id": self.system_id,
            "quantity": self.quantity,
            "catalog_id": self.catalog_id,
            "catalog_version": self.catalog_version,
            "catalog_name": self.catalog_name,
            "catalog_sha256": self.catalog_sha256,
            "manufacturer": self.manufacturer,
            "model": self.model,
            "equipment_id": self.equipment_id,
            "category": self.category,
            "required_total_capacity_btuh": self.required_total_capacity_btuh,
            "required_sensible_capacity_btuh": self.required_sensible_capacity_btuh,
            "required_heating_capacity_btuh": self.required_heating_capacity_btuh,
            "required_airflow_cfm": self.required_airflow_cfm,
            "catalog_total_capacity_btuh": self.catalog_total_capacity_btuh,
            "catalog_sensible_capacity_btuh": self.catalog_sensible_capacity_btuh,
            "catalog_airflow_cfm": self.catalog_airflow_cfm,
            "catalog_max_esp_inwg": self.catalog_max_esp_inwg,
            "available_esp_inwg": self.available_esp_inwg,
            "status": self.status,
            "warnings": list(self.warnings),
            "ranking_explanation": self.ranking_explanation,
            "policy_version": self.policy_version,
            "confirmed_at_utc": self.confirmed_at_utc,
            "confirmed_by": self.confirmed_by,
            "design_conditions": dict(self.design_conditions),
            "configuration": dict(self.configuration),
            "provenance": dict(self.provenance),
            "available_esp_provenance": dict(self.available_esp_provenance),
            "required_esp_provenance": dict(self.required_esp_provenance),
            "requirement_snapshot": dict(self.requirement_snapshot),
            "catalog_record": dict(self.catalog_record),
            "input_fingerprint": self.input_fingerprint,
            "result_fingerprint": self.result_fingerprint,
            "dependency_status": self.dependency_status,
            "dependency_reason": self.dependency_reason,
            "dependency_revisions": dict(self.dependency_revisions),
        }

    def downstream_contract(self) -> dict[str, Any]:
        """The stable hand-off to later phases (duct design, CAD, reports).

        Rated airflow is an explicit input here. Downstream code must use
        ``rated_airflow_cfm`` and must never substitute the room load or an
        airflow estimate for it.
        """
        record = dict(self.catalog_record or {})
        connections = {
            "refrigerant_liquid_line_in": record.get("liquid_line_in"),
            "refrigerant_gas_line_in": record.get("gas_line_in"),
            "duct_supply": record.get("supply_connection"),
            "duct_return": record.get("return_connection"),
        }
        return {
            "selection_id": self.selection_id,
            "room_id": self.room_id,
            "system_id": self.system_id,
            "quantity": self.quantity,
            "selected_equipment_id": self.equipment_id,
            "model": self.model,
            "manufacturer": self.manufacturer,
            "category": self.category,
            "rated_airflow_cfm": self.catalog_airflow_cfm,
            "available_esp_inwg": (
                self.available_esp_inwg
                if (
                    (
                        self.available_esp_provenance.get("status")
                        == "VERIFIED_CATALOG_OPERATING_POINT"
                        and "operating_point_evidence" not in self.available_esp_provenance
                        and self.available_esp_provenance.get("value_inwg")
                        == self.available_esp_inwg
                    )
                    or available_esp_evidence_is_valid(
                        self.available_esp_inwg, self.available_esp_provenance
                    )
                )
                else None
            ),
            "available_esp_provenance": dict(self.available_esp_provenance),
            "catalog_max_esp_inwg": self.catalog_max_esp_inwg,
            "required_esp_inwg": self.design_conditions.get("required_esp_inwg"),
            "required_esp_provenance": dict(self.required_esp_provenance),
            "supply_connection": {
                "duct": connections["duct_supply"],
                "catalogued": connections["duct_supply"] is not None,
            },
            "return_connection": {
                "duct": connections["duct_return"],
                "catalogued": connections["duct_return"] is not None,
            },
            "refrigerant_connections": {
                "liquid_line_in": connections["refrigerant_liquid_line_in"],
                "gas_line_in": connections["refrigerant_gas_line_in"],
            },
            "configuration": dict(self.configuration),
            "warnings": list(self.warnings),
            "design_operating_point": dict(self.design_conditions),
            "catalog": {
                "catalog_id": self.catalog_id,
                "catalog_version": self.catalog_version,
                "catalog_sha256": self.catalog_sha256,
            },
            "policy_version": self.policy_version,
            "confirmed": True,
        }


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _as_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def selection_from_dict(payload: Mapping[str, Any]) -> ConfirmedSelection:
    """Rebuild a confirmed selection from persisted JSON.

    Unknown fields are ignored; a missing optional numeric field stays ``None``
    rather than becoming zero.
    """
    if not isinstance(payload, Mapping):
        raise ValueError("selection must be an object")
    for key in ("selection_id", "room_id", "system_id", "model", "catalog_id"):
        if not isinstance(payload.get(key), str) or not payload[key].strip():
            raise ValueError(f"selection.{key} must be a non-empty string")
    warnings = payload.get("warnings") or []
    if not isinstance(warnings, list) or any(not isinstance(w, str) for w in warnings):
        raise ValueError("selection.warnings must be an array of strings")
    quantity = payload.get("quantity", 1)
    if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity < 1:
        raise ValueError("selection.quantity must be a positive integer")
    return ConfirmedSelection(
        selection_id=str(payload["selection_id"]),
        room_id=str(payload["room_id"]),
        room_name=str(payload.get("room_name") or payload["room_id"]),
        system_id=str(payload["system_id"]),
        quantity=quantity,
        catalog_id=str(payload["catalog_id"]),
        catalog_version=str(payload.get("catalog_version") or ""),
        catalog_name=str(payload.get("catalog_name") or ""),
        catalog_sha256=str(payload.get("catalog_sha256") or ""),
        manufacturer=(str(payload["manufacturer"]) if payload.get("manufacturer") else None),
        model=str(payload["model"]),
        equipment_id=str(payload.get("equipment_id") or ""),
        category=(str(payload["category"]) if payload.get("category") else None),
        required_total_capacity_btuh=_as_float(payload.get("required_total_capacity_btuh")) or 0.0,
        required_sensible_capacity_btuh=_as_float(payload.get("required_sensible_capacity_btuh")),
        required_heating_capacity_btuh=_as_float(payload.get("required_heating_capacity_btuh")),
        required_airflow_cfm=_as_float(payload.get("required_airflow_cfm")),
        catalog_total_capacity_btuh=_as_float(payload.get("catalog_total_capacity_btuh")),
        catalog_sensible_capacity_btuh=_as_float(payload.get("catalog_sensible_capacity_btuh")),
        catalog_airflow_cfm=_as_float(payload.get("catalog_airflow_cfm")),
        catalog_max_esp_inwg=_as_float(payload.get("catalog_max_esp_inwg")),
        available_esp_inwg=_as_float(payload.get("available_esp_inwg")),
        status=str(payload.get("status") or ""),
        warnings=tuple(warnings),
        ranking_explanation=str(payload.get("ranking_explanation") or ""),
        policy_version=str(payload.get("policy_version") or ""),
        confirmed_at_utc=str(payload.get("confirmed_at_utc") or ""),
        confirmed_by=str(payload.get("confirmed_by") or ""),
        design_conditions=dict(payload.get("design_conditions") or {}),
        configuration=dict(payload.get("configuration") or {}),
        provenance=dict(payload.get("provenance") or {}),
        available_esp_provenance=dict(
            payload.get("available_esp_provenance") or {}
        ),
        required_esp_provenance=dict(
            payload.get("required_esp_provenance") or {}
        ),
        requirement_snapshot=dict(payload.get("requirement_snapshot") or {}),
        catalog_record=dict(payload.get("catalog_record") or {}),
        schema_version=int(payload.get("schema_version") or SELECTION_SCHEMA_VERSION),
        input_fingerprint=payload.get("input_fingerprint"),
        result_fingerprint=payload.get("result_fingerprint"),
        dependency_status=str(payload.get("dependency_status") or "CURRENT"),
        dependency_reason=payload.get("dependency_reason"),
        dependency_revisions={
            str(key): int(value)
            for key, value in (payload.get("dependency_revisions") or {}).items()
        },
    )


@dataclass(frozen=True)
class SelectionRevalidation:
    """Result of checking a saved selection against current catalogs/requirements."""

    selection_id: str
    status: SelectionStaleness
    reasons: tuple[str, ...] = ()
    current_status: str | None = None
    current_candidate: Mapping[str, Any] | None = None

    @property
    def needs_attention(self) -> bool:
        return self.status is not SelectionStaleness.CURRENT

    def as_dict(self) -> dict[str, Any]:
        return {
            "selection_id": self.selection_id,
            "status": str(self.status),
            "needs_attention": self.needs_attention,
            "reasons": list(self.reasons),
            "current_status": self.current_status,
            "current_candidate": (
                dict(self.current_candidate) if self.current_candidate else None
            ),
        }
