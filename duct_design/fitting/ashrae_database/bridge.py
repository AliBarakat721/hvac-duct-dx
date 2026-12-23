"""Adapters from evaluated ASHRAE coefficients to the existing typed engine."""
from __future__ import annotations
from typing import Any
from .models import AshraeEvaluation, AshraeEvaluationError

def is_dimensionless_coefficient_output(variable: str, unit: str | None) -> bool:
    """Return whether an ASHRAE output is safely interpretable as a loss coefficient.

    Known coefficient symbols are accepted only when the source does not attach
    a contradictory dimensional unit. Other symbols require an explicit,
    recognizable dimensionless unit; numeric values alone are never sufficient.
    """
    symbol = str(variable or "").strip().upper()
    normalized_unit = str(unit or "").strip().lower().replace(" ", "")
    dimensionless_units = {
        "1", "(1)", "-", "dimensionless", "(dimensionless)",
        "unitless", "(unitless)", "(co)", "(k)", "(cb)", "(cs)",
    }
    known_symbols = {"CO", "K", "CB", "CS"}
    if normalized_unit:
        return normalized_unit in dimensionless_units
    return symbol in known_symbols


def coefficient_from_evaluation(
    evaluation: AshraeEvaluation, *, fitting_type: Any, reference_velocity: Any,
    coefficient_variable: str | None = None,
    geometry_bindings=(),
):
    """Create the existing typed-engine coefficient without overstating provenance.

    The caller must explicitly choose the fitting category and reference-velocity
    convention; the source database's output label alone is not enough to infer it.
    """
    from ..models import CoefficientSource, CoefficientValidity, FittingCoefficient
    variable = coefficient_variable or evaluation.coefficient_variable
    if not variable or variable not in evaluation.outputs:
        raise AshraeEvaluationError(
            f"No coefficient output found for {evaluation.fitting.key}; specify a valid output variable"
        )
    unit = (evaluation.units or {}).get(variable)
    if not is_dimensionless_coefficient_output(variable, unit):
        raise AshraeEvaluationError(
            f"ASHRAE output {variable!r} has unit {unit!r}; it is not verified as dimensionless and cannot be used as K"
        )
    value = evaluation.outputs[variable]
    if value < 0:
        raise AshraeEvaluationError(
            "Negative ASHRAE coefficient is not supported by the current dynamic-loss engine"
        )
    return FittingCoefficient(
        coefficient_id=f"ASHRAE-{evaluation.fitting.key}-{variable}",
        fitting_type=fitting_type, k=value, reference_velocity=reference_velocity,
        source=CoefficientSource.CATALOG_REFERENCE,
        source_reference=f"ASHRAE Duct Fitting Database v{evaluation.source_version}, {evaluation.fitting.key}, output {variable}",
        validity=CoefficientValidity.PROVISIONAL,
        source_document="ASHRAE Duct Fitting Database",
        coefficient_definition=variable,
        source_version=evaluation.source_version,
        source_database_sha256=evaluation.source_sha256,
        evaluation_unit_system=evaluation.unit_system,
        evaluation_inputs=tuple(sorted(
            (str(name), float(value)) for name, value in evaluation.inputs.items()
        )),
        evaluation_input_units=tuple(sorted(
            (str(name), unit) for name, unit in (evaluation.input_units or {}).items()
        )),
        evaluation_outputs=tuple(sorted(
            (str(name), float(value)) for name, value in evaluation.outputs.items()
        )),
        evaluation_output_units=tuple(sorted(
            (str(name), unit) for name, unit in evaluation.units.items()
        )),
        geometry_bindings=tuple(sorted(
            (item.variable, item.geometry_field, item.source_unit)
            for item in geometry_bindings
        )),
    )


def fitting_input_from_evaluation(
    evaluation: AshraeEvaluation, *, fitting_id: str, segment_id: str,
    airflow_cfm: float, air_density_kg_m3: float, fitting_type: Any,
    reference_velocity: Any, geometry: Any,
    coefficient_variable: str | None = None,
    geometry_bindings=(),
):
    """Bridge an evaluated ASHRAE result into the existing network/fan engine.

    Category, reference velocity and actual duct geometry are explicit caller
    decisions; the adapter never guesses them from an output label.
    """
    from ..models import FittingInput
    from ..geometry_consistency import GeometryBinding, validate_geometry_consistency
    bindings = tuple(
        item if isinstance(item, GeometryBinding) else GeometryBinding(*item)
        for item in geometry_bindings
    )
    validate_geometry_consistency(
        evaluation.inputs, evaluation.input_units or {}, geometry, bindings
    )
    coefficient = coefficient_from_evaluation(
        evaluation, fitting_type=fitting_type,
        reference_velocity=reference_velocity,
        coefficient_variable=coefficient_variable,
        geometry_bindings=bindings,
    )
    return FittingInput(
        fitting_id=fitting_id, segment_id=segment_id,
        fitting_type=fitting_type, airflow_cfm=airflow_cfm,
        air_density_kg_m3=air_density_kg_m3,
        coefficient=coefficient, geometry=geometry,
    )
