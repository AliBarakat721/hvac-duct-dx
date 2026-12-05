"""Canonical room engineering API for downstream HVAC design workflows."""
from .calculations import (
    CalculationError,
    aggregate_loads,
    air_changes_per_hour,
    area_from_dimensions,
    latent_from_total_and_sensible,
    volume_from_area_height,
)
from .integration import import_hap_report, import_hap_text, report_identity, rooms_from_hap_result
from .matching import MatchStatus, RoomMatch, match_rooms, normalize_name
from .models import (
    DesignConditions,
    EngineeringValue,
    RoomAirflow,
    RoomEngineering,
    RoomEngineeringResult,
    RoomLoads,
)
from .validation import RoomValidationIssue, validate_room, validate_rooms

__all__ = [
    "CalculationError", "DesignConditions", "EngineeringValue", "MatchStatus", "RoomAirflow",
    "RoomEngineering", "RoomEngineeringResult", "RoomLoads", "RoomMatch", "RoomValidationIssue",
    "aggregate_loads", "air_changes_per_hour", "area_from_dimensions", "import_hap_report",
    "import_hap_text", "latent_from_total_and_sensible", "match_rooms", "normalize_name",
    "report_identity", "rooms_from_hap_result", "validate_room", "validate_rooms",
    "volume_from_area_height",
]
