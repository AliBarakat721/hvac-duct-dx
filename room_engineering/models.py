"""Canonical room engineering data models.

All calculated room values use SI units: area m², volume m³, loads W, airflow
m³/s, and temperatures °C. Source values retain their report units and origin.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from copy import deepcopy
from typing import Any


@dataclass(frozen=True)
class EngineeringValue:
    value: float
    unit: str
    source: str  # hap_report, user, calculated
    source_section: str | None = None
    source_line: int | None = None
    source_report: str | None = None
    state: str = "extracted"
    raw_value: Any = None
    raw_unit: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RoomLoads:
    sensible_cooling_w: EngineeringValue | None = None
    latent_cooling_w: EngineeringValue | None = None
    total_cooling_w: EngineeringValue | None = None
    heating_w: EngineeringValue | None = None


@dataclass(frozen=True)
class RoomAirflow:
    supply_m3_s: EngineeringValue | None = None
    outdoor_m3_s: EngineeringValue | None = None


@dataclass(frozen=True)
class DesignConditions:
    outdoor_db_c: EngineeringValue | None = None
    outdoor_wb_c: EngineeringValue | None = None
    indoor_db_c: EngineeringValue | None = None
    indoor_wb_c: EngineeringValue | None = None
    indoor_rh_percent: EngineeringValue | None = None
    heating_outdoor_condition: str | None = None


@dataclass
class RoomEngineering:
    room_id: str
    room_name: str
    system_id: str | None = None
    zone_id: str | None = None
    floor: str | None = None
    area_m2: EngineeringValue | None = None
    volume_m3: EngineeringValue | None = None
    ceiling_height_m: EngineeringValue | None = None
    loads: RoomLoads = field(default_factory=RoomLoads)
    airflow: RoomAirflow = field(default_factory=RoomAirflow)
    occupancy: EngineeringValue | None = None
    lighting_w: EngineeringValue | None = None
    equipment_w: EngineeringValue | None = None
    design_conditions: DesignConditions = field(default_factory=DesignConditions)
    source_report: str | None = None
    source_sections: tuple[str, ...] = ()
    extraction_metadata: dict[str, Any] = field(default_factory=dict)
    validation_status: str = "unvalidated"
    validation_messages: list[str] = field(default_factory=list)

    def renamed(self, english_name: str) -> "RoomEngineering":
        """Apply an explicit replacement while retaining the original source name."""
        from .matching import is_valid_english_name
        if not is_valid_english_name(english_name):
            raise ValueError("An English room name is required.")
        metadata = deepcopy(self.extraction_metadata)
        name_provenance = dict(metadata.get("name_provenance", {}))
        name_provenance.setdefault(
            "original_imported_name",
            metadata.get("original_room_name", self.room_name))
        metadata["name_provenance"] = name_provenance
        updated = deepcopy(self)
        updated.room_name = str(english_name)
        updated.extraction_metadata = metadata
        updated.validation_status = "unvalidated"
        updated.validation_messages = []
        return updated

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RoomEngineering":
        def value(raw):
            return EngineeringValue(**raw) if raw is not None else None
        loads = data.get("loads", {})
        airflow = data.get("airflow", {})
        conditions = data.get("design_conditions", {})
        return cls(
            room_id=str(data["room_id"]), room_name=str(data["room_name"]),
            system_id=data.get("system_id"), zone_id=data.get("zone_id"), floor=data.get("floor"),
            area_m2=value(data.get("area_m2")), volume_m3=value(data.get("volume_m3")),
            ceiling_height_m=value(data.get("ceiling_height_m")),
            loads=RoomLoads(**{k: value(loads.get(k)) for k in (
                "sensible_cooling_w", "latent_cooling_w", "total_cooling_w", "heating_w")}),
            airflow=RoomAirflow(**{k: value(airflow.get(k)) for k in ("supply_m3_s", "outdoor_m3_s")}),
            occupancy=value(data.get("occupancy")), lighting_w=value(data.get("lighting_w")),
            equipment_w=value(data.get("equipment_w")),
            design_conditions=DesignConditions(
                **{k: value(conditions.get(k)) for k in (
                    "outdoor_db_c", "outdoor_wb_c", "indoor_db_c",
                    "indoor_wb_c", "indoor_rh_percent")},
                heating_outdoor_condition=(
                    str(conditions.get("heating_outdoor_condition") or "").strip() or None
                ),
            ),
            source_report=data.get("source_report"),
            source_sections=tuple(data.get("source_sections", ())),
            extraction_metadata=dict(data.get("extraction_metadata", {})),
            validation_status=str(data.get("validation_status", "unvalidated")),
            validation_messages=list(data.get("validation_messages", [])),
        )


@dataclass(frozen=True)
class RoomEngineeringResult:
    rooms: tuple[RoomEngineering, ...]
    source_report: str | None
    validation_status: str
    validation_messages: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract": "room-engineering/v1",
            "units": {"area": "m²", "volume": "m³", "load": "W", "airflow": "m³/s", "temperature": "°C"},
            "source_report": self.source_report,
            "validation_status": self.validation_status,
            "validation_messages": list(self.validation_messages),
            "rooms": [room.to_dict() for room in self.rooms],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RoomEngineeringResult":
        return cls(tuple(RoomEngineering.from_dict(item) for item in data.get("rooms", [])),
                   data.get("source_report"), str(data.get("validation_status", "unvalidated")),
                   tuple(data.get("validation_messages", [])))
