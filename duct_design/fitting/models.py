"""Typed models for fitting coefficients and dynamic-loss calculations."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class FittingType(StrEnum):
    ELBOW_90_RECTANGULAR = "ELBOW_90_RECTANGULAR"
    ELBOW_45_RECTANGULAR = "ELBOW_45_RECTANGULAR"
    ELBOW_45_ROUND = "ELBOW_45_ROUND"
    ELBOW_RECTANGULAR_TURNING_VANES = "ELBOW_RECTANGULAR_TURNING_VANES"
    ELBOW_RECTANGULAR_NO_TURNING_VANES = "ELBOW_RECTANGULAR_NO_TURNING_VANES"
    ELBOW_ROUND = "ELBOW_ROUND"
    TEE_STRAIGHT_THROUGH = "TEE_STRAIGHT_THROUGH"
    TEE_BRANCH = "TEE_BRANCH"
    WYE = "WYE"
    LATERAL = "LATERAL"
    TAKEOFF = "TAKEOFF"
    TRANSITION_RECTANGULAR = "TRANSITION_RECTANGULAR"
    TRANSITION_ROUND = "TRANSITION_ROUND"
    TRANSITION_RECTANGULAR_TO_ROUND = "TRANSITION_RECTANGULAR_TO_ROUND"
    TRANSITION_CONVERGING = "TRANSITION_CONVERGING"
    TRANSITION_DIVERGING = "TRANSITION_DIVERGING"
    SUDDEN_EXPANSION = "SUDDEN_EXPANSION"
    SUDDEN_CONTRACTION = "SUDDEN_CONTRACTION"
    ENTRANCE = "ENTRANCE"
    EXIT = "EXIT"
    DAMPER = "DAMPER"
    LOUVER = "LOUVER"
    SCREEN = "SCREEN"
    FLEXIBLE_CONNECTION = "FLEXIBLE_CONNECTION"
    OTHER = "OTHER"


class ReferenceVelocity(StrEnum):
    INLET = "INLET"
    OUTLET = "OUTLET"
    BRANCH = "BRANCH"
    STRAIGHT_THROUGH = "STRAIGHT_THROUGH"
    USER_DEFINED = "USER_DEFINED"


class CoefficientSource(StrEnum):
    USER_SUPPLIED = "USER_SUPPLIED"
    MANUFACTURER = "MANUFACTURER"
    VERIFIED_REFERENCE = "VERIFIED_REFERENCE"
    ESTIMATE = "ESTIMATE"
    CATALOG_REFERENCE = "CATALOG_REFERENCE"


class CoefficientValidity(StrEnum):
    VERIFIED = "VERIFIED"
    PROVISIONAL = "PROVISIONAL"
    UNSUPPORTED = "UNSUPPORTED"


class FittingApplicabilityStatus(StrEnum):
    APPLICABLE = "APPLICABLE"
    APPLICABLE_WITH_WARNING = "APPLICABLE_WITH_WARNING"
    PROVISIONAL = "PROVISIONAL"
    UNVERIFIED = "UNVERIFIED"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


class FittingCalculationStatus(StrEnum):
    COMPLETE = "COMPLETE"
    ZERO_FLOW = "ZERO_FLOW"


class UncertaintyStatus(StrEnum):
    AVAILABLE = "AVAILABLE"
    UNAVAILABLE = "UNAVAILABLE"


class FittingInteractionStatus(StrEnum):
    NOT_EVALUATED = "NOT_EVALUATED"
    CLEAR = "CLEAR"
    WARNING = "WARNING"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


@dataclass(frozen=True)
class FittingGeometry:
    """Optional fitting geometry; all dimensions are inches and angles are degrees."""

    inlet_width_in: float | None = None
    inlet_height_in: float | None = None
    outlet_width_in: float | None = None
    outlet_height_in: float | None = None
    inlet_diameter_in: float | None = None
    outlet_diameter_in: float | None = None
    branch_width_in: float | None = None
    branch_height_in: float | None = None
    branch_diameter_in: float | None = None
    angle_deg: float | None = None
    radius_in: float | None = None
    transition_length_in: float | None = None
    turning_vane_count: int | None = None
    flow_direction: str | None = None


@dataclass(frozen=True)
class FittingCoefficient:
    """A coefficient with provenance, applicability limits, and source evaluation evidence.

    ASHRAE-backed coefficients retain their source version and evaluated inputs/outputs.
    Manual coefficients retain source_unit_system separately from evaluation_unit_system;
    the latter is reserved for actual equation/database evaluations.
    """

    coefficient_id: str
    fitting_type: FittingType
    k: float
    reference_velocity: ReferenceVelocity
    source: CoefficientSource
    source_reference: str
    validity: CoefficientValidity = CoefficientValidity.PROVISIONAL
    reynolds_min: float | None = None
    reynolds_max: float | None = None
    aspect_ratio_min: float | None = None
    aspect_ratio_max: float | None = None
    restrictions: str | None = None
    source_document: str | None = None
    source_page: str | None = None
    test_standard: str | None = None
    coefficient_definition: str | None = None
    airflow_min_cfm: float | None = None
    airflow_max_cfm: float | None = None
    velocity_min_fpm: float | None = None
    velocity_max_fpm: float | None = None
    standard_uncertainty_k: float | None = None
    flow_directions: tuple[str, ...] = ()
    angle_min_deg: float | None = None
    angle_max_deg: float | None = None
    radius_min_in: float | None = None
    radius_max_in: float | None = None
    transition_length_min_in: float | None = None
    transition_length_max_in: float | None = None
    turning_vane_count_min: int | None = None
    turning_vane_count_max: int | None = None
    reference_width_min_in: float | None = None
    reference_width_max_in: float | None = None
    reference_height_min_in: float | None = None
    reference_height_max_in: float | None = None
    reference_diameter_min_in: float | None = None
    reference_diameter_max_in: float | None = None
    source_version: str | None = None
    source_database_sha256: str | None = None
    evaluation_unit_system: str | None = None
    evaluation_inputs: tuple[tuple[str, float], ...] = ()
    evaluation_input_units: tuple[tuple[str, str | None], ...] = ()
    evaluation_outputs: tuple[tuple[str, float], ...] = ()
    evaluation_output_units: tuple[tuple[str, str | None], ...] = ()
    manufacturer: str | None = None
    model_number: str | None = None
    source_unit_system: str | None = None
    # Explicit (equation variable, geometry field, source unit) evidence.
    geometry_bindings: tuple[tuple[str, str, str], ...] = ()


@dataclass(frozen=True)
class FittingInput:
    """One typed fitting assigned to a canonical network segment.

    Airflow is CFM, density is kg/m³, geometry is inches, and reference velocity
    is FPM. The orchestrator replaces the stored airflow with the calculated
    airflow of segment_id on every network calculation.
    """

    fitting_id: str
    segment_id: str
    fitting_type: FittingType
    airflow_cfm: float
    air_density_kg_m3: float
    coefficient: FittingCoefficient
    geometry: FittingGeometry = FittingGeometry()
    reference_velocity_fpm: float | None = None
    airflow_unit: str = "CFM"
    air_density_unit: str = "kg/m3"
    geometry_unit: str = "in"
    reference_velocity_unit: str = "FPM"
    air_dynamic_viscosity_pa_s: float | None = None
    air_dynamic_viscosity_unit: str = "Pa.s"
    air_density_standard_uncertainty_kg_m3: float | None = None
    reference_velocity_standard_uncertainty_fpm: float | None = None
    uncertainties_independent: bool | None = None
    distance_along_segment_in: float | None = None


@dataclass(frozen=True)
class FittingApplicabilityResult:
    """Applicability decision and the evidence available for one fitting."""

    status: FittingApplicabilityStatus
    reasons: tuple[str, ...] = ()
    airflow_cfm: float | None = None
    reference_velocity_fpm: float | None = None
    reynolds_number: float | None = None
    aspect_ratio: float | None = None

    @property
    def is_applicable(self) -> bool:
        return self.status in (
            FittingApplicabilityStatus.APPLICABLE,
            FittingApplicabilityStatus.APPLICABLE_WITH_WARNING,
        )


@dataclass(frozen=True)
class FittingLossResult:
    fitting_id: str
    segment_id: str
    fitting_type: FittingType
    coefficient_id: str
    k: float
    reference_velocity: ReferenceVelocity
    reference_velocity_fpm: float
    dynamic_pressure_pa: float
    dynamic_pressure_inwg: float
    pressure_loss_pa: float
    pressure_loss_inwg: float
    coefficient_source: CoefficientSource
    source_reference: str
    status: FittingCalculationStatus
    applicability_status: FittingApplicabilityStatus = FittingApplicabilityStatus.UNVERIFIED
    applicability_reasons: tuple[str, ...] = ()
    source_document: str | None = None
    source_page: str | None = None
    pressure_loss_standard_uncertainty_inwg: float | None = None
    uncertainty_status: UncertaintyStatus = UncertaintyStatus.UNAVAILABLE
    uncertainty_reasons: tuple[str, ...] = ()
    close_coupling_status: FittingInteractionStatus = FittingInteractionStatus.NOT_EVALUATED
    close_coupling_reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class FittingIntegrationResult:
    segment_id: str
    fitting_results: tuple[FittingLossResult, ...]
    aggregate_fitting_loss_inwg: float
    existing_segment_fitting_loss_inwg: float | None
    already_included_in_segment_total: bool
    double_counting_prevented: bool
