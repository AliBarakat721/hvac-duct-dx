"""Phase 2 RoomEngineeringResult to Phase 3.1 contract adapter."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from hap.normalization import UnitNormalizationError, convert

if TYPE_CHECKING:
    from room_engineering.models import EngineeringValue, RoomEngineeringResult

from .models import (
    DuctDesignDiagnostic,
    DuctDesignOptions,
    DuctDesignProject,
    DuctDesignResult,
    DuctDesignRoomInput,
    DuctDesignValue,
    DiagnosticSeverity,
    ValueSource,
)
from .validation import status_for_diagnostics, validate_project

_ALLOWED_OVERRIDE_FIELDS = {
    "supply_airflow_m3_s": "airflow",
    "outdoor_airflow_m3_s": "airflow",
}


def _source_value(value: "EngineeringValue | None", room_id: str) -> DuctDesignValue | None:
    if value is None:
        return None
    source = ValueSource.HAP_IMPORT if value.source == "hap_report" else (
        ValueSource.CALCULATED if value.source == "calculated" else ValueSource.USER_INPUT)
    return DuctDesignValue(
        value=value.value, unit=value.unit, source=source, raw_value=value.raw_value,
        raw_unit=value.raw_unit, source_report=value.source_report,
        source_section=value.source_section, source_line=value.source_line, room_id=room_id,
    )


def _override_value(raw: Mapping[str, Any], room_id: str, field: str) -> DuctDesignValue:
    if field not in _ALLOWED_OVERRIDE_FIELDS:
        raise ValueError(f"Unsupported override field {field!r}.")
    try:
        numeric = float(raw["value"])
        unit = str(raw["unit"])
        canonical = convert(numeric, unit, _ALLOWED_OVERRIDE_FIELDS[field])
    except (KeyError, TypeError, ValueError, UnitNormalizationError) as exc:
        raise ValueError(f"Invalid override for {room_id}.{field}: {exc}") from exc
    if canonical < 0:
        raise ValueError(f"Override for {room_id}.{field} cannot be negative.")
    return DuctDesignValue(
        value=canonical, unit="m³/s", source=ValueSource.USER_OVERRIDE,
        raw_value=numeric, raw_unit=unit, room_id=room_id,
        override_reason=raw.get("reason"), revision_id=raw.get("revision_id"),
    )


def _room_input(room, overrides: Mapping[str, Mapping[str, Any]]) -> DuctDesignRoomInput:
    imported_supply = _source_value(room.airflow.supply_m3_s, room.room_id)
    imported_outdoor = _source_value(room.airflow.outdoor_m3_s, room.room_id)
    supply = imported_supply
    outdoor = imported_outdoor
    room_overrides = overrides.get(room.room_id, {})
    if room_overrides:
        for field, raw in room_overrides.items():
            value = _override_value(raw, room.room_id, field)
            if field == "supply_airflow_m3_s":
                supply = value
            elif field == "outdoor_airflow_m3_s":
                outdoor = value
    values = {
        "area_m2": _source_value(room.area_m2, room.room_id),
        "volume_m3": _source_value(room.volume_m3, room.room_id),
        "sensible_cooling_w": _source_value(room.loads.sensible_cooling_w, room.room_id),
        "latent_cooling_w": _source_value(room.loads.latent_cooling_w, room.room_id),
        "total_cooling_w": _source_value(room.loads.total_cooling_w, room.room_id),
        "heating_w": _source_value(room.loads.heating_w, room.room_id),
        "supply_airflow_m3_s": supply,
        "outdoor_airflow_m3_s": outdoor,
        "imported_supply_airflow_m3_s": imported_supply,
        "imported_outdoor_airflow_m3_s": imported_outdoor,
    }
    provenance = {"phase2_room": room.to_dict(), "source_report": room.source_report}
    return DuctDesignRoomInput(
        room_id=room.room_id, room_name=room.room_name, system_id=room.system_id,
        zone_id=room.zone_id, provenance=provenance, **values,
    )


def adapt_room_engineering_result(
    result: "RoomEngineeringResult",
    overrides: Mapping[str, Mapping[str, Mapping[str, Any]]] | None = None,
    options: DuctDesignOptions | None = None,
    *, project_id: str = "room-engineering-design",
) -> DuctDesignResult:
    """Adapt the real Phase 2 result without mutating it.

    ``overrides`` is keyed by room ID, then target field. For example:
    ``{"R1": {"supply_airflow_m3_s": {"value": 0.55, "unit": "m³/s"}}}``.
    Room airflow is never distributed to terminals automatically.
    """
    if not hasattr(result, "rooms") or not hasattr(result, "source_report"):
        raise TypeError("result must be a room_engineering.RoomEngineeringResult")
    overrides = overrides or {}
    rooms: list[DuctDesignRoomInput] = []
    diagnostics: list[DuctDesignDiagnostic] = []
    for room in result.rooms:
        try:
            rooms.append(_room_input(room, overrides))
        except ValueError as exc:
            diagnostics.append(DuctDesignDiagnostic(
                "invalid_override", DiagnosticSeverity.ERROR, str(exc), room_id=room.room_id,
                suggested_action="Correct the override value and unit."))
            rooms.append(_room_input(room, {}))
    project = DuctDesignProject(
        project_id=project_id, source_room_result_reference=result.source_report,
        rooms=tuple(rooms), design_options=options or DuctDesignOptions(),
        diagnostics=tuple(diagnostics), metadata={"source_contract": "room-engineering/v1"},
    )
    diagnostics.extend(validate_project(project))
    return DuctDesignResult(
        project=replace(project, diagnostics=tuple(diagnostics)),
        validation_status=status_for_diagnostics(diagnostics),
        diagnostics=tuple(diagnostics),
    )


__all__ = ["adapt_room_engineering_result"]
