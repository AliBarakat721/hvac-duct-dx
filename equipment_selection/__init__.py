"""Qt-free equipment selection API."""

from .compatibility import (
    ACCEPTABLE_STATUSES,
    CandidateEvaluation,
    CompatibilityStatus,
    evaluate_candidate,
    rank_candidates,
)
from .engine import EquipmentSelectionEngine
from .models import (
    CATALOGS,
    CatalogSpec,
    EquipmentSelectionRequest,
    EquipmentSelectionResult,
)
from .persistence import (
    SELECTION_SCHEMA_VERSION,
    ConfirmedSelection,
    SelectionRevalidation,
    SelectionStaleness,
    selection_from_dict,
    utc_now,
)
from .registry_repository import (
    ALL_CATALOGS_LABEL,
    RegistryCatalogSource,
    catalog_specs_from_registry,
)
from .repository import EquipmentRepository
from .requirements import (
    APPLICATION_DIFFUSER,
    APPLICATION_DUCT_SPLIT,
    APPLICATION_ROOFTOP,
    APPLICATION_UNKNOWN,
    BTUH_PER_KW,
    CFM_PER_M3H,
    DEFAULT_APPLICATION_CATEGORIES,
    REQUIRED_ROOM_FIELDS,
    EquipmentRequirement,
    IssueSeverity,
    RequirementIssue,
    RequirementStatus,
    RoomEngineeringInput,
    RoomEngineeringResult,
    SelectionPolicy,
    aggregate_system_requirement,
    requirement_from_room,
)
from .service import EquipmentSelectionService, SelectionOutcome

__all__ = [
    "ACCEPTABLE_STATUSES",
    "ALL_CATALOGS_LABEL",
    "APPLICATION_DIFFUSER",
    "APPLICATION_DUCT_SPLIT",
    "APPLICATION_ROOFTOP",
    "APPLICATION_UNKNOWN",
    "BTUH_PER_KW",
    "CATALOGS",
    "CFM_PER_M3H",
    "CandidateEvaluation",
    "CatalogSpec",
    "CompatibilityStatus",
    "ConfirmedSelection",
    "DEFAULT_APPLICATION_CATEGORIES",
    "EquipmentRequirement",
    "EquipmentRepository",
    "EquipmentSelectionEngine",
    "EquipmentSelectionRequest",
    "EquipmentSelectionResult",
    "EquipmentSelectionService",
    "IssueSeverity",
    "REQUIRED_ROOM_FIELDS",
    "RegistryCatalogSource",
    "RequirementIssue",
    "RequirementStatus",
    "RoomEngineeringInput",
    "RoomEngineeringResult",
    "SELECTION_SCHEMA_VERSION",
    "SelectionOutcome",
    "SelectionPolicy",
    "SelectionRevalidation",
    "SelectionStaleness",
    "aggregate_system_requirement",
    "catalog_specs_from_registry",
    "evaluate_candidate",
    "rank_candidates",
    "requirement_from_room",
    "selection_from_dict",
    "utc_now",
]
