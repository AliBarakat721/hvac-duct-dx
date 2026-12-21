"""Room-aware diffuser throw screening for the Diffuser Selection workflow.

This module evaluates only candidates with an explicit ASHRAE Table 1 family
and a parseable neck size. It does not override catalog selection, predict
comfort, or treat vendor throw data as verified.
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import Any

from .engine import JetFamily, calculate_throw


_FAMILY_MAP = {
    # Legacy normalized name and the current Al-Andalosia 2026 canonical
    # family both describe a round ceiling diffuser with radial discharge.
    "ccd-supply": JetFamily.CCD_RADIAL,
    "round_ccd_supply": JetFamily.CCD_RADIAL,
    "4scd": JetFamily.FOUR_WAY_CEILING,
}


def _neck_area_m2(family: str, neck_size: str) -> float | None:
    values = [float(value) for value in re.findall(r"\d+(?:\.\d+)?", neck_size)]
    if not values:
        return None
    if family in {"ccd-supply", "round_ccd_supply"}:
        diameter_m = values[0] * 0.0254
        return math.pi * diameter_m ** 2 / 4.0
    if family == "4scd":
        side_a = values[0]
        side_b = values[1] if len(values) > 1 else side_a
        return side_a * side_b * 0.0254 ** 2
    return None


def _catalog_ceiling_airflow_limit(mounting_height_m: float | None) -> dict[str, Any]:
    """Interpolate the existing page-5 catalog ceiling-height limit without extrapolation."""
    if mounting_height_m is None:
        return {"status": "mounting_height_unavailable"}
    if isinstance(mounting_height_m, bool):
        return {"status": "invalid_mounting_height"}
    try:
        height_ft = float(mounting_height_m) / 0.3048
    except (TypeError, ValueError):
        return {"status": "invalid_mounting_height"}
    if not math.isfinite(height_ft) or height_ft <= 0:
        return {"status": "invalid_mounting_height"}
    from diffuser_catalog_records import ceiling_selection_limits

    rows = ceiling_selection_limits()
    if not rows or height_ft < rows[0].ceiling_height_ft or height_ft > rows[-1].ceiling_height_ft:
        return {
            "status": "outside_catalog_height_range",
            "mounting_height_ft": height_ft,
            "source_page": 5,
            "verification_status": "transcribed_needs_vendor_confirmation",
        }
    for row in rows:
        if math.isclose(height_ft, row.ceiling_height_ft, rel_tol=0.0, abs_tol=1e-9):
            maximum = row.max_airflow_cfm_per_diffuser
            return {
                "status": "available",
                "mounting_height_ft": height_ft,
                "max_airflow_cfm_per_diffuser": maximum,
                "max_supply_delta_t_f": row.max_supply_delta_t_f,
                "source_page": row.printed_page,
                "verification_status": row.verification_status,
                "notes": row.notes,
            }
    for low, high in zip(rows, rows[1:]):
        if low.ceiling_height_ft < height_ft < high.ceiling_height_ft:
            fraction = (height_ft - low.ceiling_height_ft) / (
                high.ceiling_height_ft - low.ceiling_height_ft
            )
            maximum = low.max_airflow_cfm_per_diffuser + fraction * (
                high.max_airflow_cfm_per_diffuser - low.max_airflow_cfm_per_diffuser
            )
            delta_t = low.max_supply_delta_t_f + fraction * (
                high.max_supply_delta_t_f - low.max_supply_delta_t_f
            )
            return {
                "status": "interpolated",
                "mounting_height_ft": height_ft,
                "max_airflow_cfm_per_diffuser": maximum,
                "max_supply_delta_t_f": delta_t,
                "source_page": low.printed_page,
                "verification_status": "transcribed_needs_vendor_confirmation",
                "notes": "Linear interpolation between printed catalog ceiling-height rows; not vendor-confirmed.",
            }
    return {"status": "unavailable"}


def evaluate_selected_diffuser_screening(
    candidate: Mapping[str, Any],
    *,
    airflow_per_diffuser_cfm: float,
    quantity: int | None = None,
    room_dimensions_m: Sequence[float | None] | None = None,
    mounting_height_m: float | None = None,
    target_velocities_fpm: Sequence[float] = (50.0, 100.0, 150.0),
) -> dict[str, Any]:
    """Calculate generic ASHRAE Zone 3 throw estimates for one selected diffuser.

    The function is intentionally non-blocking: unsupported or incomplete
    catalog evidence returns a status and warnings rather than inventing Ao.
    """
    family = str(candidate.get("family") or "").strip().lower()
    model_id = str(candidate.get("model_id") or "unknown")
    warnings: list[str] = [
        "Generic ASHRAE screening only; this is not a manufacturer performance curve.",
        "The 50 fpm result is a Zone 3 estimate; apply the conditional 30% Zone 4 reduction only when Zone 4 applicability is established.",
    ]
    try:
        airflow_value = float(airflow_per_diffuser_cfm)
    except (TypeError, ValueError):
        airflow_value = float("nan")
    room_dimensions_output = None
    if room_dimensions_m is not None:
        if isinstance(room_dimensions_m, Sequence) and not isinstance(
            room_dimensions_m, (str, bytes)
        ):
            room_dimensions_output = list(room_dimensions_m)
    result: dict[str, Any] = {
        "model_id": model_id,
        "family": family,
        "discharge_pattern": candidate.get("throw_direction"),
        "quantity": quantity if quantity is not None else candidate.get("quantity"),
        "orientation": candidate.get("orientation"),
        "airflow_per_diffuser_cfm": airflow_value,
        "mounting_height_m": mounting_height_m,
        "room_dimensions_m": room_dimensions_output,
        "area_basis": None,
        "source": "ASHRAE_Fundamentals_2025_Ch20_Table1",
        "verification_status": "generic_standard_reference_not_product_verified",
        "status": "not_screened",
        "warnings": warnings,
    }
    if isinstance(airflow_per_diffuser_cfm, bool) or not math.isfinite(airflow_value) or airflow_value <= 0:
        result["status"] = "invalid_airflow"
        warnings.append("Airflow per diffuser must be finite and positive.")
        return result
    height_limit = _catalog_ceiling_airflow_limit(mounting_height_m)
    result["catalog_ceiling_height_limit"] = height_limit
    if height_limit.get("status") in {"available", "interpolated"}:
        maximum = height_limit["max_airflow_cfm_per_diffuser"]
        height_status = (
            "above_transcribed_limit"
            if airflow_value > maximum
            else "within_transcribed_limit"
        )
        result["catalog_height_airflow_status"] = height_status
        if height_status == "above_transcribed_limit":
            warnings.append(
                "Per-diffuser airflow exceeds the transcribed page-5 ceiling-height limit; "
                "this is an unverified catalog advisory, not an automatic rejection."
            )
    else:
        result["catalog_height_airflow_status"] = height_limit.get("status")
    unsupported_square_families = {
        "3scd",
        "square_scd1_scd2_supply",
        "square_scd1_scd2_return",
        "square_scd3",
    }
    if family in unsupported_square_families:
        result["status"] = "unsupported_generic_coefficient"
        warnings.append(
            "No validated generic ASHRAE Kc3 mapping is available for this "
            "catalog family/variant; no coefficient is inferred."
        )
        return result
    jet_family = _FAMILY_MAP.get(family)
    if jet_family is None:
        result["status"] = "not_applicable_or_unknown_family"
        warnings.append("No generic ASHRAE Kc3 is configured for this diffuser family.")
        return result
    neck_size = str(candidate.get("neck_size") or "")
    area_m2 = _neck_area_m2(family, neck_size)
    if area_m2 is None or not math.isfinite(area_m2) or area_m2 <= 0:
        result["status"] = "neck_area_unavailable"
        warnings.append("A valid neck size is required to calculate the Table 1 Ao basis.")
        return result
    result["area_basis"] = "neck"

    throws: dict[str, float] = {}
    if not isinstance(target_velocities_fpm, Sequence) or isinstance(
        target_velocities_fpm, (str, bytes)
    ):
        raise ValueError("target_velocities_fpm must be a sequence of finite positive numbers")
    normalized_targets: list[float] = []
    for raw_target in target_velocities_fpm:
        if isinstance(raw_target, bool):
            raise ValueError("target velocities must be finite and positive")
        try:
            target_fpm = float(raw_target)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("target velocities must be finite and positive") from exc
        if not math.isfinite(target_fpm) or target_fpm <= 0:
            raise ValueError("target velocities must be finite and positive")
        normalized_targets.append(target_fpm)
    if not normalized_targets:
        raise ValueError("at least one target velocity is required")
    for target_fpm in normalized_targets:
        calculation = calculate_throw(
            airflow_cfm=airflow_value,
            effective_outlet_area_m2=area_m2,
            target_velocity_m_s=target_fpm * 0.00508,
            family=jet_family,
        )
        throws[str(target_fpm)] = calculation.throw_m

    room_span = None
    if room_dimensions_m is not None:
        try:
            if (
                not isinstance(room_dimensions_m, Sequence)
                or isinstance(room_dimensions_m, (str, bytes))
                or len(room_dimensions_m) < 2
            ):
                raise ValueError
            room_xy = tuple(float(value) for value in room_dimensions_m[:2])
            if any(not math.isfinite(value) or value <= 0 for value in room_xy):
                raise ValueError
            room_span = max(room_xy)
        except (TypeError, ValueError, OverflowError):
            warnings.append(
                "Room dimensions are incomplete or invalid; room-span comparison was omitted."
            )
    throw_ft = {key: value / 0.3048 for key, value in throws.items()}
    result.update({
        "status": "screened",
        "kc3": {
            JetFamily.CCD_RADIAL: 1.1,
            JetFamily.FOUR_WAY_CEILING: 3.8,
        }[jet_family],
        "ao_m2": area_m2,
        "ao_basis": "neck",
        "throw_zone3_m_by_terminal_velocity_fpm": throws,
        "throw_zone3_ft_by_terminal_velocity_fpm": throw_ft,
        "room_span_m": room_span,
        "throw_to_room_span_ratio_by_terminal_velocity_fpm": (
            {key: (value * 0.3048) / room_span for key, value in throw_ft.items()}
            if room_span else None
        ),
        "manufacturer_throw_max_ft": candidate.get("throw_max_ft"),
        "manufacturer_data_verification_status": candidate.get("verification_status"),
    })
    if candidate.get("verification_status") != "verified":
        warnings.append("Manufacturer operating-point data are not verified; do not use them as certified throw.")
    return result
