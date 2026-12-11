"""Registry-backed air-density validation and conversion."""
from __future__ import annotations
import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any

_DATA_PATH = Path(__file__).with_name("data") / "units" / "density_units.json"
_CANONICAL_UNIT = "kg/m3"

def _normalize_token(value: str) -> str:
    return "".join(value.strip().lower().split())

@lru_cache(maxsize=1)
def _registry() -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    try:
        payload = json.loads(_DATA_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Air-density unit registry cannot be loaded: {exc}") from exc
    if payload.get("schema_version") != 1 or payload.get("canonical_unit") != _CANONICAL_UNIT:
        raise RuntimeError("Unsupported air-density unit registry schema or canonical unit.")
    aliases: dict[str, dict[str, Any]] = {}
    codes: set[str] = set()
    for item in payload.get("units", []):
        code, factor = item.get("code"), item.get("factor_to_kg_m3")
        if not isinstance(code, str) or not code or code in codes:
            raise RuntimeError("Air-density registry contains a missing or duplicate unit code.")
        if isinstance(factor, bool) or not isinstance(factor, (int, float)) or not math.isfinite(float(factor)) or factor <= 0:
            raise RuntimeError(f"Air-density registry factor for {code!r} must be finite and positive.")
        codes.add(code)
        for alias in (code, item.get("symbol", ""), *item.get("aliases", [])):
            if not isinstance(alias, str) or not alias.strip():
                continue
            key = _normalize_token(alias)
            old = aliases.get(key)
            if old is not None and old["code"] != code:
                raise RuntimeError(f"Ambiguous air-density unit alias: {alias!r}.")
            aliases[key] = item
    if _CANONICAL_UNIT not in aliases:
        raise RuntimeError("Air-density registry does not define its canonical unit.")
    return payload, aliases

def supported_air_density_units() -> tuple[str, ...]:
    payload, _ = _registry()
    return tuple(item["symbol"] for item in payload["units"])

def normalize_air_density_unit(unit: object) -> str:
    """Validate a registered unit spelling and return canonical kg/m3."""
    if not isinstance(unit, str):
        raise ValueError("Air density unit must be a string.")
    _, aliases = _registry()
    if _normalize_token(unit) not in aliases:
        raise ValueError(f"Unsupported air density unit {unit!r}; use a registered density unit.")
    return _CANONICAL_UNIT

def convert_air_density(value: object, unit: object = _CANONICAL_UNIT) -> float:
    """Convert a finite positive mass density to canonical kg/m3."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Air density must be a finite positive number.")
    try:
        numeric = float(value)
    except (OverflowError, TypeError, ValueError) as exc:
        raise ValueError("Air density must be a finite positive number.") from exc
    if not math.isfinite(numeric) or numeric <= 0:
        raise ValueError("Air density must be a finite positive number.")
    if not isinstance(unit, str):
        raise ValueError("Air density unit must be a string.")
    _, aliases = _registry()
    item = aliases.get(_normalize_token(unit))
    if item is None:
        raise ValueError(f"Unsupported air density unit {unit!r}; use a registered density unit.")
    converted = numeric * float(item["factor_to_kg_m3"])
    if not math.isfinite(converted) or converted <= 0:
        raise ValueError("Converted air density must be finite and positive.")
    return converted

def validate_air_density(value: object, unit: object = _CANONICAL_UNIT) -> float:
    """Validate and return density converted to canonical kg/m3."""
    return convert_air_density(value, unit)
