"""Unit-safe normalization helpers shared by HAP and room engineering.

The parser preserves the source value and unit. These helpers only produce
canonical values at the room-engineering boundary and never turn missing or
invalid values into zero.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any


class UnitNormalizationError(ValueError):
    """Raised when a value cannot be normalized to the requested quantity."""


@dataclass(frozen=True)
class ParsedNumber:
    value: float | None
    state: str  # extracted, missing, invalid
    raw: Any = None
    message: str | None = None


_NUMBER_RE = re.compile(r"^[+\-]?(?:\d[\d\s.,']*|\.\d+)(?:[eE][+\-]?\d+)?$")


def parse_number(value: Any) -> ParsedNumber:
    """Parse common HAP numeric spellings without guessing malformed values."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return ParsedNumber(None, "missing", value)
    if isinstance(value, bool):
        return ParsedNumber(None, "invalid", value, "Boolean is not an engineering number.")
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = str(value).strip().replace("\u00a0", " ")
        if not _NUMBER_RE.fullmatch(text):
            return ParsedNumber(None, "invalid", value, f"Unsupported numeric format: {value!r}.")
        text = text.replace("'", "").replace(" ", "")
        if "," in text and "." in text:
            text = text.replace(",", "") if text.rfind(".") > text.rfind(",") else text.replace(".", "").replace(",", ".")
        elif "," in text:
            parts = text.split(",")
            if len(parts) > 2 and all(len(part) == 3 for part in parts[1:]):
                text = "".join(parts)
            else:
                left, right = text.rsplit(",", 1)
                left = left.replace(",", "")
                text = left + right if len(right) == 3 and len(left.lstrip("+-")) > 0 else left + "." + right
        elif text.count(".") > 1:
            text = text.replace(".", "")
        try:
            number = float(text)
        except ValueError:
            return ParsedNumber(None, "invalid", value, f"Could not parse number: {value!r}.")
    if not math.isfinite(number):
        return ParsedNumber(None, "invalid", value, "Engineering values must be finite.")
    return ParsedNumber(number, "extracted", value)


def _unit(unit: str | None) -> str:
    return re.sub(r"[\s_]+", "", (unit or "").casefold()).replace("²", "2").replace("³", "3")


def convert(value: Any, unit: str | None, quantity: str) -> float:
    """Convert a finite value to canonical SI units for *quantity*.

    Canonical outputs are: m2, m3, m3/s, W, degC, and Pa.
    """
    parsed = parse_number(value)
    if parsed.state != "extracted":
        raise UnitNormalizationError(parsed.message or f"Value is {parsed.state}.")
    number = parsed.value
    u = _unit(unit)
    if quantity == "area":
        factors = {"m2": 1.0, "sqm": 1.0, "ft2": 0.09290304, "sqft": 0.09290304}
        if u not in factors:
            raise UnitNormalizationError(f"Unsupported area unit {unit!r}.")
        return number * factors[u]
    if quantity == "volume":
        factors = {"m3": 1.0, "ft3": 0.028316846592, "cuft": 0.028316846592}
        if u not in factors:
            raise UnitNormalizationError(f"Unsupported volume unit {unit!r}.")
        return number * factors[u]
    if quantity == "airflow":
        factors = {"m3/s": 1.0, "m3sec": 1.0, "l/s": 0.001, "ls": 0.001, "cfm": 0.00047194745, "m3/h": 1 / 3600}
        if u not in factors:
            raise UnitNormalizationError(f"Unsupported airflow unit {unit!r}.")
        return number * factors[u]
    if quantity == "load":
        factors = {"w": 1.0, "kw": 1000.0, "btu/hr": 0.29307107, "btuh": 0.29307107, "mbh": 293.07107, "ton": 3516.85284, "tons": 3516.85284}
        if u not in factors:
            raise UnitNormalizationError(f"Unsupported load unit {unit!r}.")
        return number * factors[u]
    if quantity == "temperature":
        if u in {"degc", "c", "celsius"}:
            return number
        if u in {"degf", "f", "fahrenheit"}:
            return (number - 32.0) * 5.0 / 9.0
        raise UnitNormalizationError(f"Unsupported temperature unit {unit!r}.")
    if quantity == "pressure":
        factors = {"pa": 1.0, "kpa": 1000.0, "inwg": 249.08891, "in.wg": 249.08891}
        if u not in factors:
            raise UnitNormalizationError(f"Unsupported pressure unit {unit!r}.")
        return number * factors[u]
    raise UnitNormalizationError(f"Unsupported engineering quantity {quantity!r}.")


def area_to(value: float, unit: str) -> float:
    return value / convert(1, unit, "area")


def airflow_to(value: float, unit: str) -> float:
    return value / convert(1, unit, "airflow")


def load_to(value: float, unit: str) -> float:
    return value / convert(1, unit, "load")
