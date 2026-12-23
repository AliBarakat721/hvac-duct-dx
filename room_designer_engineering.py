"""Engineering-safe throw resolution and apply gates for Room Designer.

SCD1/SCD2 throw-label ordering and direction factors are owner-reviewed and may
support preliminary distribution only; they are not manufacturer verification.
SCD3 and Round CCD source throw definitions remain blocked where their
terminal-velocity basis is unresolved. Generic ASHRAE Zone 3 estimates remain a
separate preliminary method and are never relabelled as product data.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ThrowDecision:
    throw_m: float | None
    status: str
    metadata: dict[str, Any]
    warnings: tuple[str, ...] = ()


def _positive(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number > 0 else None


@dataclass(frozen=True)
class P4RoomDesignerSpec:
    """Adapter from the Phase 4 result contract to Room Designer's spec API."""

    model: str
    size_label: str
    qty: int
    cfm_per_unit: float
    kind: str
    family_id: str
    discharge_pattern: str
    throw_t50_ft: float | None
    throw_m: float | None
    throw_target_velocity_fpm: float | None
    throw_target_velocity_m_s: float | None
    throw_t100_ft: float | None
    throw_basis_verified: bool
    throw_data_complete: bool
    verification_status: str
    throw_profile_status: str
    throw_profile_points_ft: dict[str, float]
    base_throw_t50_ft: float | None
    throw_direction_factor_range: dict[str, float]
    throw_direction_factor_ranges: dict[str, dict[str, float]]
    face_width_m: float | None
    face_height_m: float | None
    neck_width_m: float | None
    neck_height_m: float | None
    face_dimensions_verified: bool
    dimensions_basis: str
    source: dict[str, Any]
    warnings: tuple[str, ...] = ()


def p4_room_designer_spec(
    result: object,
    *,
    discharge_pattern: str | None = None,
) -> P4RoomDesignerSpec:
    """Convert a selected P4 candidate without losing family or throw provenance.

    SCD1/SCD2 requires an explicit discharge pattern. Its user-reviewed throw
    mapping and direction factor are preliminary only; they never become
    manufacturer verification or engineering approval.
    """
    payload = result.as_dict() if hasattr(result, "as_dict") else dict(result or {})
    if str(payload.get("status") or "").casefold() not in {"selected", "selected_candidate"}:
        raise ValueError("A current selected Phase 4 diffuser result is required.")
    candidate = dict(payload.get("candidate") or {})
    family = str(candidate.get("family") or payload.get("family") or "").strip().lower()
    if family == "square_scd1_scd2_return":
        raise ValueError("A return diffuser cannot be used as a supply placement.")
    allowed_patterns = {"1-way", "2-way-opposed", "2-way-corner", "3-way", "4-way"}
    variant = str(candidate.get("variant") or "").strip().lower()
    variant_pattern = {
        "one_way": "1-way",
        "three_way": "3-way",
    }
    pattern = str(discharge_pattern or variant_pattern.get(variant, "")).strip().lower()
    if family == "square_scd1_scd2_supply" and pattern not in allowed_patterns:
        raise ValueError(
            "SCD1/SCD2 needs an explicit 1-way, 2-way, 3-way, or 4-way discharge pattern."
        )
    if family == "square_scd3" and variant == "two_way" and pattern not in {
        "2-way-opposed", "2-way-corner"
    }:
        raise ValueError(
            "SCD3 two-way variant needs an explicit opposed or corner discharge direction."
        )
    if family == "square_scd3" and pattern not in allowed_patterns:
        raise ValueError("SCD3 needs its explicit catalog discharge variant.")
    if family not in {
        "square_scd1_scd2_supply", "square_scd3", "round_ccd_supply",
        "square_scd1_scd2_return",
    }:
        raise ValueError(f"Unsupported Phase 4 Room Designer family: {family!r}")

    kind = "round" if family == "round_ccd_supply" else (
        "square3" if family == "square_scd3" else "square"
    )
    points = {
        str(key): float(value)
        for key, value in dict(candidate.get("throw_profile_points_ft") or {}).items()
        if _positive(value) is not None
    }
    factor_ranges = dict(candidate.get("throw_direction_factor_ranges") or {})
    factor = dict(factor_ranges.get(pattern) or {})
    throw_t50 = _positive(points.get("50.0"))
    if family == "square_scd1_scd2_supply":
        if throw_t50 is None or _positive(factor.get("max")) is None:
            raise ValueError(
                "The selected SCD1/SCD2 operating point has no valid owner-reviewed T50 profile."
            )
        # Conservative upper factor for preliminary coverage only.
        throw_t50 *= float(factor["max"])
    else:
        throw_t50 = None
    scd3_points_m = {
        str(key): float(value)
        for key, value in dict(candidate.get("throw_profile_points_m") or {}).items()
        if _positive(value) is not None
    }
    scd3_throw_m = (
        _positive(scd3_points_m.get("0.25"))
        if family == "square_scd3" else None
    )
    scd3_target_m_s = 0.25 if scd3_throw_m is not None else None
    scd3_target_fpm = (
        scd3_target_m_s / 0.3048 * 60.0
        if scd3_target_m_s is not None else None
    )

    return P4RoomDesignerSpec(
        model=str(candidate.get("model_id") or payload.get("model_id") or "P4 diffuser"),
        size_label=str(candidate.get("neck_size") or payload.get("neck_size") or ""),
        qty=int(payload.get("quantity") or 1),
        cfm_per_unit=float(payload.get("airflow_per_diffuser_cfm") or 0.0),
        kind=kind,
        family_id=family,
        discharge_pattern=pattern or "4-way",
        throw_t50_ft=throw_t50,
        throw_m=scd3_throw_m,
        throw_target_velocity_fpm=scd3_target_fpm,
        throw_target_velocity_m_s=scd3_target_m_s,
        throw_t100_ft=_positive(points.get("100.0")),
        throw_basis_verified=False,
        throw_data_complete=bool(points),
        verification_status=str(candidate.get("verification_status") or "not_verified"),
        throw_profile_status=str(candidate.get("throw_profile_status") or "not_verified"),
        throw_profile_points_ft=points,
        base_throw_t50_ft=_positive(points.get("50.0")),
        throw_direction_factor_range=factor,
        throw_direction_factor_ranges={
            str(key): dict(value)
            for key, value in factor_ranges.items()
            if isinstance(value, dict)
        },
        face_width_m=(
            _positive(candidate.get("face_width_m"))
            if candidate.get("face_dimensions_verified") is True else None
        ),
        face_height_m=(
            _positive(candidate.get("face_height_m"))
            if candidate.get("face_dimensions_verified") is True else None
        ),
        neck_width_m=_positive(candidate.get("neck_width_m")),
        neck_height_m=_positive(candidate.get("neck_height_m")),
        face_dimensions_verified=bool(
            candidate.get("face_dimensions_verified") is True
            and _positive(candidate.get("face_width_m")) is not None
            and _positive(candidate.get("face_height_m")) is not None
        ),
        dimensions_basis=(
            "manufacturer_face_dimensions"
            if candidate.get("face_dimensions_verified") is True
            and _positive(candidate.get("face_width_m")) is not None
            and _positive(candidate.get("face_height_m")) is not None
            else "nominal_size_proxy"
        ),
        source={
            "catalog_id": payload.get("catalog_id"),
            "catalog_version": payload.get("catalog_version"),
            "approval_status": candidate.get("approval_status", "NOT_VERIFIED"),
            "selection_authority": candidate.get("selection_authority", "not_verified"),
            "preliminary_selection_eligible": candidate.get("preliminary_selection_eligible") is True,
            "face_dimensions_verified": face_dimensions_verified,
            "face_width_m": _positive(candidate.get("face_width_m")),
            "face_height_m": _positive(candidate.get("face_height_m")),
            "neck_width_m": _positive(candidate.get("neck_width_m")),
            "neck_height_m": _positive(candidate.get("neck_height_m")),
            "dimensions_basis": (
                "manufacturer_face_dimensions" if face_dimensions_verified
                else "nominal_size_proxy"
            ),
            "source_pdf": candidate.get("source_pdf"),
            "source_pdf_sha256": candidate.get("source_pdf_sha256"),
            "source_pdf_page": candidate.get("source_pdf_page"),
            "source_printed_page": candidate.get("source_printed_page"),
            "source_table_id": candidate.get("source_table_id"),
            "source_row_id": candidate.get("source_row_id"),
            "throw_profile_source_bracket": candidate.get("throw_profile_source_bracket"),
            "raw_throw_label": candidate.get("throw_label"),
            "throw_profile_status": candidate.get("throw_profile_status"),
            "throw_profile_review_basis": candidate.get("throw_profile_review_basis"),
            "source_verification_status": candidate.get("source_verification_status"),
            "throw_profile_points_m": scd3_points_m,
            "throw_direction_factor_range": factor,
        },
        warnings=tuple(str(item) for item in payload.get("warnings", ())),
    )


def resolve_room_designer_throw(spec: object, *, mounting_height_m: float) -> ThrowDecision:
    """Resolve the 50 fpm placement distance without relabelling vendor data.

    A manufacturer T50 is used only when both its throw basis and operating
    point are explicitly verified. Otherwise a generic ASHRAE Zone 3 estimate
    is returned for preliminary placement. Unsupported families fail closed.
    """
    height = _positive(mounting_height_m)
    if height is None:
        return ThrowDecision(None, "invalid_mounting_height", {}, (
            "A finite positive ceiling/mounting height is required.",))

    if (
        getattr(spec, "throw_basis_verified", False) is True
        and getattr(spec, "throw_data_complete", False) is True
        and str(getattr(spec, "verification_status", "")).strip().casefold() == "verified"
    ):
        throw_ft = _positive(getattr(spec, "throw_t50_ft", None))
        if throw_ft is not None:
            return ThrowDecision(
                throw_ft * 0.3048,
                "manufacturer_verified_t50",
                {
                    "method": "manufacturer_catalog_T50",
                    "target_velocity_fpm": 50.0,
                    "verification_status": "verified",
                    "source_model": str(getattr(spec, "model", "")),
                    "area_basis": "manufacturer_test_basis",
                    "zone4_50fpm_reduction_applied": False,
                },
            )

    kind = str(getattr(spec, "kind", "")).strip().casefold()
    family_id = str(getattr(spec, "family_id", "") or "").strip().casefold()
    discharge_pattern = str(getattr(spec, "discharge_pattern", "") or "").strip().casefold()

    if family_id == "square_scd1_scd2_supply":
        if (
            getattr(spec, "throw_profile_status", "") != "owner_reviewed"
            or discharge_pattern not in {"1-way", "2-way-opposed", "2-way-corner", "3-way", "4-way"}
        ):
            return ThrowDecision(None, "throw_profile_not_verified", {}, (
                "SCD1/SCD2 requires an owner-reviewed three-velocity throw profile and an explicit discharge pattern.",
            ))
        throw_ft = _positive(getattr(spec, "throw_t50_ft", None))
        if throw_ft is None:
            return ThrowDecision(None, "owner_reviewed_throw_unavailable", {}, (
                "The selected SCD1/SCD2 operating point has no valid T50 value.",
            ))
        factor = dict(getattr(spec, "throw_direction_factor_range", {}) or {})
        return ThrowDecision(
            throw_ft * 0.3048,
            "owner_reviewed_preliminary",
            {
                "method": "owner_reviewed_SCD1_SCD2_catalog_throw",
                "base_throw_t50_ft": getattr(spec, "throw_profile_points_ft", {}).get("50.0"),
                "direction_factor_range": factor,
                "applied_direction_factor": factor.get("max"),
                "discharge_pattern": discharge_pattern,
                "throw_profile_status": "owner_reviewed",
                "verification_status": "not_manufacturer_verified",
                "approval_status": "PRELIMINARY",
                "target_velocity_fpm": 50.0,
                "source": dict(getattr(spec, "source", {}) or {}),
            },
            (
                "SCD1/SCD2 T150/T100/T50 label mapping and direction factors are owner-reviewed, not manufacturer-verified.",
                "The conservative upper direction factor was used for preliminary coverage only; engineering approval remains blocked.",
            ),
        )

    if family_id == "square_scd3":
        throw_m = _positive(getattr(spec, "throw_m", None))
        target_m_s = _positive(getattr(spec, "throw_target_velocity_m_s", None))
        target_fpm = _positive(getattr(spec, "throw_target_velocity_fpm", None))
        if (
            getattr(spec, "throw_profile_status", "") != "owner_reviewed"
            or throw_m is None or target_m_s is None or target_fpm is None
        ):
            return ThrowDecision(None, "unsupported_family_throw_basis", {}, (
                "SCD3 requires an owner-reviewed source throw point at its printed terminal velocity; generic square Kc3 is not inferred.",
            ))
        return ThrowDecision(
            throw_m,
            "owner_reviewed_preliminary",
            {
                "method": "owner_reviewed_SCD3_printed_terminal_velocity",
                "target_velocity_m_s": target_m_s,
                "target_velocity_fpm": target_fpm,
                "throw_profile_status": "owner_reviewed",
                "verification_status": "not_manufacturer_verified",
                "approval_status": "PRELIMINARY",
                "variant": getattr(spec, "discharge_pattern", None),
                "source": dict(getattr(spec, "source", {}) or {}),
            },
            (
                "SCD3 throw is preserved at the printed 0.25 m/s terminal velocity (49.21 fpm); it is not rounded or relabelled as T50.",
                "This owner-reviewed transcription is preliminary only, not manufacturer verification or engineering approval.",
            ),
        )
    if family_id == "square_scd1_scd2_return":
        return ThrowDecision(None, "unsupported_family_throw_basis", {}, (
            "A return diffuser has no supply throw profile; generic square Kc3 is not inferred.",
        ))
    if family_id == "round_ccd_supply":
        family = "ccd-supply"
    elif family_id in {"4scd", "square_scd4_supply"} and discharge_pattern == "4-way":
        family = "4scd"
    elif not family_id and kind == "round":
        family = "ccd-supply"
    else:
        return ThrowDecision(None, "unsupported_family_variant", {}, (
            "A square diffuser cannot be mapped to generic 4-way ASHRAE coefficients without an explicit supported 4-way family identity.",
        ))
    airflow = _positive(getattr(spec, "cfm_per_unit", None))
    size = str(getattr(spec, "size_label", "") or "").strip()
    if family is None or airflow is None or not size:
        return ThrowDecision(None, "insufficient_selection_data", {}, (
            "The selected diffuser does not provide a supported family, neck size, and positive airflow.",))

    from air_distribution.selection import evaluate_selected_diffuser_screening

    screening = evaluate_selected_diffuser_screening(
        {
            "model_id": str(getattr(spec, "model", "unknown")),
            "family": family,
            "neck_size": size,
            "throw_direction": (
                "radial-horizontal" if family == "ccd-supply"
                else "four-way-horizontal" if family == "4scd"
                else "three-way-horizontal"
            ),
            "verification_status": str(
                getattr(spec, "verification_status", "transcribed_needs_vendor_confirmation")
            ),
        },
        airflow_per_diffuser_cfm=airflow,
        quantity=int(getattr(spec, "qty", 1) or 1),
        mounting_height_m=height,
        target_velocities_fpm=(50.0, 100.0, 150.0),
    )
    if screening.get("status") != "screened":
        return ThrowDecision(
            None,
            str(screening.get("status") or "ashrae_screening_unavailable"),
            screening,
            tuple(screening.get("warnings", ())) + (
                "Automatic placement is blocked because no defensible 50 fpm throw is available.",
            ),
        )

    throw_m = _positive(
        screening.get("throw_zone3_m_by_terminal_velocity_fpm", {}).get("50.0")
    )
    if throw_m is None:
        return ThrowDecision(None, "invalid_ashrae_throw_result", screening, (
            "ASHRAE screening did not return a finite positive 50 fpm throw.",))

    screening = {
        **screening,
        "method": "ASHRAE_Fundamentals_2025_Ch20_Zone3_Eq4_Eq5",
        "equation": "X = Kc3 * Qo / (Vx * sqrt(Ao))",
        "equation_units": {
            "Qo": "m3/s",
            "Vx": "m/s",
            "Ao": "m2",
            "X": "m",
        },
        "target_velocity_fpm": 50.0,
        "throw_m": throw_m,
        "throw_ft": throw_m / 0.3048,
        "verification_status": "generic_standard_reference_not_product_verified",
        "zone4_50fpm_reduction_applied": False,
        "approval_status": "PRELIMINARY",
    }
    return ThrowDecision(
        throw_m,
        "preliminary_ashrae_zone3",
        screening,
        tuple(screening.get("warnings", ())) + (
            "This generic Zone 3 estimate is for preliminary placement only; it is not a manufacturer-certified throw or ADPI result.",
            "The conditional 30% Zone 4 reduction was not applied because Zone 4 applicability has not been established.",
        ),
    )


def room_layout_apply_blockers(
    *,
    geometry_valid: bool,
    layout_stale: bool,
    validation_errors: list[str] | tuple[str, ...],
    active_spec: object | None,
    active_option_key: str | None,
    active_operating_point_signature: str | None,
    active_throw_m: float | None,
    supply_count: int,
    placements: list[object] | tuple[object, ...],
    return_warnings: list[str] | tuple[str, ...],
) -> tuple[str, ...]:
    """Return hard blockers for saving a Room Designer layout as a draft."""
    placements = tuple(placements)
    blockers: list[str] = []
    if not geometry_valid:
        blockers.append("Room geometry is invalid.")
    if active_spec is None:
        blockers.append("No diffuser candidate is selected.")
    if _positive(active_throw_m) is None:
        blockers.append("No valid source-based throw profile is available at the selected terminal velocity.")
    if isinstance(supply_count, bool) or supply_count < 1:
        blockers.append("At least one supply diffuser must be placed.")
    supply_placements = [item for item in placements if hasattr(item, "throw_basis")]
    if len(supply_placements) != supply_count:
        blockers.append("The placed supply diffuser count does not match the saved layout count.")
    if supply_count > 0 and (
        not isinstance(active_option_key, str) or not active_option_key.strip()
    ):
        blockers.append("No stable selected diffuser identity is available.")
    if supply_count > 0 and (
        not isinstance(active_operating_point_signature, str)
        or not active_operating_point_signature.strip()
    ):
        blockers.append("No current diffuser operating-point signature is available.")
    if any(
        getattr(item, "diffuser_option_key", None) != active_option_key
        for item in supply_placements
    ):
        blockers.append("Placed supply diffusers do not match the currently selected diffuser candidate.")
    if any(
        getattr(item, "diffuser_operating_point_signature", None)
        != active_operating_point_signature
        for item in supply_placements
    ):
        blockers.append("Placed supply diffusers do not match the current airflow/throw operating point.")
    if layout_stale:
        blockers.append("The current diffuser layout is stale.")
    blockers.extend(str(item) for item in validation_errors if str(item).strip())
    if any(bool(getattr(item, "stale", False)) for item in placements):
        blockers.append("One or more diffuser placements are stale.")
    if any(
        hasattr(item, "throw_basis")
        and (
            not isinstance(getattr(item, "throw_basis", None), str)
            or getattr(item, "throw_basis").strip().casefold()
            in {"", "legacy_unverified", "unknown", "none"}
        )
        for item in placements
    ):
        blockers.append("One or more supply diffusers have no traceable throw basis.")
    blockers.extend(str(item) for item in return_warnings if str(item).strip())
    return tuple(dict.fromkeys(blockers))


__all__ = [
    "ThrowDecision",
    "P4RoomDesignerSpec",
    "p4_room_designer_spec",
    "resolve_room_designer_throw",
    "room_layout_apply_blockers",
]
