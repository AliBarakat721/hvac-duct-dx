"""Engineering compatibility evaluation and deterministic ranking.

This module layers explicit engineering rules on top of the Phase 1 selection
engine. It does **not** query the catalog: the engine resolves the operating
point (fan speed, capacity at outdoor condition, airflow at ESP) and this module
decides whether that operating point satisfies the requirement.

Capacity and airflow are evaluated independently. A unit is never considered
acceptable for airflow because it meets the load, or acceptable for the load
because it moves enough air. Missing catalog data is reported as missing; it is
never treated as zero, and never assumed to be adequate.

Ranking is deterministic and explainable. It never prefers a manufacturer or a
model name; it scores how closely a unit fits the requirement and penalises
warnings. Ties break on catalog id and model, so the same inputs always produce
the same order.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from catalog.registry import CatalogEntry
from catalog.schema import CanonicalEquipment

from .models import EquipmentSelectionResult
from .requirements import (
    EquipmentRequirement,
    RequirementStatus,
    SelectionPolicy,
)


class CompatibilityStatus(StrEnum):
    """Transparent outcome of evaluating one catalog unit."""

    COMPATIBLE = "compatible"
    COMPATIBLE_WITH_WARNINGS = "compatible_with_warnings"
    INSUFFICIENT_CAPACITY = "insufficient_capacity"
    EXCESSIVE_CAPACITY = "excessive_capacity"
    AIRFLOW_MISMATCH = "airflow_mismatch"
    STATIC_PRESSURE_MISMATCH = "static_pressure_mismatch"
    ACOUSTIC_LIMIT_EXCEEDED = "acoustic_limit_exceeded"
    ELECTRICAL_MISMATCH = "electrical_mismatch"
    MISSING_CATALOG_DATA = "missing_required_catalog_data"
    UNSUPPORTED_APPLICATION = "unsupported_application"
    INVALID_REQUIREMENT = "invalid_or_incomplete_requirement"
    UNVERIFIED_CATALOG_DATA = "unverified_catalog_data"
    SELECTION_ENGINE_REJECTED = "selection_engine_rejected"


#: Statuses a user may confirm. Everything else is a rejection.
ACCEPTABLE_STATUSES = frozenset(
    {CompatibilityStatus.COMPATIBLE, CompatibilityStatus.COMPATIBLE_WITH_WARNINGS}
)

#: Precedence when several rules fail at once: the most fundamental reason wins,
#: so the user sees the cause rather than a downstream symptom.
_STATUS_PRECEDENCE = (
    CompatibilityStatus.INVALID_REQUIREMENT,
    CompatibilityStatus.UNSUPPORTED_APPLICATION,
    CompatibilityStatus.UNVERIFIED_CATALOG_DATA,
    CompatibilityStatus.MISSING_CATALOG_DATA,
    CompatibilityStatus.INSUFFICIENT_CAPACITY,
    CompatibilityStatus.AIRFLOW_MISMATCH,
    CompatibilityStatus.STATIC_PRESSURE_MISMATCH,
    CompatibilityStatus.ELECTRICAL_MISMATCH,
    CompatibilityStatus.ACOUSTIC_LIMIT_EXCEEDED,
    CompatibilityStatus.EXCESSIVE_CAPACITY,
    CompatibilityStatus.SELECTION_ENGINE_REJECTED,
)


@dataclass(frozen=True)
class CandidateEvaluation:
    """One catalog unit evaluated against one requirement."""

    catalog_id: str
    catalog_version: str
    catalog_name: str
    manufacturer: str | None
    model: str
    equipment_id: str
    category: str | None
    status: CompatibilityStatus
    required_total_capacity_btuh: float
    catalog_total_capacity_btuh: float | None
    total_capacity_difference_btuh: float | None
    required_sensible_capacity_btuh: float | None
    catalog_sensible_capacity_btuh: float | None
    sensible_capacity_difference_btuh: float | None
    required_heating_capacity_btuh: float | None
    catalog_heating_capacity_btuh: float | None
    heating_capacity_difference_btuh: float | None
    required_airflow_cfm: float | None
    catalog_airflow_cfm: float | None
    airflow_difference_cfm: float | None
    required_esp_inwg: float | None
    catalog_max_esp_inwg: float | None
    available_esp_inwg: float | None
    fan_speed: str | None
    quantity: int
    warnings: tuple[str, ...] = ()
    rejection_reasons: tuple[str, ...] = ()
    missing_fields: tuple[str, ...] = ()
    ranking_score: float = 0.0
    ranking_explanation: str = ""
    provenance: dict[str, Any] = field(default_factory=dict)
    catalog_record: dict[str, Any] = field(default_factory=dict)
    policy_version: str = ""

    @property
    def is_acceptable(self) -> bool:
        return self.status in ACCEPTABLE_STATUSES

    @property
    def label(self) -> str:
        return f"{self.manufacturer or 'Unknown'} {self.model}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "catalog_id": self.catalog_id,
            "catalog_version": self.catalog_version,
            "catalog_name": self.catalog_name,
            "manufacturer": self.manufacturer,
            "model": self.model,
            "equipment_id": self.equipment_id,
            "category": self.category,
            "status": str(self.status),
            "required_total_capacity_btuh": self.required_total_capacity_btuh,
            "catalog_total_capacity_btuh": self.catalog_total_capacity_btuh,
            "total_capacity_difference_btuh": self.total_capacity_difference_btuh,
            "required_sensible_capacity_btuh": self.required_sensible_capacity_btuh,
            "catalog_sensible_capacity_btuh": self.catalog_sensible_capacity_btuh,
            "sensible_capacity_difference_btuh": self.sensible_capacity_difference_btuh,
            "required_heating_capacity_btuh": self.required_heating_capacity_btuh,
            "catalog_heating_capacity_btuh": self.catalog_heating_capacity_btuh,
            "heating_capacity_difference_btuh": self.heating_capacity_difference_btuh,
            "required_airflow_cfm": self.required_airflow_cfm,
            "catalog_airflow_cfm": self.catalog_airflow_cfm,
            "airflow_difference_cfm": self.airflow_difference_cfm,
            "required_esp_inwg": self.required_esp_inwg,
            "catalog_max_esp_inwg": self.catalog_max_esp_inwg,
            "available_esp_inwg": self.available_esp_inwg,
            "fan_speed": self.fan_speed,
            "quantity": self.quantity,
            "warnings": list(self.warnings),
            "rejection_reasons": list(self.rejection_reasons),
            "missing_fields": list(self.missing_fields),
            "ranking_score": self.ranking_score,
            "ranking_explanation": self.ranking_explanation,
            "provenance": dict(self.provenance),
            "catalog_record": dict(self.catalog_record),
            "policy_version": self.policy_version,
        }


def _row(result: EquipmentSelectionResult, index: int, default: Any = None) -> Any:
    row = result.legacy_row
    if row is None or index >= len(row):
        return default
    return row[index]


def _positive(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def required_esp_provenance_issue(requirement: EquipmentRequirement) -> str | None:
    """Return why a required system ESP is not safe to use for selection."""
    esp = requirement.required_esp_inwg
    try:
        esp_value = float(esp)
    except (OverflowError, TypeError, ValueError):
        esp_value = math.nan
    if (
        not isinstance(esp, (int, float))
        or isinstance(esp, bool)
        or not math.isfinite(esp_value)
        or esp_value <= 0
    ):
        return "a positive required system ESP is missing"
    if not isinstance(requirement.provenance, Mapping):
        return "required ESP source provenance is missing"
    evidence = requirement.provenance.get("required_esp")
    if not isinstance(evidence, Mapping):
        return "required ESP source provenance is missing"
    reference = evidence.get("source_reference")
    if (
        evidence.get("status") != "SOURCE_RECORDED"
        or not isinstance(reference, str)
        or not reference.strip()
        or not isinstance(evidence.get("source_kind"), str)
        or evidence.get("source_kind") not in {"HAP_IMPORT", "USER_ENTERED"}
    ):
        return "required ESP must have a recorded HAP or user-entered source reference"
    recorded_input = evidence.get("value_inwg")
    try:
        recorded_value = float(recorded_input)
    except (OverflowError, TypeError, ValueError):
        return "required ESP source value is missing or invalid"
    if (
        isinstance(recorded_input, bool)
        or not math.isfinite(recorded_value)
        or not math.isclose(recorded_value, esp_value, rel_tol=0.0, abs_tol=1e-9)
    ):
        return "required ESP source value does not match the requirement"
    return None


def _phase_matches(power_supply: str | None, requirement_phase: str) -> bool:
    if not requirement_phase or requirement_phase == "Any":
        return True
    text = (power_supply or "").lower()
    if "1-phase" in requirement_phase.lower():
        return "/1/" in text or text.endswith("/1") or "220" in text or "230" in text
    if "3-phase" in requirement_phase.lower():
        return "/3/" in text or text.endswith("/3") or "380" in text or "400" in text
    return True


def evaluate_candidate(
    requirement: EquipmentRequirement,
    result: EquipmentSelectionResult,
    *,
    policy: SelectionPolicy | None = None,
    catalog_entry: CatalogEntry | None = None,
    catalog_record: CanonicalEquipment | None = None,
) -> CandidateEvaluation:
    """Evaluate one Phase 1 selection result against a requirement."""
    policy = policy or SelectionPolicy()
    quantity_is_valid = (
        isinstance(requirement.quantity, int)
        and not isinstance(requirement.quantity, bool)
        and requirement.quantity >= 1
    )
    quantity = requirement.quantity if quantity_is_valid else 1

    # Effective per-unit requirement: margins are applied once, here.
    base_total = _positive(requirement.required_total_capacity_btuh) or 0.0
    base_sensible = _positive(requirement.required_sensible_capacity_btuh)
    base_heating = _positive(requirement.required_heating_capacity_btuh)
    base_airflow = _positive(requirement.required_airflow_cfm)
    required_total = (
        base_total * (1 + policy.capacity_margin_percent / 100) / quantity
    )
    required_sensible = (
        base_sensible * (1 + policy.sensible_margin_percent / 100) / quantity
        if base_sensible is not None else None
    )
    required_heating = (
        base_heating * (1 + policy.heating_margin_percent / 100) / quantity
        if base_heating is not None else None
    )
    required_airflow = (
        base_airflow * (1 + policy.airflow_margin_percent / 100) / quantity
        if base_airflow is not None else None
    )

    record = catalog_record
    catalog_total = _positive(result.capacity)
    catalog_sensible = _positive(_row(result, 5))
    catalog_heating = _positive(_row(result, 14))
    catalog_airflow = _positive(result.source.get("airflow_cfm"))
    available_esp = _positive(result.source.get("airflow_esp_inwg"))
    cooling_esp = _positive(result.source.get("cooling_esp_inwg"))
    if catalog_airflow is None:
        catalog_airflow = _positive(_row(result, 6))
    catalog_sound = _positive(_row(result, 12))
    fan_speed = _row(result, 13)
    power_supply = _row(result, 7)
    max_esp = _positive(record.get("max_esp_inwg")) if record else None
    if max_esp is None:
        max_esp = _positive(result.source.get("max_esp_inwg"))

    category = (
        (record.get("category") if record else None)
        or (catalog_entry.category if catalog_entry else None)
    )
    manufacturer = (
        result.manufacturer
        or (record.get("manufacturer") if record else None)
        or (catalog_entry.manufacturer if catalog_entry else None)
    )
    equipment_id = (
        (record.get("equipment_id") if record else None)
        or f"{result.catalog_id}:{result.model_number}"
    )
    catalog_id = str(result.source.get("catalog_id") or result.catalog_id)
    catalog_version = str(result.source.get("catalog_version") or "")

    missing: list[str] = []
    optional_missing: list[str] = []
    warnings: list[str] = []
    failures: list[str] = []
    statuses: set[CompatibilityStatus] = set()

    if not quantity_is_valid:
        statuses.add(CompatibilityStatus.INVALID_REQUIREMENT)
        failures.append("requirement quantity must be a positive integer")

    if requirement.status is not RequirementStatus.VALID:
        statuses.add(CompatibilityStatus.INVALID_REQUIREMENT)
        failures.append(
            "room requirement is "
            f"{requirement.status.value}: "
            + "; ".join(issue.message for issue in requirement.issues)
        )
    # Enforce policy at the compatibility boundary as well. A manually-built
    # or deserialized requirement must not bypass mandatory design inputs just
    # because its status field was incorrectly left as VALID.
    mandatory_inputs = {
        "total cooling capacity": requirement.required_total_capacity_btuh,
        "sensible cooling capacity": requirement.required_sensible_capacity_btuh if policy.require_sensible else 1.0,
        "supply airflow": requirement.required_airflow_cfm if policy.require_airflow else 1.0,
        "heating capacity": requirement.required_heating_capacity_btuh if policy.require_heating else 1.0,
    }
    for label, value in mandatory_inputs.items():
        try:
            numeric = float(value)
        except (TypeError, ValueError, OverflowError):
            numeric = math.nan
        if isinstance(value, bool) or not math.isfinite(numeric) or numeric <= 0:
            statuses.add(CompatibilityStatus.INVALID_REQUIREMENT)
            failures.append(f"required {label} is missing, non-finite, or non-positive")
    esp_provenance_issue = required_esp_provenance_issue(requirement)
    if esp_provenance_issue:
        statuses.add(CompatibilityStatus.INVALID_REQUIREMENT)
        failures.append(esp_provenance_issue)

    eligible = policy.categories_for(requirement.application)
    if category and eligible and category not in eligible:
        statuses.add(CompatibilityStatus.UNSUPPORTED_APPLICATION)
        failures.append(
            f"{category} equipment is not eligible for {requirement.application} "
            f"(allowed: {', '.join(eligible)})"
        )

    if catalog_total is None:
        missing.append("total_capacity_btuh")
    if required_sensible and catalog_sensible is None:
        missing.append("sensible_capacity_btuh")
    if required_airflow and catalog_airflow is None:
        missing.append("airflow_cfm")
    if required_heating and policy.require_heating and catalog_heating is None:
        missing.append("rated_heating_btuh")
    missing = list(dict.fromkeys(missing))

    if requirement.required_esp_inwg and requirement.required_esp_inwg > 0:
        if available_esp is None:
            missing.append("airflow_esp_inwg")
        elif available_esp < requirement.required_esp_inwg:
            statuses.add(CompatibilityStatus.STATIC_PRESSURE_MISMATCH)
            failures.append(
                f"selected airflow point is at {available_esp:.2f} in.wg, below "
                f"required {requirement.required_esp_inwg:.2f} in.wg"
            )
        if cooling_esp is None:
            missing.append("cooling_esp_inwg")
        elif cooling_esp < requirement.required_esp_inwg:
            statuses.add(CompatibilityStatus.STATIC_PRESSURE_MISMATCH)
            failures.append(
                f"selected cooling point is at {cooling_esp:.2f} in.wg, below "
                f"required {requirement.required_esp_inwg:.2f} in.wg"
            )
        if (
            available_esp is not None
            and cooling_esp is not None
            and not math.isclose(available_esp, cooling_esp, rel_tol=0.0, abs_tol=0.005)
        ):
            statuses.add(CompatibilityStatus.UNVERIFIED_CATALOG_DATA)
            failures.append(
                "airflow and cooling performance rows do not share the same ESP operating point"
            )
        if (
            available_esp is not None
            and result.source.get("operating_point_reconciled") is not True
        ):
            statuses.add(CompatibilityStatus.UNVERIFIED_CATALOG_DATA)
            failures.append(
                "airflow/cooling operating-point reconciliation is not explicitly confirmed"
            )
        if (
            available_esp is not None
            and (
                result.source.get("airflow_provenance")
                not in {"verified", "unverified_catalog_point"}
                or not result.source.get("catalog_id")
                or not result.source.get("catalog_version")
                or not (
                    result.source.get("catalog_sha256")
                    or (catalog_entry.source_sha256 if catalog_entry else None)
                )
            )
        ):
            statuses.add(CompatibilityStatus.UNVERIFIED_CATALOG_DATA)
            failures.append(
                "selected airflow operating point lacks traceable catalog provenance"
            )
    if result.source.get("performance_data_status") == "generated_unverified":
        statuses.add(CompatibilityStatus.UNVERIFIED_CATALOG_DATA)
        failures.append(
            "generated_unverified performance data cannot be used for verified selection"
        )
    if not result.suitable:
        statuses.add(CompatibilityStatus.SELECTION_ENGINE_REJECTED)
        engine_reason = str(_row(result, 15) or "").strip()
        failures.append(
            "selection engine marked this candidate unsuitable"
            + (f": {engine_reason}" if engine_reason else ".")
        )
    if missing:
        statuses.add(CompatibilityStatus.MISSING_CATALOG_DATA)
        failures.append(
            "catalog is missing required data: " + ", ".join(missing)
        )

    if catalog_total is not None and catalog_total < required_total:
        statuses.add(CompatibilityStatus.INSUFFICIENT_CAPACITY)
        failures.append(
            f"total capacity short by {required_total - catalog_total:,.0f} Btu/h"
        )
    if (
        required_sensible
        and catalog_sensible is not None
        and catalog_sensible < required_sensible
    ):
        statuses.add(CompatibilityStatus.INSUFFICIENT_CAPACITY)
        failures.append(
            f"sensible capacity short by {required_sensible - catalog_sensible:,.0f} Btu/h"
        )
    if (
        required_heating
        and policy.require_heating
        and catalog_heating is not None
        and catalog_heating < required_heating
    ):
        statuses.add(CompatibilityStatus.INSUFFICIENT_CAPACITY)
        failures.append(
            f"heating capacity short by {required_heating - catalog_heating:,.0f} Btu/h"
        )

    if (
        required_airflow
        and catalog_airflow is not None
        and catalog_airflow < required_airflow
    ):
        statuses.add(CompatibilityStatus.AIRFLOW_MISMATCH)
        failures.append(
            f"airflow short by {required_airflow - catalog_airflow:,.0f} CFM"
        )

    if (
        requirement.required_esp_inwg
        and max_esp is not None
        and max_esp < requirement.required_esp_inwg
    ):
        statuses.add(CompatibilityStatus.STATIC_PRESSURE_MISMATCH)
        failures.append(
            f"maximum ESP {max_esp:.2f} in.wg is below required "
            f"{requirement.required_esp_inwg:.2f} in.wg"
        )
    elif requirement.required_esp_inwg and max_esp is None:
        warnings.append(
            "maximum ESP is not published; static-pressure adequacy could not be verified"
        )

    if not _phase_matches(power_supply, requirement.phase):
        statuses.add(CompatibilityStatus.ELECTRICAL_MISMATCH)
        failures.append(
            f"power supply {power_supply or 'unknown'} does not match {requirement.phase}"
        )

    if (
        requirement.max_sound_dba
        and catalog_sound is not None
        and catalog_sound > requirement.max_sound_dba
    ):
        statuses.add(CompatibilityStatus.ACOUSTIC_LIMIT_EXCEEDED)
        failures.append(
            f"sound {catalog_sound:.1f} dB(A) exceeds limit "
            f"{requirement.max_sound_dba:.1f} dB(A)"
        )

    oversize_ratio = (
        catalog_total / required_total if catalog_total and required_total else None
    )
    if oversize_ratio is not None and oversize_ratio > policy.max_oversize_ratio:
        statuses.add(CompatibilityStatus.EXCESSIVE_CAPACITY)
        failures.append(
            f"capacity is {oversize_ratio:.0%} of requirement, above the "
            f"{policy.max_oversize_ratio:.0%} review threshold"
        )

    # -- warnings (never rejections) -------------------------------------
    reason_text = str(_row(result, 15) or "")
    if "fan fallback" in reason_text:
        warnings.append(reason_text.strip())
    if "anomaly" in reason_text:
        warnings.append("cooling value is flagged as an anomaly in the catalog")
    if "catalog data only to" in reason_text:
        warnings.append(reason_text.strip())
    if result.source.get("airflow_provenance") == "unknown_unverified":
        warnings.append("airflow point provenance is unverified")
    if (
        oversize_ratio is not None
        and policy.preferred_oversize_ratio < oversize_ratio <= policy.max_oversize_ratio
    ):
        warnings.append(
            f"capacity is {oversize_ratio:.0%} of requirement "
            f"(above {policy.preferred_oversize_ratio:.0%} preferred fit)"
        )
    if policy.report_missing_optional:
        # Reported for transparency, but a field the requirement does not need
        # must not reject a unit or turn a clean match into a warning.
        if not required_sensible and catalog_sensible is None:
            optional_missing.append("sensible_capacity_btuh")
        if not required_heating and catalog_heating is None:
            optional_missing.append("rated_heating_btuh")

    status = _resolve_status(statuses, warnings)
    score, explanation = _score(
        status=status,
        required_total=required_total,
        catalog_total=catalog_total,
        required_sensible=required_sensible,
        catalog_sensible=catalog_sensible,
        required_airflow=required_airflow,
        catalog_airflow=catalog_airflow,
        oversize_ratio=oversize_ratio,
        eer=_positive(_row(result, 17)),
        warnings=warnings,
        policy=policy,
    )

    provenance = dict(result.source)
    if record is not None and record.provenance is not None:
        provenance.setdefault("source_document", record.provenance.source_document)
        provenance.setdefault("source_sha256", record.provenance.source_sha256)
    provenance.setdefault("catalog_id", catalog_id)
    provenance.setdefault("catalog_version", catalog_version)
    if catalog_entry is not None:
        provenance.setdefault("catalog_sha256", catalog_entry.source_sha256)

    return CandidateEvaluation(
        catalog_id=catalog_id,
        catalog_version=catalog_version,
        catalog_name=str(
            result.source.get("catalog_name")
            or (catalog_entry.name if catalog_entry else result.catalog_id)
        ),
        manufacturer=manufacturer,
        model=result.model_number,
        equipment_id=str(equipment_id),
        category=category,
        status=status,
        required_total_capacity_btuh=required_total,
        catalog_total_capacity_btuh=catalog_total,
        total_capacity_difference_btuh=(
            catalog_total - required_total if catalog_total is not None else None
        ),
        required_sensible_capacity_btuh=required_sensible,
        catalog_sensible_capacity_btuh=catalog_sensible,
        sensible_capacity_difference_btuh=(
            catalog_sensible - required_sensible
            if catalog_sensible is not None and required_sensible is not None
            else None
        ),
        required_heating_capacity_btuh=required_heating,
        catalog_heating_capacity_btuh=catalog_heating,
        heating_capacity_difference_btuh=(
            catalog_heating - required_heating
            if catalog_heating is not None and required_heating is not None
            else None
        ),
        required_airflow_cfm=required_airflow,
        catalog_airflow_cfm=catalog_airflow,
        airflow_difference_cfm=(
            catalog_airflow - required_airflow
            if catalog_airflow is not None and required_airflow is not None
            else None
        ),
        required_esp_inwg=requirement.required_esp_inwg,
        catalog_max_esp_inwg=max_esp,
        available_esp_inwg=available_esp,
        fan_speed=fan_speed,
        quantity=quantity,
        warnings=tuple(dict.fromkeys(warnings)),
        rejection_reasons=tuple(failures),
        missing_fields=tuple(dict.fromkeys(missing + optional_missing)),
        ranking_score=score,
        ranking_explanation=explanation,
        provenance=provenance,
        catalog_record=(record.as_dict() if record is not None else {}),
        policy_version=policy.version,
    )


def _resolve_status(
    statuses: set[CompatibilityStatus], warnings: list[str]
) -> CompatibilityStatus:
    for status in _STATUS_PRECEDENCE:
        if status in statuses:
            return status
    return (
        CompatibilityStatus.COMPATIBLE_WITH_WARNINGS
        if warnings
        else CompatibilityStatus.COMPATIBLE
    )


def _score(
    *,
    status: CompatibilityStatus,
    required_total: float,
    catalog_total: float | None,
    required_sensible: float | None,
    catalog_sensible: float | None,
    required_airflow: float | None,
    catalog_airflow: float | None,
    oversize_ratio: float | None,
    eer: float | None,
    warnings: list[str],
    policy: SelectionPolicy,
) -> tuple[float, str]:
    """Deterministic fit score plus a human-readable explanation."""
    if status not in ACCEPTABLE_STATUSES:
        return 0.0, f"rejected: {status.value}"

    parts: list[str] = []
    score = 0.0
    if catalog_total and required_total:
        ratio = required_total / catalog_total
        component = 100.0 * max(0.0, min(1.0, ratio))
        score += component
        parts.append(
            f"capacity fit {component:.0f}/100 "
            f"({catalog_total:,.0f} vs {required_total:,.0f} Btu/h)"
        )
    if required_airflow and catalog_airflow:
        ratio = required_airflow / catalog_airflow
        component = 50.0 * max(0.0, min(1.0, ratio))
        score += component
        parts.append(
            f"airflow fit {component:.0f}/50 "
            f"({catalog_airflow:,.0f} vs {required_airflow:,.0f} CFM)"
        )
    if required_sensible and catalog_sensible:
        ratio = required_sensible / catalog_sensible
        component = 30.0 * max(0.0, min(1.0, ratio))
        score += component
        parts.append(f"sensible fit {component:.0f}/30")
    if eer:
        component = min(5.0, eer / 12.0 * 5.0)
        score += component
        parts.append(f"efficiency {component:.1f}/5 (EER {eer:.2f})")
    if oversize_ratio and oversize_ratio > policy.preferred_oversize_ratio:
        span = max(policy.max_oversize_ratio - policy.preferred_oversize_ratio, 1e-9)
        penalty = 20.0 * min(
            1.0, (oversize_ratio - policy.preferred_oversize_ratio) / span
        )
        score -= penalty
        parts.append(f"oversize penalty -{penalty:.1f}")
    if warnings:
        penalty = min(20.0, 5.0 * len(warnings))
        score -= penalty
        parts.append(f"warning penalty -{penalty:.0f} ({len(warnings)} warning(s))")
    return round(score, 3), "; ".join(parts)


def rank_candidates(
    evaluations: list[CandidateEvaluation],
) -> tuple[list[CandidateEvaluation], list[CandidateEvaluation]]:
    """Split into ranked acceptable candidates and rejected candidates.

    Ordering is total and deterministic: score, then smaller total capacity,
    then smaller airflow, then catalog id, then model. No manufacturer or model
    name preference is applied.
    """
    acceptable = [item for item in evaluations if item.is_acceptable]
    rejected = [item for item in evaluations if not item.is_acceptable]
    acceptable.sort(
        key=lambda item: (
            -item.ranking_score,
            item.catalog_total_capacity_btuh or float("inf"),
            item.catalog_airflow_cfm or float("inf"),
            item.catalog_id,
            item.model,
        )
    )
    rejected.sort(
        key=lambda item: (
            str(item.status),
            item.catalog_id,
            item.model,
        )
    )
    return acceptable, rejected
