"""Project room registry and CADViewer integration for the HVAC application."""

from .project_room_service import (
    AcceptanceError,
    AcceptanceResult,
    ProjectRoom,
    ProjectRoomService,
    RoomCandidate,
)

__all__ = [
    "AcceptanceError",
    "AcceptanceResult",
    "ProjectRoom",
    "ProjectRoomService",
    "RoomCandidate",
]
