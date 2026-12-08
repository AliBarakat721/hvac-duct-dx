"""Presentation helpers for read-only project relationship diagnostics.

This module deliberately contains no Qt and no validation rules.  The
referential-integrity validator remains the only owner of detection; these
helpers only group and format its immutable report for presentation.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from enum import StrEnum
from integration.referential_integrity import IntegrityDiagnostic, IntegrityValidationReport


class DiagnosticCategory(StrEnum):
    """Stable UI categories derived from validator diagnostic codes."""

    MISSING_RELATIONSHIP = "Missing Relationships"
    STALE_RELATIONSHIP = "Stale Relationships"
    INVALID_ENTITY_REFERENCE = "Invalid Entity References"
    DUPLICATE_ID = "Duplicate IDs"
    OWNERSHIP_MISMATCH = "Ownership Mismatches"
    ENTITY_TYPE_MISMATCH = "Entity Type Mismatches"
    OTHER = "Other"


@dataclass(frozen=True)
class DiagnosticSummary:
    """Deterministic counts and rows derived from one validation report."""

    total: int
    by_severity: dict[str, int]
    by_category: dict[str, int]
    diagnostics: tuple[IntegrityDiagnostic, ...]


def category_for_code(code: str) -> DiagnosticCategory:
    """Map an actual validator code to one display category."""
    normalized = str(code).casefold()
    if normalized.startswith("duplicate_"):
        return DiagnosticCategory.DUPLICATE_ID
    if normalized in {"relationship_stale", "relationship_unresolved", "relationship_ambiguous"}:
        return (
            DiagnosticCategory.STALE_RELATIONSHIP
            if normalized == "relationship_stale"
            else DiagnosticCategory.MISSING_RELATIONSHIP
        )
    if normalized == "relationship_invalid":
        return DiagnosticCategory.INVALID_ENTITY_REFERENCE
    if "stale" in normalized or "geometry_signature" in normalized:
        return DiagnosticCategory.STALE_RELATIONSHIP
    if "mismatch" in normalized or "ownership" in normalized:
        if "type" in normalized or "kind" in normalized:
            return DiagnosticCategory.ENTITY_TYPE_MISMATCH
        return DiagnosticCategory.OWNERSHIP_MISMATCH
    if normalized.startswith(("missing_", "invalid_")):
        return DiagnosticCategory.INVALID_ENTITY_REFERENCE
    if "unresolved" in normalized or "ambiguous" in normalized or "scope_missing" in normalized:
        return DiagnosticCategory.MISSING_RELATIONSHIP
    return DiagnosticCategory.OTHER


def summarize_report(report: IntegrityValidationReport) -> DiagnosticSummary:
    """Return stable, non-overlapping totals for one validator report."""
    diagnostics = tuple(report.diagnostics)
    severity_counts = Counter(str(item.severity.value) for item in diagnostics)
    category_counts = Counter(category_for_code(item.code).value for item in diagnostics)
    return DiagnosticSummary(
        total=len(diagnostics),
        by_severity=dict(sorted(severity_counts.items())),
        by_category=dict(sorted(category_counts.items())),
        diagnostics=diagnostics,
    )


def diagnostic_detail_lines(item: IntegrityDiagnostic) -> tuple[str, ...]:
    """Render only fields that the validator actually supplied."""
    values = [
        f"Category: {category_for_code(item.code).value}",
        f"Severity: {item.severity.value}",
        f"Code: {item.code}",
        f"Message: {item.message}",
    ]
    for label, value in (
        ("Relationship ID", item.relationship_id),
        ("Entity type", item.entity_type),
        ("Entity ID", item.entity_id),
        ("Source / provenance", item.source_context),
        ("Suggested remediation", item.suggested_remediation),
    ):
        if value is not None:
            values.append(f"{label}: {value}")
    return tuple(values)


__all__ = [
    "DiagnosticCategory",
    "DiagnosticSummary",
    "category_for_code",
    "diagnostic_detail_lines",
    "summarize_report",
]
