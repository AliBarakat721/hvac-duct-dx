"""Explicit adapter from the official Phase 2 room contract to Phase 3 requirements.

Phase 2 publishes ``room_engineering.RoomEngineeringResult`` / ``RoomEngineering``
in canonical SI units (m², m³, W, m³/s, °C) with per-value provenance. Phase 3
sizes equipment in catalog units (Btu/h, CFM, in.wg). This module is the single,
documented place where that translation happens.

Design rules enforced here:

* The official Phase 2 model is the source of truth. No second canonical room
  model is introduced; this module only reads ``RoomEngineering`` and produces
  an :class:`~equipment_selection.requirements.EquipmentRequirement`.
* Every conversion is explicit and testable. The factors are named constants and
  the factor applied to each value is recorded in the requirement provenance.
* Missing values stay missing. A ``None`` engineering value never becomes a zero
  requirement: the resulting requirement is reported ``INCOMPLETE`` so the
  selection engine refuses to size equipment from absent data.
* Raw source values and units are preserved in provenance alongside the
  normalized SI value and the converted catalog value.
* ``EquipmentRequirement`` remains equipment-specific (application, capacity,
  airflow, ESP, acoustic and electrical constraints). It does not re-model room
  geometry, loads provenance, or HAP parsing.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from calculation_context import CalculationContext

from room_engineering import RoomEngineering, RoomEngineeringResult
from room_engineering.matching import is_valid_english_name

from .requirements import (
    APPLICATION_DUCT_SPLIT,
    APPLICATION_UNKNOWN,
    EquipmentRequirement,
    RoomEngineeringInput,
    SelectionPolicy,
    requirement_from_room,
)

#: The Phase 2 contract identifier this adapter consumes.
PHASE2_CONTRACT = "room-engineering/v1"

#: 1 W = 3.412141633 Btu/h (1 Btu/h = 0.29307107 W).
BTUH_PER_W = 3.412141633

#: 1 m³/s = 2118.8800032893 CFM (1 CFM = 0.00047194745 m³/s).
CFM_PER_M3_S = 1.0 / 0.00047194745

#: Catalog unit labels used by the requirement.
THERMAL_UNIT = "Btu/hr"
AIRFLOW_UNIT = "CFM"

#: Phase 2 application hint. Phase 2 does not classify equipment application;
#: the caller states it. This is never inferred from a model or room name.
DEFAULT_APPLICATION = APPLICATION_DUCT_SPLIT


def _engineering_value(room: RoomEngineering, attribute: str) -> Any:
    """Return an ``EngineeringValue`` from a room or ``None`` if absent."""
    return getattr(room, attribute, None)


def _load_value(room: RoomEngineering, name: str) -> Any:
    return getattr(room.loads, name, None)


def _airflow_value(room: RoomEngineering, name: str) -> Any:
    return getattr(room.airflow, name, None)


def _convert(value: Any, factor: float) -> float | None:
    """Convert a present engineering value; ``None`` in, ``None`` out."""
    if (
        value is None
        or getattr(value, "value", None) is None
        or getattr(value, "state", "extracted") != "extracted"
    ):
        return None
    return float(value.value) * factor


def _value_provenance(value: Any, factor: float, target_unit: str) -> dict[str, Any]:
    """Describe one converted value, preserving raw and normalized units."""
    if value is None:
        return {"present": False}
    if getattr(value, "value", None) is None or getattr(value, "state", "extracted") != "extracted":
        return {
            "present": False,
            "state": getattr(value, "state", "invalid"),
            "raw_value": getattr(value, "raw_value", None),
            "raw_unit": getattr(value, "raw_unit", None),
            "source_section": getattr(value, "source_section", None),
            "source_line": getattr(value, "source_line", None),
            "source_report": getattr(value, "source_report", None),
        }
    return {
        "present": True,
        "si_value": float(value.value),
        "si_unit": value.unit,
        "raw_value": value.raw_value,
        "raw_unit": value.raw_unit,
        "source": value.source,
        "source_section": value.source_section,
        "source_line": value.source_line,
        "source_report": value.source_report,
        "state": value.state,
        "conversion_factor": factor,
        "catalog_value": float(value.value) * factor,
        "catalog_unit": target_unit,
    }


def room_engineering_to_input(
    room: RoomEngineering,
    *,
    application: str = DEFAULT_APPLICATION,
    source: str = "phase2_room_engineering",
) -> RoomEngineeringInput:
    """Translate one Phase 2 room into the unit-stated Phase 3 input.

    Missing loads/airflow are passed through as ``0.0`` so the requirement
    validator reports ``INCOMPLETE``; the absence is recorded explicitly in
    provenance by :func:`requirement_from_room_engineering`.
    """
    if not isinstance(room, RoomEngineering):
        raise TypeError(
            "room_engineering_to_input expects a Phase 2 RoomEngineering instance, "
            f"got {type(room).__name__}"
        )
    if not is_valid_english_name(room.room_name):
        raise ValueError(
            "INVALID_NAME: provide an English room name before equipment calculations."
        )
    if room.validation_status == "error":
        details = "; ".join(room.validation_messages) or "Room source validation failed."
        raise ValueError(f"INVALID_ROOM_ENGINEERING: {details}")
    total = _convert(_load_value(room, "total_cooling_w"), BTUH_PER_W)
    sensible = _convert(_load_value(room, "sensible_cooling_w"), BTUH_PER_W)
    heating = _convert(_load_value(room, "heating_w"), BTUH_PER_W)
    airflow = _convert(_airflow_value(room, "supply_m3_s"), CFM_PER_M3_S)

    conditions = _engineering_value(room, "design_conditions")
    indoor_db_c = None
    outdoor_db_c = None
    if conditions is not None:
        if getattr(conditions, "indoor_db_c", None) is not None:
            indoor_db_c = float(conditions.indoor_db_c.value)
        if getattr(conditions, "outdoor_db_c", None) is not None:
            outdoor_db_c = float(conditions.outdoor_db_c.value)

    return RoomEngineeringInput(
        room_id=str(room.room_id or "").strip(),
        room_name=str(room.room_name or "").strip(),
        system_id=str(room.system_id or "").strip(),
        total_btuh=total or 0.0,
        sensible_btuh=sensible or 0.0,
        heating_btuh=heating or 0.0,
        airflow_cfm=airflow or 0.0,
        design_indoor_db_c=indoor_db_c,
        design_outdoor_db_c=outdoor_db_c,
        application=application,
        source=source,
        value_states={
            "total": "extracted" if total is not None else "missing",
            "sensible": "extracted" if sensible is not None else "missing",
            "heating": "extracted" if heating is not None else "missing",
            "airflow": "extracted" if airflow is not None else "missing",
        },
        value_raw={
            "total": getattr(_load_value(room, "total_cooling_w"), "raw_value", None),
            "sensible": getattr(_load_value(room, "sensible_cooling_w"), "raw_value", None),
            "heating": getattr(_load_value(room, "heating_w"), "raw_value", None),
            "airflow": getattr(_airflow_value(room, "supply_m3_s"), "raw_value", None),
        },
        value_units={
            "total": "W", "sensible": "W", "heating": "W", "airflow": "m³/s",
        },
    )


def provenance_for_room(room: RoomEngineering) -> dict[str, Any]:
    """Full traceability record for one room, independent of conversion."""
    return {
        "contract": PHASE2_CONTRACT,
        "room_id": room.room_id,
        "room_name": room.room_name,
        "system_id": room.system_id,
        "zone_id": room.zone_id,
        "floor": room.floor,
        "source_report": room.source_report,
        "source_sections": list(room.source_sections),
        "extraction_metadata": dict(room.extraction_metadata),
        "validation_status": room.validation_status,
        "validation_messages": list(room.validation_messages),
        "values": {
            "total_cooling": _value_provenance(
                _load_value(room, "total_cooling_w"), BTUH_PER_W, THERMAL_UNIT
            ),
            "sensible_cooling": _value_provenance(
                _load_value(room, "sensible_cooling_w"), BTUH_PER_W, THERMAL_UNIT
            ),
            "heating": _value_provenance(
                _load_value(room, "heating_w"), BTUH_PER_W, THERMAL_UNIT
            ),
            "supply_airflow": _value_provenance(
                _airflow_value(room, "supply_m3_s"), CFM_PER_M3_S, AIRFLOW_UNIT
            ),
            "outdoor_airflow": _value_provenance(
                _airflow_value(room, "outdoor_m3_s"), CFM_PER_M3_S, AIRFLOW_UNIT
            ),
            "area": _value_provenance(_engineering_value(room, "area_m2"), 1.0, "m²"),
            "volume": _value_provenance(
                _engineering_value(room, "volume_m3"), 1.0, "m³"
            ),
        },
    }


def requirement_from_room_engineering(
    room: RoomEngineering,
    *,
    system_id: str | None = None,
    application: str = DEFAULT_APPLICATION,
    equipment_type: str | None = None,
    required_esp_inwg: float | None = None,
    required_esp_source_reference: str | None = None,
    required_esp_source_kind: str | None = None,
    max_sound_dba: float | None = None,
    phase: str = "Any",
    voltage_v: float | None = None,
    quantity: int = 1,
    policy: SelectionPolicy | None = None,
    room_registry: Any | None = None,
    project_key: str | None = None,
    calculation_context: CalculationContext | None = None,
) -> EquipmentRequirement:
    """Build a Phase 3 requirement from one official Phase 2 room."""
    source = room_engineering_to_input(room, application=application)
    return requirement_from_room(
        source,
        system_id=system_id,
        application=application,
        equipment_type=equipment_type,
        required_esp_inwg=required_esp_inwg,
        required_esp_source_reference=required_esp_source_reference,
        required_esp_source_kind=required_esp_source_kind,
        max_sound_dba=max_sound_dba,
        phase=phase,
        voltage_v=voltage_v,
        quantity=quantity,
        policy=policy,
        provenance=provenance_for_room(room),
        room_registry=room_registry,
        project_key=project_key,
        calculation_context=calculation_context,
    )


def load_room_engineering_result(payload: Mapping[str, Any]) -> RoomEngineeringResult:
    """Rebuild the official Phase 2 result from a persisted project payload."""
    if not isinstance(payload, Mapping):
        raise TypeError("room engineering payload must be a mapping")
    contract = payload.get("contract")
    if contract not in (None, PHASE2_CONTRACT):
        raise ValueError(f"unsupported room engineering contract {contract!r}")
    return RoomEngineeringResult.from_dict(dict(payload))


def rooms_from_result(
    result: RoomEngineeringResult,
) -> tuple[RoomEngineering, ...]:
    if not isinstance(result, RoomEngineeringResult):
        raise TypeError(
            "expected a Phase 2 RoomEngineeringResult, got "
            f"{type(result).__name__}"
        )
    return tuple(result.rooms)


def requirements_from_room_engineering_result(
    result: RoomEngineeringResult,
    *,
    application: str = DEFAULT_APPLICATION,
    application_by_system: Mapping[str, str] | None = None,
    equipment_type: str | None = None,
    required_esp_inwg: float | None = None,
    max_sound_dba: float | None = None,
    phase: str = "Any",
    voltage_v: float | None = None,
    policy: SelectionPolicy | None = None,
    room_registry: Any | None = None,
    project_key: str | None = None,
    calculation_context: CalculationContext | None = None,
) -> tuple[EquipmentRequirement, ...]:
    """Build one requirement per room, keeping each room's own identity.

    Rooms are never merged here. Aggregating rooms that share a system is a
    separate, explicit decision made with
    :func:`~equipment_selection.requirements.aggregate_system_requirement`.
    """
    by_system = dict(application_by_system or {})
    requirements: list[EquipmentRequirement] = []
    for room in rooms_from_result(result):
        resolved_application = by_system.get(
            str(room.system_id or ""), application or DEFAULT_APPLICATION
        )
        requirements.append(
            requirement_from_room_engineering(
                room,
                application=resolved_application,
                equipment_type=equipment_type,
                required_esp_inwg=required_esp_inwg,
                max_sound_dba=max_sound_dba,
                phase=phase,
                voltage_v=voltage_v,
                policy=policy,
                room_registry=room_registry,
                project_key=project_key,
                calculation_context=calculation_context,
            )
        )
    return tuple(requirements)


def rooms_grouped_by_system(
    result: RoomEngineeringResult,
) -> dict[str, tuple[RoomEngineering, ...]]:
    """Group rooms by their explicit Phase 2 ``system_id``.

    Rooms without a system id are grouped under the empty string so the caller
    can decide what to do; no positional or name-based grouping is performed.
    """
    grouped: dict[str, list[RoomEngineering]] = {}
    for room in rooms_from_result(result):
        grouped.setdefault(str(room.system_id or ""), []).append(room)
    return {key: tuple(value) for key, value in grouped.items()}


def application_for_room(room: RoomEngineering) -> str:
    """Phase 2 does not classify application; unknown stays explicitly unknown."""
    return APPLICATION_UNKNOWN


def iter_rooms(result: RoomEngineeringResult) -> Iterable[RoomEngineering]:
    return iter(rooms_from_result(result))


__all__ = [
    "AIRFLOW_UNIT",
    "BTUH_PER_W",
    "CFM_PER_M3_S",
    "DEFAULT_APPLICATION",
    "PHASE2_CONTRACT",
    "THERMAL_UNIT",
    "application_for_room",
    "iter_rooms",
    "load_room_engineering_result",
    "provenance_for_room",
    "requirement_from_room_engineering",
    "requirements_from_room_engineering_result",
    "room_engineering_to_input",
    "rooms_from_result",
    "rooms_grouped_by_system",
]
