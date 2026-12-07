from dataclasses import dataclass, field

@dataclass
class DetectionConfig:
    # Unit settings (read from the drawing; these are fallback values only)
    default_unit_scale: float = 1.0 
    
    # Area and shape filters
    min_area_m2: float = 1.0
    max_area_m2: float = 5000.0
    min_compactness: float = 0.05  # Polsby-Popper (to reject narrow slivers)
    
    # Door-gap closing settings
    wall_gap_tolerance_m: float = 1.2  # 1.2 meters to cover a standard doorway
    snap_tolerance_m: float = 0.05
    
    # Keywords for searching room names
    room_keywords: list = field(default_factory=lambda: [
        "room", "office", "classroom", "lab", "corridor", "bath", "wc", "kitchen", "hall", "bedroom", "store", "meeting", "lobby", "reception", "غرفة", "مكتب", "قاعة", "دورة"
    ])
    
    # Layers to exclude entirely (to avoid splitting rooms)
    exclude_layer_keywords: list = field(default_factory=lambda: [
        "dim", "text", "furn", "door", "window", "hvac", "duct", "grid", "hatch_fill", "symbol", "defpoints", "data", "logo"
    ])