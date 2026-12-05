"""Target straight-duct friction search over the existing rectangular evaluator."""
from __future__ import annotations

import math
from dataclasses import dataclass

from .engine import (
    DuctDesignCalculationError,
    DuctDesignOptions,
    DuctSegmentInput,
    DuctSizingResult,
    evaluate_rectangular_duct,
    validate_design_inputs,
)


@dataclass(frozen=True)
class TargetFrictionSearchRequest:
    """Inputs for selecting a rectangular size near a target straight friction rate."""

    segment: DuctSegmentInput
    options: DuctDesignOptions
    target_friction_inwg_100ft: float


@dataclass(frozen=True)
class TargetFrictionSearchResult:
    """Auditable target-friction selection and the full existing sizing result."""

    sizing_result: DuctSizingResult
    target_friction_inwg_100ft: float
    friction_deviation_inwg_100ft: float

    @property
    def actual_friction_inwg_100ft(self) -> float:
        return self.sizing_result.friction_rate_inwg_100ft

    @property
    def tag(self) -> str:
        return self.sizing_result.tag

    @property
    def airflow_cfm(self) -> float:
        return self.sizing_result.airflow_cfm

    @property
    def width_in(self) -> float:
        return self.sizing_result.width_in

    @property
    def height_in(self) -> float:
        return self.sizing_result.height_in

    @property
    def velocity_fpm(self) -> float:
        return self.sizing_result.velocity_fpm

    @property
    def equivalent_diameter_in(self) -> float:
        return self.sizing_result.equivalent_diameter_in

    @property
    def reynolds_number(self) -> float:
        return self.sizing_result.reynolds_number

    @property
    def darcy_friction_factor(self) -> float:
        return self.sizing_result.darcy_friction_factor

    @property
    def straight_friction_loss_inwg(self) -> float:
        return self.sizing_result.straight_friction_loss_inwg

    @property
    def fitting_loss_inwg(self) -> float:
        return self.sizing_result.fitting_loss_inwg

    @property
    def total_modeled_loss_inwg(self) -> float:
        return self.sizing_result.total_modeled_loss_inwg

    @property
    def warnings(self) -> tuple[str, ...]:
        return self.sizing_result.warnings


def _candidate_indices(minimum: float, maximum: float, step: float) -> range:
    """Return the same zero-based increment grid convention used by ``size_rect``."""
    start = math.ceil(minimum / step - 1e-10)
    end = math.floor(maximum / step + 1e-10)
    return range(start, end + 1)


def _candidate_dimensions(options: DuctDesignOptions):
    for height_index in _candidate_indices(
        options.min_height_in, options.max_height_in, options.size_step_in
    ):
        height = height_index * options.size_step_in
        for width_index in _candidate_indices(
            options.min_width_in, options.max_width_in, options.size_step_in
        ):
            width = width_index * options.size_step_in
            aspect_ratio = max(width, height) / min(width, height)
            if aspect_ratio <= options.max_aspect_ratio:
                yield width, height


def search_target_friction(request: TargetFrictionSearchRequest) -> TargetFrictionSearchResult:
    """Select the valid rectangular candidate closest to the requested friction rate.

    The target is an optimization objective, not a maximum-friction constraint.
    ``DuctDesignOptions.max_friction_inwg_100ft`` is validated as part of the
    shared options model but is intentionally not applied by this search.
    Maximum velocity, dimensions, size increments, and aspect ratio remain
    hard constraints. Ties are deterministic: target deviation, area, distance
    from square, width, then height.
    """
    if (
        not math.isfinite(request.target_friction_inwg_100ft)
        or request.target_friction_inwg_100ft <= 0
    ):
        raise DuctDesignCalculationError(
            "Target friction rate must be finite and positive."
        )

    segment = validate_design_inputs((request.segment,), request.options)[0]
    candidates: list[TargetFrictionSearchResult] = []
    for width, height in _candidate_dimensions(request.options):
        sizing_result = evaluate_rectangular_duct(
            segment, width, height, request.options
        )
        if sizing_result.velocity_fpm > request.options.max_velocity_fpm:
            continue
        deviation = abs(
            sizing_result.friction_rate_inwg_100ft
            - request.target_friction_inwg_100ft
        )
        candidates.append(
            TargetFrictionSearchResult(
                sizing_result=sizing_result,
                target_friction_inwg_100ft=request.target_friction_inwg_100ft,
                friction_deviation_inwg_100ft=deviation,
            )
        )

    if not candidates:
        raise DuctDesignCalculationError(
            f"No rectangular duct size within {request.options.min_width_in:g}–"
            f"{request.options.max_width_in:g} in width and "
            f"{request.options.min_height_in:g}–{request.options.max_height_in:g} in height "
            "satisfies the maximum velocity and aspect-ratio constraints."
        )

    selected = min(
        candidates,
        key=lambda item: (
            item.friction_deviation_inwg_100ft,
            item.sizing_result.area_sq_in,
            abs(math.log(item.width_in / item.height_in)),
            item.width_in,
            item.height_in,
        ),
    )
    return selected
