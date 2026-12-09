"""Project room registry and CADViewer integration for the HVAC application."""

from .project_room_service import (
    AcceptanceError,
    AcceptanceResult,
    ProjectRoom,
    ProjectRoomRollbackError,
    ProjectRoomService,
    ProjectRoomServiceSnapshot,
    ProjectRoomSnapshotError,
    RoomCandidate,
)
from .dependency_invalidation import DependencyStatus, dependency_record, fingerprint
from .cad_room_synchronization import (
    CadRoomMapping,
    CadRoomSynchronization,
    CadRoomSynchronizationError,
    CadRoomSynchronizationResult,
    synchronize_cad_rooms,
)
from .hap_room_synchronization import (
    HapRoomMapping,
    HapRoomSynchronizationError,
    HapRoomSynchronizationRequest,
    HapRoomSynchronizationResult,
    synchronize_hap_rooms,
)

__all__ = [
    "AcceptanceError",
    "AcceptanceResult",
    "ProjectRoom",
    "ProjectRoomRollbackError",
    "ProjectRoomService",
    "ProjectRoomServiceSnapshot",
    "ProjectRoomSnapshotError",
    "RoomCandidate",
    "DependencyStatus",
    "dependency_record",
    "fingerprint",
    "CadRoomMapping",
    "CadRoomSynchronization",
    "CadRoomSynchronizationError",
    "CadRoomSynchronizationResult",
    "synchronize_cad_rooms",
    "HapRoomMapping",
    "HapRoomSynchronizationError",
    "HapRoomSynchronizationRequest",
    "HapRoomSynchronizationResult",
    "synchronize_hap_rooms",
]
