"""Coefficient-driven HVAC fitting and dynamic pressure-loss API."""

from .database import (
    AshraeDatabaseError,
    AshraeEvaluation,
    AshraeEvaluationError,
    AshraeFitting,
    AshraeFittingDatabase,
    AshraeInput,
    AshraeOutput,
    coefficient_from_evaluation,
    fitting_input_from_evaluation,
)
from .engine import (
    FittingCalculationError,
    calculate_fitting_loss,
    calculate_fitting_losses,
    evaluate_fitting_applicability,
    integrate_fitting_losses,
    validate_coefficient,
)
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

__all__ = [
    "AshraeDatabaseError", "AshraeEvaluation", "AshraeEvaluationError",
    "AshraeFitting", "AshraeFittingDatabase", "AshraeInput", "AshraeOutput",
    "CoefficientSource", "CoefficientValidity", "FittingApplicabilityResult",
    "FittingApplicabilityStatus", "FittingCalculationError",
    "FittingCalculationStatus", "FittingCoefficient", "FittingGeometry",
    "FittingInput", "FittingInteractionStatus", "FittingIntegrationResult",
    "FittingLossResult", "FittingType", "ReferenceVelocity", "UncertaintyStatus",
    "calculate_fitting_loss", "calculate_fitting_losses",
    "coefficient_from_evaluation", "evaluate_fitting_applicability",
    "fitting_input_from_evaluation", "integrate_fitting_losses", "validate_coefficient",
]
