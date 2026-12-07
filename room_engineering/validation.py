"""Validation for canonical room engineering records."""
from __future__ import annotations

from dataclasses import dataclass

from .calculations import total_is_consistent
from .matching import is_valid_english_name
from .models import RoomEngineering


@dataclass(frozen=True)
class RoomValidationIssue:
    severity: str
    code: str
    message: str
    room_id: str | None = None


def validate_room(room: RoomEngineering) -> list[RoomValidationIssue]:
    issues: list[RoomValidationIssue] = []
    def issue(severity, code, message):
        issues.append(RoomValidationIssue(severity, code, message, room.room_id))
    if not room.room_id.strip():
        issue("ERROR", "ROOM_ID_MISSING", "Room identifier is missing.")
    if not room.room_name.strip():
        issue("ERROR", "ROOM_NAME_MISSING", "Room name is missing.")
    elif not is_valid_english_name(room.room_name):
        issue("ERROR", "INVALID_NAME", "Room name is not an English Latin-script name; provide an English replacement.")
    for label, item in (("area", room.area_m2), ("volume", room.volume_m3), ("ceiling height", room.ceiling_height_m)):
        if item is not None and item.value <= 0:
            issue("ERROR", "INVALID_DIMENSION", f"{label.capitalize()} must be greater than zero.")
    for label, item in (("sensible cooling", room.loads.sensible_cooling_w), ("latent cooling", room.loads.latent_cooling_w), ("total cooling", room.loads.total_cooling_w), ("heating", room.loads.heating_w), ("supply airflow", room.airflow.supply_m3_s), ("outdoor airflow", room.airflow.outdoor_m3_s)):
        if item is not None and item.value < 0:
            issue("ERROR", "NEGATIVE_ENGINEERING_VALUE", f"{label.capitalize()} cannot be negative.")
    try:
        consistent = total_is_consistent(room.loads)
    except ValueError as exc:
        issue("ERROR", "UNIT_MISMATCH", str(exc))
    else:
        if consistent is False:
            issue("ERROR", "COOLING_LOAD_INCONSISTENT", "Sensible plus latent cooling does not agree with total cooling.")
    if room.loads.total_cooling_w is None:
        issue("WARNING", "TOTAL_COOLING_MISSING", "Total cooling load is missing.")
    if room.airflow.supply_m3_s is None:
        issue("WARNING", "SUPPLY_AIRFLOW_MISSING", "Required supply airflow is missing.")
    return issues


def validate_rooms(rooms: list[RoomEngineering] | tuple[RoomEngineering, ...]) -> list[RoomValidationIssue]:
    issues = [issue for room in rooms for issue in validate_room(room)]
    ids: dict[str, list[RoomEngineering]] = {}
    for room in rooms:
        ids.setdefault(room.room_id, []).append(room)
    for room_id, duplicates in ids.items():
        if len(duplicates) > 1:
            issues.append(RoomValidationIssue("ERROR", "DUPLICATE_ROOM_ID", f"Room identifier {room_id!r} is duplicated.", room_id))
    return issues
