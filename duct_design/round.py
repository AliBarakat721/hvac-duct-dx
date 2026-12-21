"""Round-duct sizing using the shared HVAC air-property and Darcy friction models.

Inputs/outputs use CFM, ft, inches, fpm and in.w.g. Internal calculations are SI.
The module intentionally reuses the established air-property and friction-factor
implementation from :mod:`duct_design.engine`; it does not introduce a second
Colebrook or air-property model.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

try:
    from .catalog import DuctCatalogRepository
except ImportError:  # The catalog-backed conversion is supplied by newer app builds.
    DuctCatalogRepository = None

from .engine import (
    CFM_TO_M3_S,
    FT_TO_M,
    IN_TO_M,
    PA_PER_100FT_TO_IN_WG,
    PA_PER_IN_WG,
    DuctDesignCalculationError,
    _finite_positive,
    _friction_factor,
    air_properties,
)

_FPM_PER_M_S = 196.850394
_DUCT_CATALOG = DuctCatalogRepository() if DuctCatalogRepository is not None else None


def _airflow_m3_s(airflow_cfm: float) -> float:
    """Use the same catalog-backed CFM conversion as rectangular duct sizing."""
    factor_l_s_per_cfm = (
        _DUCT_CATALOG.get_conversion_factor("L/s per cfm")
        if _DUCT_CATALOG is not None else None
    )
    cfm_to_m3_s = (
        factor_l_s_per_cfm / 1000.0
        if factor_l_s_per_cfm is not None else CFM_TO_M3_S
    )
    return airflow_cfm * cfm_to_m3_s


@dataclass(frozen=True)
class RoundDuctOptions:
    """Round-duct design limits and air/material properties."""

    max_velocity_fpm: float = 1500.0
    max_friction_inwg_100ft: float = 0.08
    min_diameter_in: float = 4.0
    max_diameter_in: float = 48.0
    diameter_step_in: float = 1.0
    air_temperature_c: float = 20.0
    absolute_pressure_kpa: float = 101.325
    roughness_mm: float = 0.09
    roughness_material: str | None = None
    roughness_condition: str | None = None


@dataclass(frozen=True)
class RoundDuctInput:
    """One constant-flow round duct segment."""

    tag: str
    airflow_cfm: float
    length_ft: float
    fitting_k: float = 0.0


@dataclass(frozen=True)
class RoundDuctResult:
    tag: str
    airflow_cfm: float
    length_ft: float
    diameter_in: float
    area_sq_in: float
    velocity_fpm: float
    reynolds_number: float
    darcy_friction_factor: float
    friction_rate_inwg_100ft: float
    straight_friction_loss_inwg: float
    fitting_loss_inwg: float
    total_modeled_loss_inwg: float
    velocity_pressure_inwg: float
    warnings: tuple[str, ...] = ()


def validate_round_options(options: RoundDuctOptions) -> None:
    for name, value in (
        ("maximum velocity", options.max_velocity_fpm),
        ("maximum friction rate", options.max_friction_inwg_100ft),
        ("minimum diameter", options.min_diameter_in),
        ("maximum diameter", options.max_diameter_in),
        ("diameter increment", options.diameter_step_in),
        ("absolute pressure", options.absolute_pressure_kpa),
    ):
        _finite_positive(name, value)
    _finite_positive("absolute roughness", options.roughness_mm, allow_zero=True)
    if options.max_diameter_in < options.min_diameter_in:
        raise DuctDesignCalculationError("Maximum diameter is below minimum diameter.")
    if not math.isfinite(options.air_temperature_c) or options.air_temperature_c <= -273.15:
        raise DuctDesignCalculationError("Air temperature must be above absolute zero.")
    if (options.roughness_material is None) != (options.roughness_condition is None):
        raise DuctDesignCalculationError(
            "Select both a duct roughness material and condition, or leave both unset."
        )
    if options.roughness_material is not None and (
        not isinstance(options.roughness_material, str)
        or not isinstance(options.roughness_condition, str)
        or not options.roughness_material.strip()
        or not options.roughness_condition.strip()
    ):
        raise DuctDesignCalculationError(
            "Duct roughness material and condition cannot be blank."
        )


def evaluate_round_duct(
    segment: RoundDuctInput, diameter_in: float, options: RoundDuctOptions
) -> RoundDuctResult:
    """Evaluate one specified round section with Darcy-Weisbach straight loss."""
    validate_round_options(options)
    _finite_positive("airflow", segment.airflow_cfm)
    _finite_positive("duct length", segment.length_ft)
    _finite_positive("fitting K", segment.fitting_k, allow_zero=True)
    _finite_positive("duct diameter", diameter_in)

    diameter_m = diameter_in * IN_TO_M
    area_m2 = math.pi * diameter_m**2 / 4.0
    flow_m3_s = _airflow_m3_s(segment.airflow_cfm)
    velocity_m_s = flow_m3_s / area_m2
    density, viscosity = air_properties(
        options.air_temperature_c, options.absolute_pressure_kpa
    )
    reynolds = density * velocity_m_s * diameter_m / viscosity
    selected_roughness_mm = options.roughness_mm
    if options.roughness_material is not None:
        get_roughness = getattr(_DUCT_CATALOG, "get_duct_roughness", None)
        if not callable(get_roughness):
            raise DuctDesignCalculationError(
                "The duct roughness reference database is unavailable."
            )
        selected_roughness = get_roughness(
            options.roughness_material, options.roughness_condition
        )
        if selected_roughness is None:
            raise DuctDesignCalculationError(
                "The selected duct roughness material/condition is not present in the reference database."
            )
        try:
            selected_roughness_mm = float(selected_roughness["roughness_mm"])
        except (KeyError, TypeError, ValueError) as exc:
            raise DuctDesignCalculationError(
                "The selected duct roughness reference has no valid roughness_mm value."
            ) from exc
        _finite_positive("catalog absolute roughness", selected_roughness_mm, allow_zero=True)
    friction_factor, transitional = _friction_factor(
        reynolds, diameter_m, selected_roughness_mm / 1000.0
    )
    dynamic_pressure_pa = 0.5 * density * velocity_m_s**2
    length_m = segment.length_ft * FT_TO_M
    straight_loss_pa = friction_factor * (length_m / diameter_m) * dynamic_pressure_pa
    fitting_loss_pa = segment.fitting_k * dynamic_pressure_pa
    friction_gradient_pa_m = straight_loss_pa / length_m
    warnings = (
        ("Transitional Reynolds number: friction estimate requires engineering review.",)
        if transitional
        else ()
    )
    return RoundDuctResult(
        tag=segment.tag,
        airflow_cfm=segment.airflow_cfm,
        length_ft=segment.length_ft,
        diameter_in=float(diameter_in),
        area_sq_in=math.pi * diameter_in**2 / 4.0,
        velocity_fpm=velocity_m_s * _FPM_PER_M_S,
        reynolds_number=reynolds,
        darcy_friction_factor=friction_factor,
        friction_rate_inwg_100ft=friction_gradient_pa_m * PA_PER_100FT_TO_IN_WG,
        straight_friction_loss_inwg=straight_loss_pa / PA_PER_IN_WG,
        fitting_loss_inwg=fitting_loss_pa / PA_PER_IN_WG,
        total_modeled_loss_inwg=(straight_loss_pa + fitting_loss_pa) / PA_PER_IN_WG,
        velocity_pressure_inwg=dynamic_pressure_pa / PA_PER_IN_WG,
        warnings=warnings,
    )


def _diameter_candidates(options: RoundDuctOptions):
    step = options.diameter_step_in
    first = math.ceil(options.min_diameter_in / step - 1e-10)
    last = math.floor(options.max_diameter_in / step + 1e-10)
    for index in range(first, last + 1):
        yield index * step


def size_round_duct(segment: RoundDuctInput, options: RoundDuctOptions) -> RoundDuctResult:
    """Select the smallest feasible diameter on the configured diameter grid."""
    validate_round_options(options)
    _finite_positive("airflow", segment.airflow_cfm)
    _finite_positive("duct length", segment.length_ft)
    _finite_positive("fitting K", segment.fitting_k, allow_zero=True)
    feasible = []
    for diameter in _diameter_candidates(options):
        result = evaluate_round_duct(segment, diameter, options)
        if (
            result.velocity_fpm <= options.max_velocity_fpm
            and result.friction_rate_inwg_100ft <= options.max_friction_inwg_100ft
        ):
            feasible.append(result)
    if not feasible:
        raise DuctDesignCalculationError(
            f"No round diameter within {options.min_diameter_in:g}–"
            f"{options.max_diameter_in:g} in meets velocity and friction limits."
        )
    return min(feasible, key=lambda item: (item.area_sq_in, item.diameter_in))


def rectangular_equivalent_diameter_in(width_in: float, height_in: float) -> float:
    """Huebscher equal-friction round equivalent for a rectangular duct."""
    _finite_positive("duct width", width_in)
    _finite_positive("duct height", height_in)
    return 1.30 * (width_in * height_in) ** 0.625 / (width_in + height_in) ** 0.25


def equivalent_rectangular_dimensions(
    diameter_in: float,
    *,
    min_width_in: float = 4.0,
    max_width_in: float = 48.0,
    min_height_in: float = 4.0,
    max_height_in: float = 48.0,
    size_step_in: float = 1.0,
    max_aspect_ratio: float = 4.0,
    tolerance_pct: float = 2.0,
) -> tuple[float, float]:
    """Find the closest permitted rectangular Huebscher equivalent.

    The result is a geometric equivalent candidate, not a claim of identical
    construction, fitting loss, acoustic behavior, or available commercial size.
    """
    _finite_positive("equivalent diameter", diameter_in)
    for name, value in (
        ("minimum width", min_width_in), ("maximum width", max_width_in),
        ("minimum height", min_height_in), ("maximum height", max_height_in),
        ("size increment", size_step_in), ("maximum aspect ratio", max_aspect_ratio),
        ("equivalent-diameter tolerance", tolerance_pct),
    ):
        _finite_positive(name, value)
    if max_width_in < min_width_in or max_height_in < min_height_in:
        raise DuctDesignCalculationError("Maximum rectangular dimension is below minimum.")
    if max_aspect_ratio < 1.0:
        raise DuctDesignCalculationError("Maximum aspect ratio must be at least 1.0.")
    candidates = []
    w0, w1 = math.ceil(min_width_in / size_step_in), math.floor(max_width_in / size_step_in)
    h0, h1 = math.ceil(min_height_in / size_step_in), math.floor(max_height_in / size_step_in)
    for hi in range(h0, h1 + 1):
        height = hi * size_step_in
        for wi in range(w0, w1 + 1):
            width = wi * size_step_in
            if max(width, height) / min(width, height) > max_aspect_ratio:
                continue
            equivalent = rectangular_equivalent_diameter_in(width, height)
            deviation = abs(equivalent - diameter_in) / diameter_in * 100.0
            if deviation <= tolerance_pct:
                candidates.append((deviation, width * height, abs(width - height), width, height))
    if not candidates:
        raise DuctDesignCalculationError(
            "No rectangular size matches the requested equivalent diameter within tolerance."
        )
    selected = min(candidates)
    return selected[3], selected[4]
