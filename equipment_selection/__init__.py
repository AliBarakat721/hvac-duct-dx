"""Qt-free equipment selection API."""

from .engine import EquipmentSelectionEngine
from .models import (
    CATALOGS,
    CatalogSpec,
    EquipmentSelectionRequest,
    EquipmentSelectionResult,
)
from .registry_repository import (
    ALL_CATALOGS_LABEL,
    RegistryCatalogSource,
    catalog_specs_from_registry,
)
from .repository import EquipmentRepository

__all__ = [
    "ALL_CATALOGS_LABEL",
    "CATALOGS",
    "CatalogSpec",
    "EquipmentSelectionEngine",
    "EquipmentRepository",
    "EquipmentSelectionRequest",
    "EquipmentSelectionResult",
    "RegistryCatalogSource",
    "catalog_specs_from_registry",
]
