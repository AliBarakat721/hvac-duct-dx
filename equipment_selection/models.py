"""Public request and result models for equipment selection."""
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CatalogSpec:
    label: str
    prefix: str | None


CATALOGS = (
    CatalogSpec("All Catalogs", None),
    CatalogSpec("QDMT Duct Split (12–60 kBTU)", ""),
    CatalogSpec("Miraco 50UB/38BB/40AB (55–300 MBH)", "miraco_"),
    CatalogSpec("Carrier Rooftops 50TFF/50TJS/50TJ (5–25 Ton)", "rooftop_"),
)


@dataclass(frozen=True)
class EquipmentSelectionRequest:
    """All non-UI inputs required for one catalog-family selection."""

    catalog_label: str
    catalog_prefix: str
    required_capacity: float = 0.0
    required_sensible_capacity: float = 0.0
    required_airflow: float = 0.0
    required_esp: float = 0.0
    required_esp_source_reference: str | None = None
    required_esp_source_kind: str | None = None
    heating_load: float = 0.0
    fan_speed: str = "Any"
    phase_filter: str = "Any"
    indoor_db_c: float | None = None
    indoor_wb_c: float | None = None
    outdoor_db_c: float | None = None
    heating_outdoor_condition: str | None = None
    max_sound_dba: float = 0.0
    capacity_margin_percent: float = 0.0
    ceiling_void_mm: float = 0.0
    ceiling_clearance_mm: float = 0.0
    drain_run_mm: float = 0.0
    enforce_ceiling: bool = False


@dataclass(frozen=True)
class EquipmentSelectionResult:
    """Engineering result plus the legacy row retained for compatibility."""

    suitable: bool
    score: float
    model_id: int | str | None
    manufacturer: str | None
    model_number: str
    capacity: float
    airflow: float
    esp: float
    catalog_id: str
    source: dict[str, Any]
    legacy_row: tuple

    def to_legacy_row(self) -> tuple:
        return self.legacy_row
