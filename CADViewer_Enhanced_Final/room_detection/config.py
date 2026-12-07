from dataclasses import dataclass, field

@dataclass
class DetectionConfig:
    # إعدادات الوحدات (يتم قراءتها من الرسم، وهذا احتياطي فقط)
    default_unit_scale: float = 1.0 
    
    # فلاتر المساحة والشكل
    min_area_m2: float = 1.0
    max_area_m2: float = 5000.0
    min_compactness: float = 0.05  # Polsby-Popper (لرفض الشرائح الضيقة)
    
    # إعدادات إغلاق الأبواب
    wall_gap_tolerance_m: float = 1.2  # 1.2 متر لتغطية أي باب قياسي
    snap_tolerance_m: float = 0.05
    
    # كلمات مفتاحية للبحث عن أسماء الغرف
    room_keywords: list = field(default_factory=lambda: [
        "room", "office", "classroom", "lab", "corridor", "bath", "wc", "kitchen", "hall", "bedroom", "store", "meeting", "lobby", "reception", "غرفة", "مكتب", "قاعة", "دورة"
    ])
    
    # الطبقات التي يجب استبعادها تماماً (لتجنب تقطيع الغرف)
    exclude_layer_keywords: list = field(default_factory=lambda: [
        "dim", "text", "furn", "door", "window", "hvac", "duct", "grid", "hatch_fill", "symbol", "defpoints", "data", "logo"
    ])