"""Project room registry and CADViewer integration for the HVAC application."""

from .project_room_service import (
    AcceptanceError,
    AcceptanceResult,
    ProjectRoom,
    ProjectRoomService,
    RoomCandidate,
)
from .dependency_invalidation import DependencyStatus, dependency_record, fingerprint

__all__ = [
    "AcceptanceError",
    "AcceptanceResult",
    "ProjectRoom",
    "ProjectRoomService",
    "RoomCandidate",
    "DependencyStatus",
    "dependency_record",
    "fingerprint",
]
