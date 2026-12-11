"""Catalog-driven diffuser selection independent of Qt and legacy UI code."""

from .models import (
    DiffuserSelectionRequest,
    DiffuserSelectionResult,
    DiffuserSelectionStatus,
)
from .pressure_policy import (
    PressureAssessment,
    PressureBasis,
    PressureLimitMode,
    assess_pressure,
    resolve_pressure_limit_mode,
)
from .service import (
    DiffuserCatalogRegistry,
    DiffuserSelectionService,
    default_diffuser_registry,
    request_from_equipment,
)

__all__ = [
    "PressureAssessment",
    "PressureBasis",
    "PressureLimitMode",
    "assess_pressure",
    "resolve_pressure_limit_mode",
    "DiffuserCatalogRegistry",
    "DiffuserSelectionRequest",
    "DiffuserSelectionResult",
    "DiffuserSelectionService",
    "DiffuserSelectionStatus",
    "default_diffuser_registry",
    "request_from_equipment",
]
