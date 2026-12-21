"""Traceable catalog-area evidence; never silently aliases catalog areas to ASHRAE Ao."""
from __future__ import annotations
from dataclasses import dataclass
import math
from diffuser_catalog_records import circular_selection_guide, operating_points

@dataclass(frozen=True)
class CatalogAreaEvidence:
    model_id: str
    family: str
    area_kind: str
    catalog_reported_area_m2: float | None
    source_page: int
    source_field: str
    verification_status: str
    compatible_with_ashrae_ao: bool
    ashrae_ao_m2: float | None
    notes: str

@dataclass(frozen=True)
class AshraeAreaResolution:
    model_id: str
    effective_outlet_area_m2: float
    equivalence_source: str
    verification_status: str = "caller_attested_not_independently_verified"

def _ft2_to_m2(value: float) -> float:
    return value * 0.09290304

def catalog_area_evidence(model_id: str) -> CatalogAreaEvidence:
    """Return catalog evidence without asserting equivalence to ASHRAE Ao.

ASHRAE Table 1 assigns free/core/neck area by outlet configuration. A
Standard 70 effective area may replace Ao only with a compatible Kc3 and a
traceable test basis; a catalog label alone is not sufficient.
"""
    normalized = model_id.strip().upper().replace("_", "-")
    for row in circular_selection_guide():
        if normalized in {row.model_id.upper(), f"CCD-{row.size_in}", f"CCD-{row.size_in}-SI-GUIDE"}:
            return CatalogAreaEvidence(
                row.model_id, "CCD", "catalog_guide_effective_area",
                row.effective_area_m2, row.printed_page,
                "CircularSelectionGuideRow.effective_area_m2",
                row.verification_status, False, None,
                "Page 8 SI-guide effective area; definition is not proven equivalent to ASHRAE Ao. Page 6 performance data are not reconciled.",
            )
    points = [p for p in operating_points() if p.model_id.upper() == normalized]
    if points:
        point = points[0]
        if point.family in {"3SCD", "4SCD"} and point.catalog_ak_raw_ft2 is not None:
            return CatalogAreaEvidence(
                point.model_id, point.family, "catalog_ak",
                _ft2_to_m2(point.catalog_ak_raw_ft2), point.printed_page,
                "catalog_ak_raw_ft2", point.verification_status, False, None,
                f"Raw AK={point.catalog_ak_raw_ft2:g} ft² is printed in the {point.family} table and retained as catalog evidence. AK definition and equivalence to Ao are unverified.",
            )
        return CatalogAreaEvidence(
            point.model_id, point.family, "not_available", None,
            point.printed_page, "none", point.verification_status, False, None,
            f"No numeric AK is exposed for this {point.family} size; no area is borrowed from another diffuser family or inferred from geometry.",
        )
    raise KeyError(f"catalog model not found: {model_id!r}")

def resolve_ashrae_ao(
    evidence: CatalogAreaEvidence, *, effective_outlet_area_m2: float,
    equivalence_verified: bool, equivalence_source: str | None = None,
) -> AshraeAreaResolution:
    """Require a traceable caller attestation before using a catalog area as Ao.

This API records an engineering decision; it cannot independently verify the
referenced manufacturer document or Standard 70 test report.
"""
    if equivalence_verified is not True:
        raise ValueError("ASHRAE Ao equivalence requires an explicit boolean verification attestation")
    if not isinstance(equivalence_source, str) or not equivalence_source.strip():
        raise ValueError("ASHRAE Ao equivalence requires a traceable source string")
    try:
        area = float(effective_outlet_area_m2)
    except (TypeError, ValueError) as exc:
        raise ValueError("effective_outlet_area_m2 must be numeric") from exc
    if isinstance(effective_outlet_area_m2, bool) or not math.isfinite(area) or area <= 0:
        raise ValueError("effective_outlet_area_m2 must be finite and positive")
    # The resolved Ao may be independently documented and need not equal the
    # catalog field: catalog evidence is deliberately not treated as Ao.
    return AshraeAreaResolution(evidence.model_id, area, equivalence_source.strip())
