"""Phase 2 ``RoomEngineeringResult`` to Phase 3.1 contract adapter.

This is the only place where Phase 2 room data is translated into the duct
design contract. The Phase 2 model stays the single canonical room model: the
adapter reads it and never mutates it, never invents values, and never converts
units implicitly.
"""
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

#: Override targets and the quantity they are normalized as. Only airflow is
#: overridable in Phase 3.1; geometry and loads must come from Phase 2.
_ALLOWED_OVERRIDE_FIELDS = {
    "supply_airflow_m3_s": "airflow",
    "outdoor_airflow_m3_s": "airflow",
}

#: Explicit Phase 2 source -> contract source mapping. Unknown sources are
#: reported, never silently relabelled.
_SOURCE_MAP = {
    "hap_report": ValueSource.HAP_IMPORT,
    "calculated": ValueSource.CALCULATED,
    "user": ValueSource.USER_INPUT,
    "user_input": ValueSource.USER_INPUT,
    "default_assumption": ValueSource.DEFAULT_ASSUMPTION,
}


def _source_value(
    value: "EngineeringValue | None",
    room_id: str,
    field: str,
    diagnostics: list[DuctDesignDiagnostic],
) -> DuctDesignValue | None:
    """Map a Phase 2 value, preserving raw value, raw unit and provenance.

    A missing value stays ``None``. A value whose source is not recognised is
    dropped with an ERROR diagnostic rather than being labelled ``USER_INPUT``.
    """
    if value is None:
        return None
    source = _SOURCE_MAP.get(str(value.source))
    if source is None:
        diagnostics.append(DuctDesignDiagnostic(
            "unknown_value_source", DiagnosticSeverity.ERROR,
            f"{field} has unsupported source {value.source!r}; the value was not imported.",
            room_id=room_id,
            suggested_action="Re-import the room or supply an explicit override.",
        ))
        return None
    return DuctDesignValue(
        value=value.value, unit=value.unit, source=source, raw_value=value.raw_value,
        raw_unit=value.raw_unit, source_report=value.source_report,
        source_section=value.source_section, source_line=value.source_line, room_id=room_id,
    )


def _override_value(raw: Mapping[str, Any], room_id: str, field: str) -> DuctDesignValue:
    """Build an explicit override value from a user-supplied mapping.

    ``raw`` must carry both ``value`` and ``unit``; no unit is assumed. The
    override is converted to the canonical unit and both the entered value/unit
    and the canonical value/unit are retained.
    """
    if field not in _ALLOWED_OVERRIDE_FIELDS:
        raise ValueError(f"Unsupported override field {field!r}.")
    if not isinstance(raw, Mapping):
        raise ValueError(f"Override for {room_id}.{field} must be a mapping.")
    if "value" not in raw or "unit" not in raw:
        raise ValueError(f"Override for {room_id}.{field} requires both 'value' and 'unit'.")
    try:
        numeric = float(raw["value"])
        unit = str(raw["unit"])
        canonical = convert(numeric, unit, _ALLOWED_OVERRIDE_FIELDS[field])
    except (KeyError, TypeError, ValueError, UnitNormalizationError) as exc:
        raise ValueError(f"Invalid override for {room_id}.{field}: {exc}") from exc
    if canonical < 0:
        raise ValueError(f"Override for {room_id}.{field} cannot be negative.")
    return DuctDesignValue(
        value=canonical, unit="m\u00b3/s", source=ValueSource.USER_OVERRIDE,
        raw_value=numeric, raw_unit=unit, room_id=room_id,
        override_reason=raw.get("reason"), revision_id=raw.get("revision_id"),
    )


def _room_input(
    room, overrides: Mapping[str, Mapping[str, Any]],
) -> tuple[DuctDesignRoomInput, list[DuctDesignDiagnostic]]:
    """Translate one Phase 2 room. Returns the input plus any diagnostics."""
    diagnostics: list[DuctDesignDiagnostic] = []
    imported_supply = _source_value(
        room.airflow.supply_m3_s, room.room_id, "supply_airflow_m3_s", diagnostics)
    imported_outdoor = _source_value(
        room.airflow.outdoor_m3_s, room.room_id, "outdoor_airflow_m3_s", diagnostics)
    supply = imported_supply
    outdoor = imported_outdoor
    for field, raw in overrides.get(room.room_id, {}).items():
        try:
            value = _override_value(raw, room.room_id, field)
        except ValueError as exc:
            diagnostics.append(DuctDesignDiagnostic(
                "invalid_override", DiagnosticSeverity.ERROR, str(exc), room_id=room.room_id,
                suggested_action="Correct the override value and unit."))
            continue
        if field == "supply_airflow_m3_s":
            supply = value
        elif field == "outdoor_airflow_m3_s":
            outdoor = value
    values = {
        "area_m2": _source_value(room.area_m2, room.room_id, "area_m2", diagnostics),
        "volume_m3": _source_value(room.volume_m3, room.room_id, "volume_m3", diagnostics),
        "sensible_cooling_w": _source_value(
            room.loads.sensible_cooling_w, room.room_id, "sensible_cooling_w", diagnostics),
        "latent_cooling_w": _source_value(
            room.loads.latent_cooling_w, room.room_id, "latent_cooling_w", diagnostics),
        "total_cooling_w": _source_value(
            room.loads.total_cooling_w, room.room_id, "total_cooling_w", diagnostics),
        "heating_w": _source_value(room.loads.heating_w, room.room_id, "heating_w", diagnostics),
        "supply_airflow_m3_s": supply,
        "outdoor_airflow_m3_s": outdoor,
        "imported_supply_airflow_m3_s": imported_supply,
        "imported_outdoor_airflow_m3_s": imported_outdoor,
    }
    provenance = {
        "phase2_room": room.to_dict(),
        "source_report": room.source_report,
        "source_contract": "room-engineering/v1",
    }
    return DuctDesignRoomInput(
        room_id=room.room_id, room_name=room.room_name, system_id=room.system_id,
        zone_id=room.zone_id, provenance=provenance, **values,
    ), diagnostics


def _require_phase2_result(result: Any) -> "RoomEngineeringResult":
    """Reject anything that is not a real Phase 2 result.

    Duck-typing is deliberately not used: an object that merely has ``rooms``
    and ``source_report`` could be a legacy mapping wrapper, and silently
    accepting it would create a second room model.
    """
    from room_engineering.models import RoomEngineeringResult

    if not isinstance(result, RoomEngineeringResult):
        raise TypeError(
            "result must be a room_engineering.models.RoomEngineeringResult, "
            f"got {type(result).__name__}"
        )
    return result


def adapt_room_engineering_result(
    result: "RoomEngineeringResult",
    overrides: Mapping[str, Mapping[str, Mapping[str, Any]]] | None = None,
    options: DuctDesignOptions | None = None,
    *, project_id: str = "room-engineering-design",
) -> DuctDesignResult:
    """Adapt the real Phase 2 result without mutating it.

    ``overrides`` is keyed by room ID, then target field. For example:
    ``{"R1": {"supply_airflow_m3_s": {"value": 0.55, "unit": "m\u00b3/s"}}}``.
    Room airflow is never distributed to terminals automatically.
    """
    result = _require_phase2_result(result)
    overrides = overrides or {}
    rooms: list[DuctDesignRoomInput] = []
    diagnostics: list[DuctDesignDiagnostic] = []
    for room in result.rooms:
        room_input, room_diagnostics = _room_input(room, overrides)
        rooms.append(room_input)
        diagnostics.extend(room_diagnostics)
    project = DuctDesignProject(
        project_id=project_id, source_room_result_reference=result.source_report,
        rooms=tuple(rooms), design_options=options or DuctDesignOptions(),
        metadata={"source_contract": "room-engineering/v1"},
    )
    # validate_project() already starts from project.diagnostics, so validate a
    # diagnostic-free copy and combine once to avoid duplicated entries.
    validation = validate_project(project)
    all_diagnostics = tuple(diagnostics) + validation
    project = replace(project, diagnostics=all_diagnostics)
    return DuctDesignResult(
        project=project,
        validation_status=status_for_diagnostics(all_diagnostics),
        diagnostics=all_diagnostics,
    )


__all__ = ["adapt_room_engineering_result"]
