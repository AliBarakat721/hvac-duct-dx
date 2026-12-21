"""HAP-to-room engineering integration; independent of Qt and widgets."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from hap import StructuredHAPParser
from hap.models import AirSystem, SourceValue
from hap.normalization import UnitNormalizationError, convert

from .calculations import latent_from_total_and_sensible
from .models import EngineeringValue, RoomAirflow, RoomEngineering, RoomEngineeringResult, RoomLoads
from .validation import validate_rooms


def _value(item: SourceValue | None, quantity: str, unit: str, report_id: str | None) -> EngineeringValue | None:
    if item is None or item.normalized_value is None:
        return None
    try:
        canonical = convert(item.normalized_value, item.normalized_unit, quantity)
    except UnitNormalizationError:
        # Preserve the source exactly, but never relabel an unconverted value
        # as SI. A null canonical value makes the field unusable downstream.
        return EngineeringValue(
            None, unit, "hap_report", item.source_section, item.source_line,
            report_id, "invalid_unit", item.value, item.unit,
        )
    return EngineeringValue(canonical, unit, "hap_report", item.source_section, item.source_line, report_id, item.state, item.value, item.unit)


def _room_from_space(space, system: AirSystem, report_id: str | None) -> RoomEngineering:
    total = _value(space.cooling_load.total, "load", "W", report_id)
    sensible = _value(space.cooling_load.sensible, "load", "W", report_id)
    latent = None
    if (
        total is not None and sensible is not None
        and total.value is not None and sensible.value is not None
        and total.state == "extracted" and sensible.state == "extracted"
    ):
        try:
            latent = latent_from_total_and_sensible(total, sensible)
        except ValueError:
            latent = None
    heating = _value(space.heating_load.total, "load", "W", report_id)
    area = _value(space.area, "area", "m²", report_id)
    supply = _value(space.cooling_load.airflow, "airflow", "m³/s", report_id)
    outdoor = _value(space.ventilation.outdoor_airflow, "airflow", "m³/s", report_id)
    sections = tuple(dict.fromkeys(filter(None, (getattr(item, "source_section", None) for item in (
        space.area, space.cooling_load.total, space.cooling_load.sensible, space.cooling_load.airflow, space.heating_load.total)))))
    room = RoomEngineering(
        room_id=space.space_id, room_name=space.space_name, system_id=system.system_id,
        zone_id=space.zone_id, area_m2=area,
        loads=RoomLoads(sensible_cooling_w=sensible, latent_cooling_w=latent, total_cooling_w=total, heating_w=heating),
        airflow=RoomAirflow(supply_m3_s=supply, outdoor_m3_s=outdoor), source_report=report_id,
        source_sections=sections, extraction_metadata={
            "hap_space_id": space.space_id,
            "hap_source_identity": getattr(space, "source_identity", None) or space.space_id,
            "hap_zone_id": space.zone_id,
            "original_room_name": space.space_name,
        },
    )
    invalid_values = [
        (space.area, "area"), (space.cooling_load.total, "load"),
        (space.cooling_load.sensible, "load"), (space.cooling_load.airflow, "airflow"),
        (space.heating_load.total, "load"), (space.ventilation.outdoor_airflow, "airflow"),
    ]
    for value, quantity in invalid_values:
        if value is not None and value.normalized_value is not None and _is_unsupported_unit(value, quantity):
            room.validation_status = "error"
            room.validation_messages.append(
                f"Unsupported HAP unit {value.normalized_unit!r}; source value {value.value!r} "
                "was preserved but excluded from canonical SI calculations."
            )
    return room


def _is_unsupported_unit(item: SourceValue, quantity: str) -> bool:
    try:
        convert(item.normalized_value, item.normalized_unit, quantity)
    except UnitNormalizationError:
        return True
    return False


def _room_from_zone(zone, system: AirSystem, report_id: str | None) -> RoomEngineering:
    total = _value(zone.cooling_load.total, "load", "W", report_id)
    sensible = _value(zone.cooling_load.sensible, "load", "W", report_id)
    supply = _value(zone.cooling_load.airflow, "airflow", "m³/s", report_id)
    heating = _value(zone.heating_load.total, "load", "W", report_id)
    area = _value(zone.area, "area", "m²", report_id)
    room = RoomEngineering(room_id=zone.zone_id, room_name=zone.zone_name, system_id=system.system_id,
        zone_id=zone.zone_id, area_m2=area,
        loads=RoomLoads(total_cooling_w=total, sensible_cooling_w=sensible, heating_w=heating),
        airflow=RoomAirflow(supply_m3_s=supply), source_report=report_id,
        source_sections=tuple(filter(None, (getattr(zone.area, "source_section", None), getattr(zone.cooling_load.total, "source_section", None), getattr(zone.cooling_load.sensible, "source_section", None)))),
        extraction_metadata={"hap_zone_id": zone.zone_id,
            "original_room_name": zone.zone_name})
    for value, quantity in (
        (zone.area, "area"), (zone.cooling_load.total, "load"),
        (zone.cooling_load.sensible, "load"), (zone.cooling_load.airflow, "airflow"),
        (zone.heating_load.total, "load"),
    ):
        if value is not None and value.normalized_value is not None and _is_unsupported_unit(value, quantity):
            room.validation_status = "error"
            room.validation_messages.append(
                f"Unsupported HAP unit {value.normalized_unit!r}; source value {value.value!r} "
                "was preserved but excluded from canonical SI calculations."
            )
    return room


def report_identity(path: str | Path) -> str:
    """Return a stable report identity (filename plus SHA-256) for provenance."""
    source = Path(path)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    return f"{source.name}#{digest}"


def rooms_from_hap_result(result, report_id: str | None = None) -> tuple[RoomEngineering, ...]:
    rooms: list[RoomEngineering] = []
    for system in result.project.systems:
        spaces = [space for space in result.project.spaces if space.zone_id in set(system.zone_ids)]
        if spaces:
            rooms.extend(_room_from_space(space, system, report_id) for space in spaces)
        else:
            rooms.extend(_room_from_zone(zone, system, report_id) for zone in result.project.zones if zone.zone_id in set(system.zone_ids))
    return tuple(rooms)


def import_hap_text(text: str, *, report_id: str | None = None) -> tuple[Any, RoomEngineeringResult]:
    parser = StructuredHAPParser()
    headers = list(re.finditer(r"^\s*Air\s+System\s+Information\s*$", text, re.I | re.M))
    named_headers = []
    for match in headers:
        preview = text[match.start():match.start() + 1200]
        preview = re.sub(r"\s+", " ", preview)
        name_match = re.search(r"Air System Name\s+([A-Za-z0-9_.-]+)", preview, re.I)
        name = name_match.group(1).strip() if name_match else None
        if name and (not named_headers or name.casefold() != named_headers[-1][1].casefold()):
            named_headers.append((match, name))
    selected_headers = [item[0] for item in named_headers]
    segments = [text[match.start():selected_headers[index + 1].start() if index + 1 < len(selected_headers) else len(text)]
                for index, match in enumerate(selected_headers)] or [text]
    parsed_results = [parser.parse_text(segment) for segment in segments]
    parsed = parsed_results[0]
    rooms = tuple(room for item in parsed_results for room in rooms_from_hap_result(item, report_id))
    issues = validate_rooms(rooms)
    parser_messages = tuple(issue.message for item in parsed_results for issue in item.validation.issues)
    status = "error" if any(item.severity == "ERROR" for item in issues) or any(room.validation_status == "error" for room in rooms) else "warning" if issues or parser_messages else "passed"
    for room in rooms:
        validation_messages = [item.message for item in issues if item.room_id == room.room_id]
        room.validation_messages = list(dict.fromkeys(room.validation_messages + validation_messages))
        if any(item.room_id == room.room_id and item.severity == "ERROR" for item in issues) or room.validation_status == "error":
            room.validation_status = "error"
        elif validation_messages or room.validation_status == "warning":
            room.validation_status = "warning"
        else:
            room.validation_status = "passed"
    messages = tuple(item.message for item in issues) + parser_messages + tuple(
        message for room in rooms for message in room.validation_messages
    )
    return parsed, RoomEngineeringResult(tuple(rooms), report_id, status, tuple(dict.fromkeys(messages)))


def import_hap_report(path: str | Path) -> tuple[Any, RoomEngineeringResult]:
    report_id = report_identity(path)
    parsed = StructuredHAPParser().parse(path)
    rooms = rooms_from_hap_result(parsed, report_id)
    issues = validate_rooms(rooms)
    status = "error" if any(item.severity == "ERROR" for item in issues) or any(room.validation_status == "error" for room in rooms) else "warning" if issues or parsed.validation.status == "warning" else "passed"
    for room in rooms:
        validation_messages = [item.message for item in issues if item.room_id == room.room_id]
        room.validation_messages = list(dict.fromkeys(room.validation_messages + validation_messages))
        if any(item.room_id == room.room_id and item.severity == "ERROR" for item in issues) or room.validation_status == "error":
            room.validation_status = "error"
        elif validation_messages or room.validation_status == "warning":
            room.validation_status = "warning"
        else:
            room.validation_status = "passed"
    messages = tuple(item.message for item in issues) + tuple(
        message for room in rooms for message in room.validation_messages
    )
    return parsed, RoomEngineeringResult(tuple(rooms), report_id, status, tuple(dict.fromkeys(messages)))
