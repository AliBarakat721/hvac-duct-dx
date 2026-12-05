"""Value normalization policy for catalog imports.

Two representations are kept for every source value:

``original``
    Exactly what the source document or file contained, byte for byte. This is
    what provenance records and what an engineer must be able to audit against
    the PDF. It is never rewritten.

``canonical``
    A predictable, unit-explicit value that engineering code may compare and
    calculate with. It is derived from ``original`` by the functions below.

The distinction exists because manufacturer documents are typographically
inconsistent. Page 10 of the Carrier 718 catalogue prints the liquid-line
column as ``1/4"``, ``1/4”``, ``3/8”``, ``3/8”`` -- ASCII quotation mark in the
first cell, U+201D right double quotation mark in the other three. Both mean
"inches". A test that compares the stored value to ``"3/8"`` is therefore
asking a canonical question, not a transcription question, and the answer must
come from a documented policy rather than from stripping characters out of the
database.

The policy implemented here:

* ``original`` keeps the glyph exactly as printed (``3/8”``).
* ``canonical`` strips *inch-mark glyphs only* (``"``, ``”``, ``“``, ``″``,
  ``′``), normalizes Unicode to NFC, collapses internal whitespace, and returns
  ``3/8``.
* The numeric value is available separately as an exact ``Decimal``
  (``0.375``) so no caller has to parse fractions itself.

Stripping is deliberately *not* applied globally to all text: a model number or
a manufacturer name may legitimately contain a quote character, and silently
mangling those would be a data-integrity bug.
"""
from __future__ import annotations

import re
import unicodedata
from decimal import Decimal

from .units import fraction_to_decimal_inch

# Glyphs that mean "inch" in a printed catalogue. U+0022 QUOTATION MARK,
# U+201C/U+201D curly quotes, U+2033 DOUBLE PRIME, U+2032 PRIME.
INCH_GLYPHS = ('"', "\u201c", "\u201d", "\u2033", "\u2032", "\u00b4")

_WHITESPACE = re.compile(r"\s+")
_DIMENSION = re.compile(
    r"(\d+(?:\.\d+)?)\s*[x\u00d7*]\s*(\d+(?:\.\d+)?)\s*[x\u00d7*]\s*(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_NUMBER = re.compile(r"[-+]?\d+(?:[.,]\d+)?")


def canonical_text(value: object) -> str | None:
    """NFC-normalize and collapse whitespace, preserving all other glyphs."""
    if value is None:
        return None
    text = unicodedata.normalize("NFC", str(value)).strip()
    if not text:
        return None
    return _WHITESPACE.sub(" ", text)


def strip_inch_glyphs(value: str) -> str:
    """Remove inch-mark glyphs from a single already-identified inch value."""
    text = unicodedata.normalize("NFC", value)
    for glyph in INCH_GLYPHS:
        text = text.replace(glyph, "")
    return _WHITESPACE.sub(" ", text).strip()


def canonical_inch(value: object) -> str | None:
    """Return the canonical inch string for a printed pipe size.

    ``"3/8\u201d"`` -> ``"3/8"``; ``"1 1/8\u2033"`` -> ``"1 1/8"``;
    ``"0.375"`` -> ``"0.375"`` (not silently rewritten to a fraction).
    """
    if value is None:
        return None
    text = strip_inch_glyphs(str(value))
    if not text:
        return None
    # Remove a trailing unit word if a source wrote "3/8 in".
    text = re.sub(r"\s*(?:in|inch|inches)\.?$", "", text, flags=re.IGNORECASE).strip()
    return text or None


def inch_decimal(value: object) -> Decimal | None:
    """Return the exact decimal inch value, or ``None`` if not parseable."""
    text = canonical_inch(value)
    if text is None:
        return None
    return fraction_to_decimal_inch(text)


def canonical_number(value: object) -> float | None:
    """Parse a numeric cell, returning ``None`` for blank or non-numeric text.

    Thousands separators are removed. A comma used as a decimal separator is
    only accepted when there is exactly one comma and no period, because
    ``"1,234"`` and ``"1,5"`` are otherwise ambiguous across locales.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, Decimal):
        return float(value)
    text = unicodedata.normalize("NFC", str(value)).strip()
    if not text:
        return None
    text = text.replace("\u2212", "-").replace("\u00a0", " ")
    text = re.sub(r"[^0-9,.\-+]", "", text)
    if not text or text in {"-", "+", ".", ","}:
        return None
    if "," in text and "." not in text:
        if text.count(",") == 1 and len(text.split(",")[-1]) <= 2:
            text = text.replace(",", ".")
        else:
            text = text.replace(",", "")
    else:
        text = text.replace(",", "")
    try:
        return float(text)
    except ValueError:
        return None


def canonical_integer(value: object) -> int | None:
    """Parse an integer cell, returning ``None`` rather than inventing zero."""
    number = canonical_number(value)
    if number is None:
        return None
    if number != int(number):
        return None
    return int(number)


def parse_dimensions_mm(value: object) -> tuple[float, float, float] | None:
    """Extract ``(width, height, depth)`` in millimetres from a printed string.

    Handles ``"700 x 210 x 635 mm"`` and ``"700x210x635"``. Returns ``None``
    when the text does not contain three numbers, so callers never receive a
    fabricated ``(0, 0, 0)``.
    """
    if value is None:
        return None
    text = unicodedata.normalize("NFC", str(value))
    match = _DIMENSION.search(text)
    if not match:
        return None
    return tuple(float(part) for part in match.groups())  # type: ignore[return-value]


def parse_power_supply(value: object) -> dict[str, object]:
    """Split a printed supply string into voltage/phase/frequency components.

    ``"220-240/1/50"`` -> ``{"voltage_min_v": 220.0, "voltage_max_v": 240.0,
    "phase": 1, "frequency_hz": 50.0}``. Missing components are omitted, never
    defaulted to zero.
    """
    result: dict[str, object] = {}
    if value is None:
        return result
    text = unicodedata.normalize("NFC", str(value)).strip()
    if not text:
        return result
    parts = [part.strip() for part in re.split(r"[/,]", text) if part.strip()]
    if not parts:
        return result
    voltage = parts[0]
    numbers = [canonical_number(token) for token in re.split(r"[-~\u2013]", voltage)]
    numbers = [n for n in numbers if n is not None]
    if len(numbers) == 1:
        result["voltage_v"] = numbers[0]
    elif len(numbers) >= 2:
        result["voltage_min_v"] = min(numbers)
        result["voltage_max_v"] = max(numbers)
    for part in parts[1:]:
        number = canonical_number(part)
        if number is None:
            continue
        if number in (50.0, 60.0) and "frequency_hz" not in result:
            result["frequency_hz"] = number
        elif number in (1.0, 3.0) and "phase" not in result:
            result["phase"] = int(number)
    return result


def normalize_boolean(value: object) -> bool | None:
    """Interpret common yes/no spellings; ``None`` when ambiguous."""
    if value is None or isinstance(value, bool):
        return value
    text = canonical_text(value)
    if text is None:
        return None
    lowered = text.lower()
    if lowered in {"y", "yes", "true", "1", "x"}:
        return True
    if lowered in {"n", "no", "false", "0"}:
        return False
    return None
