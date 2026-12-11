"""Validated manual/manufacturer fitting-coefficient authoring helpers.

Manual coefficients are always PROVISIONAL. SI applicability ranges are normalized
to the fitting engine's canonical IP geometry/airflow/velocity units while the
original source unit system is retained as provenance.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from .engine import evaluate_fitting_applicability, validate_coefficient
from .models import (
    CoefficientSource,
    CoefficientValidity,
    FittingCoefficient,
    FittingGeometry,
    FittingInput,
    FittingType,
    ReferenceVelocity,
)

CFM_PER_M3_S = 1.0 / 0.00047194745
FPM_PER_M_S = 1.0 / 0.00508
IN_PER_MM = 1.0 / 25.4


class ManualFittingEntryError(ValueError):
    """Invalid or insufficient manual fitting-coefficient evidence."""


def _finite_optional(value: float | None, label: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ManualFittingEntryError(f"{label} must be a finite number.")
    return float(value)


def _convert_range(value: float | None, factor: float, label: str) -> float | None:
    parsed = _finite_optional(value, label)
    return None if parsed is None else parsed * factor


def build_manual_fitting_input(
    network: Mapping[str, Any],
    *,
    fitting_id: str,
    segment_id: str,
    fitting_type: FittingType,
    reference_velocity: ReferenceVelocity,
    coefficient_k: float,
    air_density_kg_m3: float,
    geometry: FittingGeometry,
    manufacturer: str,
    model_number: str,
    source_document: str,
    source_page: str,
    unit_system: str = "IP",
    explicit_reference_velocity_fpm: float | None = None,
    restrictions: str | None = None,
    test_standard: str | None = None,
    airflow_min: float | None = None,
    airflow_max: float | None = None,
    velocity_min: float | None = None,
    velocity_max: float | None = None,
    aspect_ratio_min: float | None = None,
    aspect_ratio_max: float | None = None,
    angle_min_deg: float | None = None,
    angle_max_deg: float | None = None,
    radius_min: float | None = None,
    radius_max: float | None = None,
    transition_length_min: float | None = None,
    transition_length_max: float | None = None,
) -> FittingInput:
    """Create a typed, auditable manual fitting input from a cited source.

    Canonical stored units are CFM, FPM, inches, kg/m³ and degrees.  For SI
    source ranges, airflow is m³/s, velocity is m/s, and lengths are mm.
    """
    required = {
        "fitting_id": fitting_id,
        "segment_id": segment_id,
        "manufacturer": manufacturer,
        "model_number": model_number,
        "source_document": source_document,
        "source_page": source_page,
    }
    for label, value in required.items():
        if not isinstance(value, str) or not value.strip():
            raise ManualFittingEntryError(f"{label.replace('_', ' ').title()} is required.")
    if unit_system not in {"IP", "SI"}:
        raise ManualFittingEntryError("Source unit system must be IP or SI.")

    k = _finite_optional(coefficient_k, "Coefficient K")
    density = _finite_optional(air_density_kg_m3, "Air density")
    if k is None or k < 0:
        raise ManualFittingEntryError("Coefficient K must be finite and non-negative.")
    if density is None or density <= 0:
        raise ManualFittingEntryError("Air density must be finite and positive.")

    selected_segment = next(
        (
            item for item in (network.get("segments") or ())
            if isinstance(item, Mapping) and str(item.get("segment_id") or "") == segment_id
        ),
        None,
    )
    if selected_segment is None:
        raise ManualFittingEntryError("Select a segment that exists in the current network.")
    try:
        legacy_k = float(selected_segment.get("fitting_k") or 0.0)
    except (TypeError, ValueError) as exc:
        raise ManualFittingEntryError("Selected segment has an invalid legacy fitting K.") from exc
    if not math.isfinite(legacy_k) or legacy_k != 0.0:
        raise ManualFittingEntryError(
            "Typed fitting inputs cannot be combined with a non-zero legacy aggregate fitting K."
        )
    try:
        airflow = float(selected_segment.get("airflow_cfm") or 0.0)
    except (TypeError, ValueError) as exc:
        raise ManualFittingEntryError("Selected segment airflow is invalid.") from exc
    if not math.isfinite(airflow) or airflow < 0:
        raise ManualFittingEntryError("Selected segment airflow must be finite and non-negative.")

    reference_velocity = ReferenceVelocity(reference_velocity)
    fitting_type = FittingType(fitting_type)
    explicit_velocity = _finite_optional(
        explicit_reference_velocity_fpm, "Explicit reference velocity"
    )
    if reference_velocity is ReferenceVelocity.USER_DEFINED:
        if explicit_velocity is None or explicit_velocity <= 0:
            raise ManualFittingEntryError(
                "USER_DEFINED requires a positive explicit reference velocity in FPM."
            )
    elif explicit_velocity is not None:
        raise ManualFittingEntryError(
            "Explicit reference velocity is only valid for USER_DEFINED basis."
        )

    if not isinstance(geometry, FittingGeometry):
        raise ManualFittingEntryError("Fitting geometry must be a FittingGeometry record.")

    airflow_factor = CFM_PER_M3_S if unit_system == "SI" else 1.0
    velocity_factor = FPM_PER_M_S if unit_system == "SI" else 1.0
    length_factor = IN_PER_MM if unit_system == "SI" else 1.0

    def converted(value: float | None, factor: float, label: str) -> float | None:
        return _convert_range(value, factor, label)

    source_reference = (
        f"{manufacturer.strip()} {model_number.strip()}; "
        f"{source_document.strip()}, {source_page.strip()}"
    )
    coefficient = FittingCoefficient(
        coefficient_id=f"MANUFACTURER-{fitting_id.strip()}",
        fitting_type=fitting_type,
        k=k,
        reference_velocity=reference_velocity,
        source=CoefficientSource.MANUFACTURER,
        source_reference=source_reference,
        validity=CoefficientValidity.PROVISIONAL,
        manufacturer=manufacturer.strip(),
        model_number=model_number.strip(),
        source_document=source_document.strip(),
        source_page=source_page.strip(),
        test_standard=(test_standard or "").strip() or None,
        coefficient_definition="K",
        restrictions=(restrictions or "").strip() or None,
        evaluation_unit_system=unit_system,
        evaluation_outputs=(("K", k),),
        evaluation_output_units=(("K", "dimensionless"),),
        airflow_min_cfm=converted(airflow_min, airflow_factor, "Minimum airflow"),
        airflow_max_cfm=converted(airflow_max, airflow_factor, "Maximum airflow"),
        velocity_min_fpm=converted(velocity_min, velocity_factor, "Minimum velocity"),
        velocity_max_fpm=converted(velocity_max, velocity_factor, "Maximum velocity"),
        aspect_ratio_min=_finite_optional(aspect_ratio_min, "Minimum aspect ratio"),
        aspect_ratio_max=_finite_optional(aspect_ratio_max, "Maximum aspect ratio"),
        angle_min_deg=_finite_optional(angle_min_deg, "Minimum fitting angle"),
        angle_max_deg=_finite_optional(angle_max_deg, "Maximum fitting angle"),
        radius_min_in=converted(radius_min, length_factor, "Minimum radius"),
        radius_max_in=converted(radius_max, length_factor, "Maximum radius"),
        transition_length_min_in=converted(
            transition_length_min, length_factor, "Minimum transition length"
        ),
        transition_length_max_in=converted(
            transition_length_max, length_factor, "Maximum transition length"
        ),
    )
    fitting = FittingInput(
        fitting_id=fitting_id.strip(),
        segment_id=segment_id,
        fitting_type=fitting_type,
        airflow_cfm=airflow,
        air_density_kg_m3=density,
        coefficient=coefficient,
        geometry=geometry,
        reference_velocity_fpm=explicit_velocity,
    )
    validate_coefficient(coefficient)
    applicability = evaluate_fitting_applicability(fitting)
    if applicability.status.value == "NOT_APPLICABLE":
        raise ManualFittingEntryError(
            "The supplied fitting geometry/operating point is outside the source limits: "
            + "; ".join(applicability.reasons)
        )
    if applicability.status.value == "INSUFFICIENT_DATA":
        raise ManualFittingEntryError(
            "The source applicability limits cannot be checked with the supplied inputs: "
            + "; ".join(applicability.reasons)
        )
    return fitting
