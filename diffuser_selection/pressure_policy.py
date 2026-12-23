"""Explicit, auditable pressure-limit semantics for diffuser selection.

Catalog pressure values must retain their measured basis. This module never
converts total pressure to static pressure without a separately measured or
validated velocity-pressure value.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import math
from typing import Mapping, Any


class PressureBasis(StrEnum):
    TOTAL = "total"
    STATIC = "static"
    PRESSURE_LOSS = "pressure_loss"


class PressureLimitMode(StrEnum):
    HARD_LIMIT = "hard_limit"
    PREFERENCE = "preference"
    UNSPECIFIED = "unspecified"


@dataclass(frozen=True)
class PressureAssessment:
    """Pressure evidence and decision for one operating point."""

    value_inwg: float | None
    basis: PressureBasis
    mode: PressureLimitMode
    limit_inwg: float | None
    comparable: bool
    compliant: bool | None
    warning: str | None = None
    rejection_reason: str | None = None

    @property
    def ranking_value(self) -> float:
        """Lower pressure is a tie-break preference only when explicitly asked."""
        if self.mode is PressureLimitMode.PREFERENCE and self.value_inwg is not None:
            return self.value_inwg
        return math.inf


def pressure_value_for_basis(
    record: Mapping[str, Any], basis: PressureBasis | str,
) -> float | None:
    """Read only a value explicitly stored in the requested pressure basis."""
    resolved = PressureBasis(basis)
    field = {
        PressureBasis.TOTAL: "total_pressure_inwg",
        PressureBasis.STATIC: "static_pressure_inwg",
        PressureBasis.PRESSURE_LOSS: "pressure_loss_inwg",
    }[resolved]
    value = record.get(field)
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    if resolved is PressureBasis.STATIC:
        if record.get("static_pressure_basis_verified") is not True:
            return None
        if number < 0:
            # Preserve the signed source value in the record. For a documented
            # negative-gauge static pressure, compare its magnitude to a
            # positive pressure-loss limit.
            if record.get("pressure_sign_convention") != "negative_gauge_magnitude":
                return None
            number = abs(number)
    elif number < 0:
        return None
    if resolved is PressureBasis.PRESSURE_LOSS and record.get("pressure_loss_basis_verified") is not True:
        return None
    return number


def assess_pressure(
    record: Mapping[str, Any],
    *,
    basis: PressureBasis | str = PressureBasis.TOTAL,
    mode: PressureLimitMode | str = PressureLimitMode.UNSPECIFIED,
    limit_inwg: float | None = None,
) -> PressureAssessment:
    """Evaluate a pressure constraint without mixing static and total values.

    HARD_LIMIT rejects missing/unverified evidence and values above the limit.
    PREFERENCE never rejects a candidate; it adds a warning and ranks measured
    values only as a soft tie-break. UNSPECIFIED applies no pressure constraint.
    """
    resolved_basis = PressureBasis(basis)
    resolved_mode = PressureLimitMode(mode)
    if limit_inwg is not None:
        if isinstance(limit_inwg, bool):
            raise ValueError("pressure limit must be finite and non-negative")
        try:
            limit = float(limit_inwg)
        except (TypeError, ValueError) as exc:
            raise ValueError("pressure limit must be numeric") from exc
        if not math.isfinite(limit) or limit < 0:
            raise ValueError("pressure limit must be finite and non-negative")
    else:
        limit = None

    if resolved_mode is not PressureLimitMode.UNSPECIFIED and limit is None:
        raise ValueError("a pressure limit is required for hard_limit or preference mode")

    if resolved_mode is PressureLimitMode.UNSPECIFIED:
        value = pressure_value_for_basis(record, resolved_basis)
        return PressureAssessment(
            value, resolved_basis, PressureLimitMode.UNSPECIFIED, limit,
            value is not None, None,
        )

    value = pressure_value_for_basis(record, resolved_basis)
    if value is None:
        message = (
            f"{resolved_basis.value} pressure is missing or its measurement basis "
            "is not verified; no static/total conversion is inferred"
        )
        if resolved_mode is PressureLimitMode.HARD_LIMIT:
            return PressureAssessment(
                None, resolved_basis, resolved_mode, limit, False, False,
                warning=message, rejection_reason=message,
            )
        return PressureAssessment(
            None, resolved_basis, resolved_mode, limit, False, None,
            warning=message,
        )

    passed = value <= limit
    if resolved_mode is PressureLimitMode.HARD_LIMIT:
        reason = None if passed else (
            f"{resolved_basis.value} pressure {value:g} in.w.g. exceeds hard "
            f"limit {limit:g} in.w.g."
        )
        return PressureAssessment(
            value, resolved_basis, resolved_mode, limit, True, passed,
            rejection_reason=reason,
        )

    warning = None if passed else (
        f"{resolved_basis.value} pressure {value:g} in.w.g. exceeds preferred "
        f"target {limit:g} in.w.g.; candidate retained as a preference trade-off"
    )
    return PressureAssessment(
        value, resolved_basis, resolved_mode, limit, True, None, warning=warning,
    )


__all__ = [
    "PressureAssessment", "PressureBasis", "PressureLimitMode",
    "assess_pressure", "pressure_value_for_basis",
]
