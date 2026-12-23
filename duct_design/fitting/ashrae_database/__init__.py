"""ASHRAE Duct Fitting Database integration."""
from .models import (
    AshraeDatabaseError, AshraeEvaluationError, AshraeInput, AshraeOutput,
    AshraeFitting, AshraeEvaluation,
)
from .repository import AshraeFittingDatabase
from .bridge import coefficient_from_evaluation, fitting_input_from_evaluation
from .auto_resolver import (
    AutomaticFittingResolutionError, FittingResolutionRule,
    AutomaticFittingResolution, resolve_fitting_schedule,
    reviewed_rectangular_90_elbow_rule, reviewed_rectangular_90_mitered_elbow_rule,
)

__all__ = [
    "AshraeDatabaseError", "AshraeEvaluationError", "AshraeInput", "AshraeOutput",
    "AshraeFitting", "AshraeEvaluation", "AshraeFittingDatabase",
    "coefficient_from_evaluation", "fitting_input_from_evaluation",
    "AutomaticFittingResolutionError", "FittingResolutionRule",
    "AutomaticFittingResolution", "resolve_fitting_schedule",
    "reviewed_rectangular_90_elbow_rule", "reviewed_rectangular_90_mitered_elbow_rule",
]
