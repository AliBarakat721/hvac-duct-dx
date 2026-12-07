"""Deterministic, non-positional matching between imported and application rooms."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import Enum
from typing import Iterable

from .models import RoomEngineering


def is_valid_english_name(value: str) -> bool:
    """Accept non-empty names composed of Latin letters, digits and punctuation."""
    value = unicodedata.normalize("NFKC", str(value or "")).strip()
    if not value:
        return False
    has_alphanumeric = False
    for char in value:
        if char.isalpha() and not (char.isascii() and char.isalpha()):
            return False
        if char.isdigit() and not char.isascii():
            return False
        has_alphanumeric = has_alphanumeric or char.isalpha() or char.isdigit()
        if not (char.isalpha() or char.isdigit() or char.isspace()
                or unicodedata.category(char)[0] in {"P", "S"}):
            return False
    return has_alphanumeric


def normalize_name(value: str) -> str:
    """Case-fold English names; punctuation and whitespace normalize to spaces."""
    if not is_valid_english_name(value):
        return ""
    text = unicodedata.normalize("NFKC", str(value)).casefold()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


class MatchStatus(str, Enum):
    MATCHED = "matched"
    CONFIRMED = "confirmed"
    UNMATCHED = "unmatched"
    AMBIGUOUS = "ambiguous"
    DUPLICATE = "duplicate"
    INVALID_NAME = "invalid_name"


@dataclass(frozen=True)
class RoomMatch:
    imported_room_id: str
    application_room_id: str | None
    status: MatchStatus
    reason: str
    candidates: tuple[str, ...] = ()
    confidence: float = 0.0
    reasons: tuple[str, ...] = ()


def match_rooms(imported: Iterable[RoomEngineering], application: Iterable[RoomEngineering], confirmed: dict[str, str] | None = None) -> list[RoomMatch]:
    """Match by stable ID, then normalized exact name; confirmed mappings win."""
    confirmed = dict(confirmed or {})
    app = list(application)
    by_id: dict[str, list[RoomEngineering]] = {}
    by_name: dict[str, list[RoomEngineering]] = {}
    for room in app:
        if not is_valid_english_name(room.room_name):
            continue
        by_id.setdefault(room.room_id, []).append(room)
        normalized = normalize_name(room.room_name)
        if normalized:
            by_name.setdefault(normalized, []).append(room)
    result: list[RoomMatch] = []
    seen_imported: set[str] = set()
    for room in imported:
        if room.room_id in seen_imported:
            result.append(RoomMatch(room.room_id, None, MatchStatus.DUPLICATE, "Imported room ID is duplicated.", confidence=0.0, reasons=("duplicate_source_id",)))
            continue
        seen_imported.add(room.room_id)
        if not is_valid_english_name(room.room_name):
            result.append(RoomMatch(
                room.room_id, None, MatchStatus.INVALID_NAME,
                "Imported room name is empty or not an English Latin-script name; provide an English replacement.",
                confidence=0.0, reasons=("invalid_name",)))
            continue
        mapped = confirmed.get(room.room_id)
        if mapped is not None:
            candidates = by_id.get(mapped, [])
            if len(candidates) == 1:
                result.append(RoomMatch(room.room_id, mapped, MatchStatus.CONFIRMED, "Explicit user-confirmed mapping.", confidence=1.0, reasons=("user_confirmed",)))
            elif not candidates:
                result.append(RoomMatch(room.room_id, None, MatchStatus.UNMATCHED, "Confirmed target room does not exist."))
            else:
                result.append(RoomMatch(room.room_id, None, MatchStatus.AMBIGUOUS, "Confirmed target ID is duplicated.", tuple(item.room_id for item in candidates)))
            continue
        candidates = by_id.get(room.room_id, [])
        if len(candidates) == 1:
            result.append(RoomMatch(room.room_id, candidates[0].room_id, MatchStatus.MATCHED, "Stable room ID match.", confidence=1.0, reasons=("stable_id",)))
            continue
        if len(candidates) > 1:
            result.append(RoomMatch(room.room_id, None, MatchStatus.AMBIGUOUS, "Room ID is duplicated in application rooms.", tuple(item.room_id for item in candidates)))
            continue
        normalized_name = normalize_name(room.room_name)
        candidates = by_name.get(normalized_name, []) if normalized_name else []
        if len(candidates) == 1:
            result.append(RoomMatch(room.room_id, candidates[0].room_id, MatchStatus.MATCHED, "Normalized exact room-name match.", confidence=0.9, reasons=("english_normalized_exact_name",)))
        elif len(candidates) > 1:
            result.append(RoomMatch(room.room_id, None, MatchStatus.AMBIGUOUS, "Normalized room name matches multiple application rooms.", tuple(item.room_id for item in candidates)))
        else:
            result.append(RoomMatch(room.room_id, None, MatchStatus.UNMATCHED, "No stable ID or non-empty normalized exact name match.", confidence=0.0, reasons=(("empty_normalized_name",) if not normalized_name else ("no_candidate",))))
    return result
