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


def resolve_pressure_limit_mode(
    mode: PressureLimitMode | str | None,
    limit_inwg: float | None,
) -> PressureLimitMode:
    """Resolve the backwards-compatible mode/limit pair consistently.

    An explicitly supplied legacy limit remains a hard limit. Omitting both
    mode and limit means no pressure constraint is invented.
    """
    if mode is None:
        return (
            PressureLimitMode.HARD_LIMIT
            if limit_inwg is not None
            else PressureLimitMode.UNSPECIFIED
        )
    return PressureLimitMode(mode)


def pressure_value_for_basis(
    record: Mapping[str, Any], basis: PressureBasis | str,
) -> float | None:
    """Read only a value explicitly stored in the requested pressure basis."""
    resolved = PressureBasis(basis)
    field = "total_pressure_inwg" if resolved is PressureBasis.TOTAL else "static_pressure_inwg"
    value = record.get(field)
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    if resolved is PressureBasis.STATIC and record.get("static_pressure_basis_verified") is not True:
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
    resolved_mode = resolve_pressure_limit_mode(mode, limit_inwg)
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
    "assess_pressure", "pressure_value_for_basis", "resolve_pressure_limit_mode",
]
