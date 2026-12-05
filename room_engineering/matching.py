"""Deterministic, non-positional matching between imported and application rooms."""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Iterable

from .models import RoomEngineering


def normalize_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


class MatchStatus(str, Enum):
    MATCHED = "matched"
    CONFIRMED = "confirmed"
    UNMATCHED = "unmatched"
    AMBIGUOUS = "ambiguous"
    DUPLICATE = "duplicate"


@dataclass(frozen=True)
class RoomMatch:
    imported_room_id: str
    application_room_id: str | None
    status: MatchStatus
    reason: str
    candidates: tuple[str, ...] = ()


def match_rooms(imported: Iterable[RoomEngineering], application: Iterable[RoomEngineering], confirmed: dict[str, str] | None = None) -> list[RoomMatch]:
    """Match by stable ID, then normalized exact name; confirmed mappings win."""
    confirmed = dict(confirmed or {})
    app = list(application)
    by_id: dict[str, list[RoomEngineering]] = {}
    by_name: dict[str, list[RoomEngineering]] = {}
    for room in app:
        by_id.setdefault(room.room_id, []).append(room)
        by_name.setdefault(normalize_name(room.room_name), []).append(room)
    result: list[RoomMatch] = []
    seen_imported: set[str] = set()
    for room in imported:
        if room.room_id in seen_imported:
            result.append(RoomMatch(room.room_id, None, MatchStatus.DUPLICATE, "Imported room ID is duplicated."))
            continue
        seen_imported.add(room.room_id)
        mapped = confirmed.get(room.room_id)
        if mapped is not None:
            candidates = by_id.get(mapped, [])
            if len(candidates) == 1:
                result.append(RoomMatch(room.room_id, mapped, MatchStatus.CONFIRMED, "Explicit user-confirmed mapping."))
            elif not candidates:
                result.append(RoomMatch(room.room_id, None, MatchStatus.UNMATCHED, "Confirmed target room does not exist."))
            else:
                result.append(RoomMatch(room.room_id, None, MatchStatus.AMBIGUOUS, "Confirmed target ID is duplicated.", tuple(item.room_id for item in candidates)))
            continue
        candidates = by_id.get(room.room_id, [])
        if len(candidates) == 1:
            result.append(RoomMatch(room.room_id, candidates[0].room_id, MatchStatus.MATCHED, "Stable room ID match."))
            continue
        if len(candidates) > 1:
            result.append(RoomMatch(room.room_id, None, MatchStatus.AMBIGUOUS, "Room ID is duplicated in application rooms.", tuple(item.room_id for item in candidates)))
            continue
        candidates = by_name.get(normalize_name(room.room_name), [])
        if len(candidates) == 1:
            result.append(RoomMatch(room.room_id, candidates[0].room_id, MatchStatus.MATCHED, "Normalized exact room-name match."))
        elif len(candidates) > 1:
            result.append(RoomMatch(room.room_id, None, MatchStatus.AMBIGUOUS, "Normalized room name matches multiple application rooms.", tuple(item.room_id for item in candidates)))
        else:
            result.append(RoomMatch(room.room_id, None, MatchStatus.UNMATCHED, "No stable ID or normalized exact name match."))
    return result
