from dataclasses import dataclass, field
from typing import Optional

@dataclass
class Diagnostics:
    total_entities: int = 0
    layers_examined: list = field(default_factory=list)
    layers_excluded: list = field(default_factory=list)
    units_detected: float = 1.0
    explicit_boundaries_found: int = 0
    wall_candidates_found: int = 0
    text_labels_found: int = 0
    rooms_accepted: int = 0
    rejections: dict = field(default_factory=dict)

@dataclass
class RoomResult:
    polygon: list             # Outer coordinates in meters
    holes: list = field(default_factory=list)
    area_m2: float = 0.0
    perimeter_m: float = 0.0
    name: str = ""
    detection_method: str = "unknown"
    # None means "the detector could not justify a score"; never default to 1.0.
    confidence: Optional[float] = None
    status: str = "accepted"

@dataclass
class EngineResult:
    rooms: list = field(default_factory=list)  # List[RoomResult]
    diagnostics: Diagnostics = field(default_factory=Diagnostics)