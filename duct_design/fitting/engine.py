"""Coefficient-driven HVAC fitting and dynamic pressure-loss calculations."""
from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import replace

from ..engine import CFM_TO_M3_S, IN_TO_M, PA_PER_IN_WG
from ..air_density import validate_air_density
from .geometry_consistency import GeometryBinding, GeometryConsistencyError, validate_geometry_consistency
from .models import (
    CoefficientSource,
    CoefficientValidity,
    FittingApplicabilityResult,
    FittingApplicabilityStatus,
    FittingCalculationStatus,
    FittingCoefficient,
    FittingGeometry,
    FittingInput,
    FittingInteractionStatus,
    FittingIntegrationResult,
    FittingLossResult,
    FittingType,
    ReferenceVelocity,
    UncertaintyStatus,
)

FPM_TO_M_S = 0.00508


class FittingCalculationError(ValueError):
    """Invalid fitting geometry, coefficient, flow, or integration input."""


def _number(value: object) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _positive(value: object) -> bool:
    return _number(value) and value > 0


def _nonnegative(value: object) -> bool:
    return _number(value) and value >= 0


def _area_m2(width_in: float | None, height_in: float | None) -> float | None:
    if width_in is None or height_in is None:
        return None
    if not _positive(width_in) or not _positive(height_in):
        raise FittingCalculationError("Rectangular fitting dimensions must be finite and positive.")
    return width_in * IN_TO_M * height_in * IN_TO_M


def _round_area_m2(diameter_in: float | None) -> float | None:
    if diameter_in is None:
        return None
    if not _positive(diameter_in):
        raise FittingCalculationError("Round fitting diameter must be finite and positive.")
    diameter_m = diameter_in * IN_TO_M
    return math.pi * diameter_m**2 / 4.0


def _reference_area(geometry: FittingGeometry, reference: ReferenceVelocity) -> float:
    if reference in (ReferenceVelocity.INLET, ReferenceVelocity.STRAIGHT_THROUGH):
        area = _area_m2(geometry.inlet_width_in, geometry.inlet_height_in) or _round_area_m2(geometry.inlet_diameter_in)
    elif reference is ReferenceVelocity.OUTLET:
        area = _area_m2(geometry.outlet_width_in, geometry.outlet_height_in) or _round_area_m2(geometry.outlet_diameter_in)
    elif reference is ReferenceVelocity.BRANCH:
        area = _area_m2(geometry.branch_width_in, geometry.branch_height_in) or _round_area_m2(geometry.branch_diameter_in)
    else:
        area = None
    if area is None:
        raise FittingCalculationError(
            f"Geometry is missing for reference velocity {reference.value}; provide an explicit reference_velocity_fpm for USER_DEFINED."
        )
    return area


def _reference_dimensions(
    geometry: FittingGeometry, reference: ReferenceVelocity,
) -> tuple[float | None, float | None, float | None]:
    if reference in (ReferenceVelocity.INLET, ReferenceVelocity.STRAIGHT_THROUGH):
        return (
            geometry.inlet_width_in,
            geometry.inlet_height_in,
            geometry.inlet_diameter_in,
        )
    if reference is ReferenceVelocity.OUTLET:
        return (
            geometry.outlet_width_in,
            geometry.outlet_height_in,
            geometry.outlet_diameter_in,
        )
    if reference is ReferenceVelocity.BRANCH:
        return (
            geometry.branch_width_in,
            geometry.branch_height_in,
            geometry.branch_diameter_in,
        )
    return None, None, None


def _reference_velocity_fpm(fitting: FittingInput) -> float:
    reference = ReferenceVelocity(fitting.coefficient.reference_velocity)
    if fitting.airflow_cfm == 0:
        return 0.0
    if fitting.reference_velocity_fpm is not None:
        if not _nonnegative(fitting.reference_velocity_fpm):
            raise FittingCalculationError(
                "Explicit reference velocity must be finite and non-negative."
            )
        if reference is not ReferenceVelocity.USER_DEFINED:
            raise FittingCalculationError(
                "Explicit reference_velocity_fpm is only valid when the coefficient "
                "reference basis is USER_DEFINED; INLET/OUTLET/BRANCH bases must be "
                "derived from their matching geometry and airflow."
            )
        return float(fitting.reference_velocity_fpm)
    if reference is ReferenceVelocity.USER_DEFINED:
        raise FittingCalculationError(
            "USER_DEFINED reference velocity requires reference_velocity_fpm."
        )
    area_m2 = _reference_area(fitting.geometry, reference)
    return fitting.airflow_cfm * CFM_TO_M3_S / area_m2 / FPM_TO_M_S


def _pressure_loss_uncertainty(
    fitting: FittingInput, velocity_fpm: float,
) -> tuple[float | None, UncertaintyStatus, tuple[str, ...]]:
    if fitting.airflow_cfm == 0:
        return (
            None,
            UncertaintyStatus.UNAVAILABLE,
            ("First-order uncertainty is not evaluated at zero design airflow.",),
        )
    uncertainty_fields = (
        ("K", fitting.coefficient.standard_uncertainty_k),
        ("air density", fitting.air_density_standard_uncertainty_kg_m3),
        ("reference velocity", fitting.reference_velocity_standard_uncertainty_fpm),
    )
    missing = tuple(name for name, value in uncertainty_fields if value is None)
    if missing:
        return (
            None,
            UncertaintyStatus.UNAVAILABLE,
            ("Standard uncertainty was not supplied for " + ", ".join(missing) + ".",),
        )
    if fitting.uncertainties_independent is not True:
        return (
            None,
            UncertaintyStatus.UNAVAILABLE,
            ("Independence of supplied uncertainties was not explicitly declared.",),
        )
    k_sigma = float(fitting.coefficient.standard_uncertainty_k)
    density_sigma = float(fitting.air_density_standard_uncertainty_kg_m3)
    velocity_sigma = float(fitting.reference_velocity_standard_uncertainty_fpm)
    velocity_m_s = velocity_fpm * FPM_TO_M_S
    velocity_sigma_m_s = velocity_sigma * FPM_TO_M_S
    dynamic_pressure_pa = 0.5 * fitting.air_density_kg_m3 * velocity_m_s**2
    terms = (
        (dynamic_pressure_pa * k_sigma) ** 2,
        (0.5 * fitting.coefficient.k * velocity_m_s**2 * density_sigma) ** 2,
        (fitting.coefficient.k * fitting.air_density_kg_m3
         * velocity_m_s * velocity_sigma_m_s) ** 2,
    )
    variance = math.fsum(terms)
    if not math.isfinite(variance):
        raise FittingCalculationError("Propagated fitting uncertainty is not finite.")
    return (
        math.sqrt(variance) / PA_PER_IN_WG,
        UncertaintyStatus.AVAILABLE,
        ("First-order RSS propagation; supplied input uncertainties declared independent.",),
    )


def _hydraulic_diameter_in(fitting: FittingInput) -> float | None:
    reference = ReferenceVelocity(fitting.coefficient.reference_velocity)
    width, height, diameter = _reference_dimensions(fitting.geometry, reference)
    if reference is ReferenceVelocity.USER_DEFINED:
        width = fitting.geometry.inlet_width_in
        height = fitting.geometry.inlet_height_in
        diameter = fitting.geometry.inlet_diameter_in
    if diameter is not None:
        return float(diameter)
    if width is not None and height is not None:
        return 2.0 * width * height / (width + height)
    return None


def _validate_geometry(geometry: FittingGeometry) -> None:
    for label, value in (
        ("angle", geometry.angle_deg),
        ("radius", geometry.radius_in),
        ("transition length", geometry.transition_length_in),
    ):
        if value is not None and (not _number(value) or value < 0):
            raise FittingCalculationError(f"Fitting {label} must be finite and non-negative.")
    if geometry.angle_deg is not None and geometry.angle_deg > 180:
        raise FittingCalculationError("Fitting angle cannot exceed 180 degrees.")
    if geometry.turning_vane_count is not None and (
        not isinstance(geometry.turning_vane_count, int) or geometry.turning_vane_count < 0
    ):
        raise FittingCalculationError("Turning vane count must be a non-negative integer.")
    if geometry.flow_direction is not None and geometry.flow_direction not in {
        "CONVERGING", "DIVERGING", "STRAIGHT", "BRANCH",
    }:
        raise FittingCalculationError(
            "Fitting flow_direction must be CONVERGING, DIVERGING, STRAIGHT, or BRANCH."
        )
    # Validate all supplied dimensions, including dimensions not selected as Vref.
    for value in (
        geometry.inlet_width_in, geometry.inlet_height_in, geometry.outlet_width_in,
        geometry.outlet_height_in, geometry.inlet_diameter_in, geometry.outlet_diameter_in,
        geometry.branch_width_in, geometry.branch_height_in, geometry.branch_diameter_in,
    ):
        if value is not None and not _positive(value):
            raise FittingCalculationError("All supplied fitting dimensions must be finite and positive.")


def validate_coefficient(coefficient: FittingCoefficient) -> None:
    if not isinstance(coefficient.coefficient_id, str) or not coefficient.coefficient_id.strip():
        raise FittingCalculationError("Fitting coefficient ID must be non-empty.")
    if not _nonnegative(coefficient.k):
        raise FittingCalculationError(f"Coefficient {coefficient.coefficient_id} K must be finite and non-negative.")
    if not isinstance(coefficient.source_reference, str) or not coefficient.source_reference.strip():
        raise FittingCalculationError(f"Coefficient {coefficient.coefficient_id} requires a source reference.")
    try:
        FittingType(coefficient.fitting_type)
        ReferenceVelocity(coefficient.reference_velocity)
        CoefficientSource(coefficient.source)
        CoefficientValidity(coefficient.validity)
    except (TypeError, ValueError) as exc:
        raise FittingCalculationError("Fitting coefficient metadata is invalid.") from exc
    if coefficient.source_version is not None and (
        not isinstance(coefficient.source_version, str)
        or not coefficient.source_version.strip()
    ):
        raise FittingCalculationError("Coefficient source_version must be non-empty when supplied.")
    if coefficient.source_database_sha256 is not None:
        digest = coefficient.source_database_sha256
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or any(character not in "0123456789abcdefABCDEF" for character in digest)
        ):
            raise FittingCalculationError(
                "Coefficient source_database_sha256 must be a 64-character hexadecimal digest."
            )
    if coefficient.evaluation_unit_system not in (None, "IP", "SI"):
        raise FittingCalculationError("Coefficient evaluation_unit_system must be IP or SI.")
    if coefficient.source_unit_system not in (None, "IP", "SI"):
        raise FittingCalculationError("Coefficient source_unit_system must be IP or SI.")
    for field_name, numeric_values in (
        ("evaluation_inputs", True),
        ("evaluation_outputs", True),
        ("evaluation_input_units", False),
        ("evaluation_output_units", False),
    ):
        records = getattr(coefficient, field_name)
        if not isinstance(records, (tuple, list)):
            raise FittingCalculationError(f"Coefficient {field_name} must be a sequence of pairs.")
        seen_names: set[str] = set()
        for pair in records:
            if not isinstance(pair, (tuple, list)) or len(pair) != 2:
                raise FittingCalculationError(
                    f"Coefficient {field_name} must contain name/value pairs."
                )
            name, value = pair
            if not isinstance(name, str) or not name.strip() or name in seen_names:
                raise FittingCalculationError(
                    f"Coefficient {field_name} contains an invalid or duplicate variable name."
                )
            seen_names.add(name)
            if numeric_values and not _number(value):
                raise FittingCalculationError(
                    f"Coefficient {field_name} values must be finite numbers."
                )
            if not numeric_values and value is not None and not isinstance(value, str):
                raise FittingCalculationError(
                    f"Coefficient {field_name} units must be strings or None."
                )
    if not isinstance(coefficient.geometry_bindings, (tuple, list)):
        raise FittingCalculationError("Coefficient geometry_bindings must be a sequence.")
    bound_variables: set[str] = set()
    for binding in coefficient.geometry_bindings:
        if (
            not isinstance(binding, (tuple, list))
            or len(binding) != 3
            or any(not isinstance(item, str) or not item.strip() for item in binding)
        ):
            raise FittingCalculationError(
                "Coefficient geometry_bindings must contain variable, geometry-field, and source-unit strings."
            )
        variable = binding[0]
        if variable in bound_variables:
            raise FittingCalculationError(
                "Coefficient geometry_bindings contains a duplicate equation variable."
            )
        bound_variables.add(variable)
    for label, value in (
        ("minimum Reynolds number", coefficient.reynolds_min),
        ("maximum Reynolds number", coefficient.reynolds_max),
        ("minimum aspect ratio", coefficient.aspect_ratio_min),
        ("maximum aspect ratio", coefficient.aspect_ratio_max),
        ("minimum airflow", coefficient.airflow_min_cfm),
        ("maximum airflow", coefficient.airflow_max_cfm),
        ("minimum velocity", coefficient.velocity_min_fpm),
        ("maximum velocity", coefficient.velocity_max_fpm),
        ("minimum radius", coefficient.radius_min_in),
        ("maximum radius", coefficient.radius_max_in),
        ("minimum transition length", coefficient.transition_length_min_in),
        ("maximum transition length", coefficient.transition_length_max_in),
        ("minimum reference width", coefficient.reference_width_min_in),
        ("maximum reference width", coefficient.reference_width_max_in),
        ("minimum reference height", coefficient.reference_height_min_in),
        ("maximum reference height", coefficient.reference_height_max_in),
        ("minimum reference diameter", coefficient.reference_diameter_min_in),
        ("maximum reference diameter", coefficient.reference_diameter_max_in),
    ):
        if value is not None and not _positive(value):
            raise FittingCalculationError(f"{label} must be finite and positive when supplied.")
    for label, value in (
        ("minimum angle", coefficient.angle_min_deg),
        ("maximum angle", coefficient.angle_max_deg),
    ):
        if value is not None and not _nonnegative(value):
            raise FittingCalculationError(
                f"{label} must be finite and non-negative when supplied."
            )
        if value is not None and value > 180:
            raise FittingCalculationError(f"{label} cannot exceed 180 degrees.")
    for label, value in (
        ("manufacturer", coefficient.manufacturer),
        ("model number", coefficient.model_number),
    ):
        if value is not None and (
            not isinstance(value, str) or not value.strip()
        ):
            raise FittingCalculationError(
                f"Coefficient {label} must be non-empty when supplied."
            )
    if coefficient.standard_uncertainty_k is not None and not _nonnegative(
        coefficient.standard_uncertainty_k
    ):
        raise FittingCalculationError(
            "Standard K uncertainty must be finite and non-negative when supplied."
        )
    if coefficient.reynolds_min is not None and coefficient.reynolds_max is not None and coefficient.reynolds_max < coefficient.reynolds_min:
        raise FittingCalculationError("Coefficient Reynolds range is reversed.")
    if coefficient.aspect_ratio_min is not None and coefficient.aspect_ratio_max is not None and coefficient.aspect_ratio_max < coefficient.aspect_ratio_min:
        raise FittingCalculationError("Coefficient aspect-ratio range is reversed.")
    if coefficient.airflow_min_cfm is not None and coefficient.airflow_max_cfm is not None and coefficient.airflow_max_cfm < coefficient.airflow_min_cfm:
        raise FittingCalculationError("Coefficient airflow range is reversed.")
    if coefficient.velocity_min_fpm is not None and coefficient.velocity_max_fpm is not None and coefficient.velocity_max_fpm < coefficient.velocity_min_fpm:
        raise FittingCalculationError("Coefficient velocity range is reversed.")
    for lower, upper, label in (
        (coefficient.angle_min_deg, coefficient.angle_max_deg, "angle"),
        (coefficient.radius_min_in, coefficient.radius_max_in, "radius"),
        (
            coefficient.transition_length_min_in,
            coefficient.transition_length_max_in,
            "transition length",
        ),
        (
            coefficient.reference_width_min_in,
            coefficient.reference_width_max_in,
            "reference width",
        ),
        (
            coefficient.reference_height_min_in,
            coefficient.reference_height_max_in,
            "reference height",
        ),
        (
            coefficient.reference_diameter_min_in,
            coefficient.reference_diameter_max_in,
            "reference diameter",
        ),
    ):
        if lower is not None and upper is not None and upper < lower:
            raise FittingCalculationError(f"Coefficient {label} range is reversed.")
    for count, label in (
        (coefficient.turning_vane_count_min, "minimum"),
        (coefficient.turning_vane_count_max, "maximum"),
    ):
        if count is not None and (
            not isinstance(count, int) or isinstance(count, bool) or count < 0
        ):
            raise FittingCalculationError(
                f"Coefficient {label} turning-vane count must be a non-negative integer."
            )
    if (
        coefficient.turning_vane_count_min is not None
        and coefficient.turning_vane_count_max is not None
        and coefficient.turning_vane_count_max < coefficient.turning_vane_count_min
    ):
        raise FittingCalculationError("Coefficient turning-vane range is reversed.")
    allowed_directions = {"CONVERGING", "DIVERGING", "STRAIGHT", "BRANCH"}
    if any(direction not in allowed_directions for direction in coefficient.flow_directions):
        raise FittingCalculationError("Coefficient flow_directions contains an unsupported direction.")
    if CoefficientValidity(coefficient.validity) is CoefficientValidity.UNSUPPORTED:
        raise FittingCalculationError(f"Coefficient {coefficient.coefficient_id} is marked UNSUPPORTED.")


def evaluate_fitting_applicability(
    fitting: FittingInput,
    *,
    reference_velocity_fpm: float | None = None,
) -> FittingApplicabilityResult:
    """Evaluate only applicability limits explicitly present in the coefficient record."""
    coefficient = fitting.coefficient
    validate_coefficient(coefficient)
    _validate_geometry(fitting.geometry)
    if coefficient.evaluation_inputs:
        try:
            bindings = tuple(GeometryBinding(*item) for item in coefficient.geometry_bindings)
            validate_geometry_consistency(
                dict(coefficient.evaluation_inputs),
                dict(coefficient.evaluation_input_units),
                fitting.geometry,
                bindings,
            )
        except (GeometryConsistencyError, TypeError, ValueError) as exc:
            raise FittingCalculationError(
                f"ASHRAE source inputs are not proven equivalent to network geometry: {exc}"
            ) from exc
    if fitting.air_dynamic_viscosity_pa_s is not None and not _positive(
        fitting.air_dynamic_viscosity_pa_s
    ):
        raise FittingCalculationError(
            "Air dynamic viscosity must be finite and positive when supplied."
        )
    if fitting.air_dynamic_viscosity_unit != "Pa.s":
        raise FittingCalculationError(
            "Invalid air_dynamic_viscosity_unit: expected Pa.s."
        )
    if fitting.distance_along_segment_in is not None and not _nonnegative(
        fitting.distance_along_segment_in
    ):
        raise FittingCalculationError(
            "Fitting distance_along_segment_in must be finite and non-negative."
        )
    for label, value in (
        ("air-density standard uncertainty", fitting.air_density_standard_uncertainty_kg_m3),
        ("reference-velocity standard uncertainty", fitting.reference_velocity_standard_uncertainty_fpm),
    ):
        if value is not None and not _nonnegative(value):
            raise FittingCalculationError(
                f"{label} must be finite and non-negative when supplied."
            )
    if fitting.uncertainties_independent is not None and not isinstance(
        fitting.uncertainties_independent, bool
    ):
        raise FittingCalculationError(
            "uncertainties_independent must be true, false, or unspecified."
        )
    reasons: list[str] = []
    not_applicable = False
    insufficient = False
    reference = ReferenceVelocity(coefficient.reference_velocity)

    try:
        velocity = (
            reference_velocity_fpm
            if reference_velocity_fpm is not None
            else _reference_velocity_fpm(fitting)
        )
    except FittingCalculationError as exc:
        velocity = None
        insufficient = True
        reasons.append(str(exc))

    ratio = None
    width, height, diameter = _reference_dimensions(fitting.geometry, reference)
    if width is not None and height is not None:
        ratio = max(width, height) / min(width, height)
    elif (
        coefficient.aspect_ratio_min is not None
        or coefficient.aspect_ratio_max is not None
    ):
        insufficient = True
        reasons.append(
            "Coefficient aspect-ratio limits require documented rectangular dimensions."
        )

    reynolds = None
    if coefficient.reynolds_min is not None or coefficient.reynolds_max is not None:
        viscosity = fitting.air_dynamic_viscosity_pa_s
        if (
            viscosity is None
            or not _positive(viscosity)
            or velocity is None
            or (
                diameter is None
                and (width is None or height is None)
            )
        ):
            insufficient = True
            reasons.append(
                "Coefficient Reynolds limits require reference dimensions, velocity, "
                "and supplied dynamic viscosity."
            )
        else:
            if diameter is not None:
                hydraulic_diameter_m = diameter * IN_TO_M
            elif height is not None:
                hydraulic_diameter_m = (
                    2.0 * width * height / (width + height) * IN_TO_M
                )
            else:
                hydraulic_diameter_m = 0.0
            reynolds = (
                fitting.air_density_kg_m3
                * velocity * FPM_TO_M_S
                * hydraulic_diameter_m
                / viscosity
            )
            if not math.isfinite(reynolds):
                insufficient = True
                reasons.append("Calculated Reynolds number is not finite.")
                reynolds = None

    checks = (
        (fitting.airflow_cfm, coefficient.airflow_min_cfm,
         coefficient.airflow_max_cfm, "airflow (CFM)"),
        (velocity, coefficient.velocity_min_fpm,
         coefficient.velocity_max_fpm, "reference velocity (FPM)"),
        (ratio, coefficient.aspect_ratio_min,
         coefficient.aspect_ratio_max, "aspect ratio"),
        (reynolds, coefficient.reynolds_min,
         coefficient.reynolds_max, "Reynolds number"),
        (
            fitting.geometry.angle_deg,
            coefficient.angle_min_deg,
            coefficient.angle_max_deg,
            "fitting angle (degrees)",
        ),
        (
            fitting.geometry.radius_in,
            coefficient.radius_min_in,
            coefficient.radius_max_in,
            "fitting radius (inches)",
        ),
        (
            fitting.geometry.transition_length_in,
            coefficient.transition_length_min_in,
            coefficient.transition_length_max_in,
            "transition length (inches)",
        ),
        (
            width,
            coefficient.reference_width_min_in,
            coefficient.reference_width_max_in,
            "reference width (inches)",
        ),
        (
            height,
            coefficient.reference_height_min_in,
            coefficient.reference_height_max_in,
            "reference height (inches)",
        ),
        (
            diameter,
            coefficient.reference_diameter_min_in,
            coefficient.reference_diameter_max_in,
            "reference diameter (inches)",
        ),
        (
            fitting.geometry.turning_vane_count,
            coefficient.turning_vane_count_min,
            coefficient.turning_vane_count_max,
            "turning-vane count",
        ),
    )
    for actual, lower, upper, label in checks:
        if lower is None and upper is None:
            continue
        if actual is None:
            insufficient = True
            continue
        if (lower is not None and actual < lower) or (
            upper is not None and actual > upper
        ):
            not_applicable = True
            reasons.append(
                f"{label} {actual:g} is outside documented coefficient limits "
                f"[{lower if lower is not None else '-inf'}, "
                f"{upper if upper is not None else 'inf'}]."
            )

    fitting_type = FittingType(fitting.fitting_type)
    if fitting_type is not FittingType(coefficient.fitting_type):
        not_applicable = True
        reasons.append("Coefficient fitting type does not match the evaluated fitting.")
    if fitting_type is FittingType.TEE_STRAIGHT_THROUGH and reference is not ReferenceVelocity.STRAIGHT_THROUGH:
        not_applicable = True
        reasons.append("Main-path tee coefficient requires the straight-through reference velocity.")
    if fitting_type is FittingType.TEE_BRANCH and reference is not ReferenceVelocity.BRANCH:
        not_applicable = True
        reasons.append("Branch tee coefficient requires the branch reference velocity.")
    if fitting_type in (FittingType.TEE_STRAIGHT_THROUGH, FittingType.TEE_BRANCH) and not fitting.geometry.flow_direction:
        insufficient = True
        reasons.append("Tee applicability requires an explicit converging/diverging flow direction.")
    if coefficient.flow_directions:
        if fitting.geometry.flow_direction is None:
            insufficient = True
            reasons.append("Coefficient flow-direction limits require an explicit flow direction.")
        elif fitting.geometry.flow_direction not in coefficient.flow_directions:
            not_applicable = True
            reasons.append(
                f"Flow direction {fitting.geometry.flow_direction} is outside documented "
                f"coefficient directions {coefficient.flow_directions}."
            )

    if not_applicable:
        status = FittingApplicabilityStatus.NOT_APPLICABLE
    elif insufficient:
        status = FittingApplicabilityStatus.INSUFFICIENT_DATA
        if not reasons:
            reasons.append("Coefficient applicability limits cannot be checked with supplied inputs.")
    elif CoefficientValidity(coefficient.validity) is CoefficientValidity.PROVISIONAL:
        status = FittingApplicabilityStatus.PROVISIONAL
        reasons.append("Coefficient is marked provisional.")
    elif (
        CoefficientSource(coefficient.source)
        not in (CoefficientSource.MANUFACTURER, CoefficientSource.VERIFIED_REFERENCE)
        or not coefficient.source_document
        or not coefficient.source_page
        or coefficient.coefficient_definition != "TOTAL_PRESSURE_LOSS"
    ):
        status = FittingApplicabilityStatus.UNVERIFIED
        reasons.append(
            "Verified applicability requires a traceable source document/page and "
            "a declared total-pressure-loss coefficient definition."
        )
    elif (
        CoefficientSource(coefficient.source) is CoefficientSource.MANUFACTURER
        and not coefficient.test_standard
    ):
        status = FittingApplicabilityStatus.APPLICABLE_WITH_WARNING
        reasons.append(
            "Manufacturer coefficient test-standard provenance is not supplied."
        )
    elif coefficient.restrictions:
        status = FittingApplicabilityStatus.APPLICABLE_WITH_WARNING
        reasons.append(
            "Coefficient restrictions are recorded as text and require engineering review."
        )
    else:
        status = FittingApplicabilityStatus.APPLICABLE

    return FittingApplicabilityResult(
        status=status,
        reasons=tuple(dict.fromkeys(reasons)),
        airflow_cfm=float(fitting.airflow_cfm),
        reference_velocity_fpm=float(velocity) if velocity is not None else None,
        reynolds_number=reynolds,
        aspect_ratio=ratio,
    )


def calculate_fitting_loss(fitting: FittingInput) -> FittingLossResult:
    """Calculate `ΔP = K rho Vref²/2` using an explicit coefficient and Vref."""
    if not isinstance(fitting.fitting_id, str) or not fitting.fitting_id.strip():
        raise FittingCalculationError("Fitting ID must be non-empty.")
    if not isinstance(fitting.segment_id, str) or not fitting.segment_id.strip():
        raise FittingCalculationError("Fitting segment ID must be non-empty.")
    if not _nonnegative(fitting.airflow_cfm):
        raise FittingCalculationError("Fitting airflow must be finite and non-negative.")
    try:
        canonical_density = validate_air_density(fitting.air_density_kg_m3, fitting.air_density_unit)
    except ValueError as exc:
        raise FittingCalculationError(f"Invalid air density: {exc}") from exc
    fitting = replace(fitting, air_density_kg_m3=canonical_density, air_density_unit="kg/m3")
    expected_units = {
        "airflow_unit": "CFM",
        "geometry_unit": "in",
        "reference_velocity_unit": "FPM",
        "air_dynamic_viscosity_unit": "Pa.s",
    }
    for field_name, expected in expected_units.items():
        if getattr(fitting, field_name) != expected:
            raise FittingCalculationError(
                f"Invalid {field_name}: expected {expected}, got {getattr(fitting, field_name)!r}."
            )
    try:
        fitting_type = FittingType(fitting.fitting_type)
    except (TypeError, ValueError) as exc:
        raise FittingCalculationError("Fitting type is invalid.") from exc
    validate_coefficient(fitting.coefficient)
    if FittingType(fitting.coefficient.fitting_type) is not fitting_type:
        raise FittingCalculationError("Coefficient fitting type does not match fitting input type.")
    _validate_geometry(fitting.geometry)
    reference = ReferenceVelocity(fitting.coefficient.reference_velocity)
    velocity_fpm = _reference_velocity_fpm(fitting)
    applicability = evaluate_fitting_applicability(
        fitting, reference_velocity_fpm=velocity_fpm
    )
    if applicability.status is FittingApplicabilityStatus.NOT_APPLICABLE:
        raise FittingCalculationError("; ".join(applicability.reasons))
    if applicability.status is FittingApplicabilityStatus.INSUFFICIENT_DATA:
        raise FittingCalculationError(
            "Fitting coefficient applicability cannot be established with the supplied "
            "engineering inputs: " + "; ".join(applicability.reasons)
        )
    velocity_m_s = velocity_fpm * FPM_TO_M_S
    dynamic_pa = 0.5 * fitting.air_density_kg_m3 * velocity_m_s**2
    pressure_pa = fitting.coefficient.k * dynamic_pa
    for value, label in ((velocity_fpm, "reference velocity"), (dynamic_pa, "dynamic pressure"), (pressure_pa, "pressure loss")):
        if not _number(value):
            raise FittingCalculationError(f"Calculated {label} is not finite.")
    status = FittingCalculationStatus.ZERO_FLOW if fitting.airflow_cfm == 0 else FittingCalculationStatus.COMPLETE
    pressure_uncertainty, uncertainty_status, uncertainty_reasons = (
        _pressure_loss_uncertainty(fitting, velocity_fpm)
    )
    return FittingLossResult(
        fitting_id=fitting.fitting_id,
        segment_id=fitting.segment_id,
        fitting_type=fitting_type,
        coefficient_id=fitting.coefficient.coefficient_id,
        k=float(fitting.coefficient.k),
        reference_velocity=reference,
        reference_velocity_fpm=velocity_fpm,
        dynamic_pressure_pa=dynamic_pa,
        dynamic_pressure_inwg=dynamic_pa / PA_PER_IN_WG,
        pressure_loss_pa=pressure_pa,
        pressure_loss_inwg=pressure_pa / PA_PER_IN_WG,
        coefficient_source=fitting.coefficient.source,
        source_reference=fitting.coefficient.source_reference,
        status=status,
        applicability_status=applicability.status,
        applicability_reasons=applicability.reasons,
        source_document=fitting.coefficient.source_document,
        source_page=fitting.coefficient.source_page,
        pressure_loss_standard_uncertainty_inwg=pressure_uncertainty,
        uncertainty_status=uncertainty_status,
        uncertainty_reasons=uncertainty_reasons,
    )


def calculate_fitting_losses(fittings: Iterable[FittingInput]) -> tuple[FittingLossResult, ...]:
    """Calculate a deterministic collection and reject duplicate fitting IDs."""
    rows = tuple(fittings)
    seen: set[str] = set()
    results: list[FittingLossResult] = []
    for fitting in rows:
        if fitting.fitting_id in seen:
            raise FittingCalculationError(f"Duplicate fitting ID {fitting.fitting_id}.")
        seen.add(fitting.fitting_id)
        results.append(calculate_fitting_loss(fitting))
    result_by_id = {result.fitting_id: result for result in results}
    input_by_segment: dict[str, list[FittingInput]] = {}
    for fitting in rows:
        input_by_segment.setdefault(fitting.segment_id, []).append(fitting)

    for segment_id, segment_fittings in input_by_segment.items():
        if len(segment_fittings) == 1:
            fitting = segment_fittings[0]
            result_by_id[fitting.fitting_id] = replace(
                result_by_id[fitting.fitting_id],
                close_coupling_status=FittingInteractionStatus.INSUFFICIENT_DATA,
                close_coupling_reasons=(
                    "No route-level adjacent-fitting inventory is available; "
                    "cross-segment interaction is not assessed.",
                ),
            )
            continue
        geometry = {
            fitting.fitting_id: _hydraulic_diameter_in(fitting)
            for fitting in segment_fittings
        }
        if any(fitting.distance_along_segment_in is None for fitting in segment_fittings) or any(
            value is None for value in geometry.values()
        ):
            for fitting in segment_fittings:
                result_by_id[fitting.fitting_id] = replace(
                    result_by_id[fitting.fitting_id],
                    close_coupling_status=FittingInteractionStatus.INSUFFICIENT_DATA,
                    close_coupling_reasons=(
                        "Same-segment interaction requires each fitting position and "
                        "reference-section hydraulic diameter; cross-segment interaction "
                        "is not assessed.",
                    ),
                )
            continue
        ordered = sorted(
            segment_fittings,
            key=lambda item: float(item.distance_along_segment_in),
        )
        if any(
            left.distance_along_segment_in == right.distance_along_segment_in
            for left, right in zip(ordered, ordered[1:])
        ):
            for fitting in segment_fittings:
                result_by_id[fitting.fitting_id] = replace(
                    result_by_id[fitting.fitting_id],
                    close_coupling_status=FittingInteractionStatus.INSUFFICIENT_DATA,
                    close_coupling_reasons=(
                        "Fitting positions are not unique; close-coupling order cannot be determined.",
                    ),
                )
            continue
        warnings: dict[str, list[str]] = {item.fitting_id: [] for item in ordered}
        for left, right in zip(ordered, ordered[1:]):
            spacing = float(right.distance_along_segment_in) - float(
                left.distance_along_segment_in
            )
            reference_diameter = max(
                float(geometry[left.fitting_id]),
                float(geometry[right.fitting_id]),
            )
            hydraulic_diameter_spacing = spacing / reference_diameter
            if hydraulic_diameter_spacing < 6.0:
                message = (
                    f"Fittings {left.fitting_id} and {right.fitting_id} are "
                    f"{hydraulic_diameter_spacing:g} hydraulic diameters apart "
                    "(below the 6-D source threshold); interaction correction is unresolved."
                )
                warnings[left.fitting_id].append(message)
                warnings[right.fitting_id].append(message)
        for fitting in ordered:
            fitting_warnings = tuple(warnings[fitting.fitting_id])
            result_by_id[fitting.fitting_id] = replace(
                result_by_id[fitting.fitting_id],
                close_coupling_status=(
                    FittingInteractionStatus.WARNING
                    if fitting_warnings
                    else FittingInteractionStatus.INSUFFICIENT_DATA
                ),
                close_coupling_reasons=(
                    fitting_warnings
                    if fitting_warnings
                    else (
                        "Same-segment spacing is at least 6 hydraulic diameters, but "
                        "cross-segment fitting interaction is not assessed.",
                    )
                ),
            )
    return tuple(sorted(result_by_id.values(), key=lambda item: item.fitting_id))


def integrate_fitting_losses(
    fittings: Iterable[FittingInput],
    *,
    segment_id: str,
    existing_segment_fitting_loss_inwg: float | None = None,
    tolerance: float = 1e-9,
) -> FittingIntegrationResult:
    """Aggregate fitting losses and explicitly prevent segment double counting."""
    if not isinstance(segment_id, str) or not segment_id.strip():
        raise FittingCalculationError("Integration segment ID must be non-empty.")
    if not _nonnegative(tolerance):
        raise FittingCalculationError("Integration tolerance must be finite and non-negative.")
    results = calculate_fitting_losses(fittings)
    if any(result.segment_id != segment_id for result in results):
        raise FittingCalculationError("Every fitting must reference the integration segment.")
    aggregate = math.fsum(result.pressure_loss_inwg for result in results)
    if not _number(aggregate):
        raise FittingCalculationError("Aggregate fitting pressure loss is not finite.")
    already_included = existing_segment_fitting_loss_inwg is not None
    if already_included:
        if not _nonnegative(existing_segment_fitting_loss_inwg):
            raise FittingCalculationError("Existing segment fitting loss must be finite and non-negative.")
        if not math.isclose(aggregate, existing_segment_fitting_loss_inwg, rel_tol=tolerance, abs_tol=tolerance):
            raise FittingCalculationError(
                f"Fitting aggregate {aggregate:g} in.w.g. does not match existing segment fitting loss "
                f"{existing_segment_fitting_loss_inwg:g} in.w.g.; refusing double counting."
            )
    return FittingIntegrationResult(
        segment_id=segment_id,
        fitting_results=results,
        aggregate_fitting_loss_inwg=aggregate,
        existing_segment_fitting_loss_inwg=existing_segment_fitting_loss_inwg,
        already_included_in_segment_total=already_included,
        double_counting_prevented=already_included,
    )


__all__ = [
    "FittingCalculationError",
    "calculate_fitting_loss",
    "calculate_fitting_losses",
    "evaluate_fitting_applicability",
    "integrate_fitting_losses",
    "validate_coefficient",
]
