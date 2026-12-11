"""Explicit unit conversions used by the canonical catalog schema.

Every conversion is named after the unit pair it converts and carries its
factor in the docstring. Nothing here guesses a unit: a caller must state which
unit it holds. That is the whole point of the canonical layer -- engineering
code receives values in one documented unit per field, while source documents
keep whatever unit the manufacturer printed.
"""
from __future__ import annotations

from decimal import Decimal

# Exact or standard conversion factors.
CFM_PER_M3H = 1.0 / 1.699  # 1 m3/h = 0.5886 cfm; 1 cfm = 1.699 m3/h
M3H_PER_CFM = 1.699
PA_PER_INWG = 249.08891  # 1 in.wg = 249.08891 Pa at 4 degC water column
MM_PER_INCH = 25.4
BTUH_PER_KBTU = 1000.0
BTUH_PER_WATT = 3.412141633
WATT_PER_BTUH = 1.0 / BTUH_PER_WATT


def cfm_to_m3h(cfm: float) -> float:
    """Convert cubic feet per minute to cubic metres per hour."""
    return float(cfm) * M3H_PER_CFM


def m3h_to_cfm(m3h: float) -> float:
    """Convert cubic metres per hour to cubic feet per minute."""
    return float(m3h) * CFM_PER_M3H


def inwg_to_pa(inwg: float) -> float:
    """Convert inches of water gauge to pascals."""
    return float(inwg) * PA_PER_INWG


def pa_to_inwg(pa: float) -> float:
    """Convert pascals to inches of water gauge."""
    return float(pa) / PA_PER_INWG


def mm_to_inch(mm: float) -> float:
    """Convert millimetres to inches."""
    return float(mm) / MM_PER_INCH


def inch_to_mm(inch: float) -> float:
    """Convert inches to millimetres."""
    return float(inch) * MM_PER_INCH


def kbtu_to_btuh(kbtu: float) -> float:
    """Convert thousands of Btu per hour to Btu per hour."""
    return float(kbtu) * BTUH_PER_KBTU


def btuh_to_kbtu(btuh: float) -> float:
    """Convert Btu per hour to thousands of Btu per hour."""
    return float(btuh) / BTUH_PER_KBTU


def watt_to_btuh(watt: float) -> float:
    """Convert watts to Btu per hour."""
    return float(watt) * BTUH_PER_WATT


def btuh_to_watt(btuh: float) -> float:
    """Convert Btu per hour to watts."""
    return float(btuh) * WATT_PER_BTUH


def fraction_to_decimal_inch(value: str) -> Decimal | None:
    """Convert a printed inch fraction (``"3/8"``, ``"1 1/8"``) to a Decimal.

    Returns ``None`` when the text is not a fraction. Decimal arithmetic is used
    so that ``3/8`` becomes exactly ``0.375`` rather than a binary approximation.
    """
    text = (value or "").strip()
    if not text:
        return None
    parts = text.replace("-", " ").split()
    total = Decimal(0)
    try:
        for part in parts:
            if "/" in part:
                numerator, denominator = part.split("/", 1)
                total += Decimal(numerator) / Decimal(denominator)
            else:
                total += Decimal(part)
    except (ArithmeticError, ValueError):
        return None
    return total


def decimal_inch_to_mm(value: Decimal) -> float:
    """Convert a decimal inch value to millimetres."""
    return float(value) * MM_PER_INCH


# Canonical unit per field. Used by the import engine to reject a mapping whose
# declared unit disagrees with the schema.
CANONICAL_UNITS: dict[str, str] = {
    "nominal_capacity_btuh": "Btu/h",
    "total_capacity_btuh": "Btu/h",
    "sensible_capacity_btuh": "Btu/h",
    "airflow_cfm": "cfm",
    "airflow_m3h": "m3/h",
    "esp_inwg": "in.wg",
    "esp_pa": "Pa",
    "indoor_db_c": "°C",
    "indoor_wb_c": "°C",
    "outdoor_db_c": "°C",
    "sound_dba": "dB(A)",
    "voltage_v": "V",
    "frequency_hz": "Hz",
    "width_mm": "mm",
    "height_mm": "mm",
    "depth_mm": "mm",
    "weight_kg": "kg",
    "max_pipe_length_m": "m",
    "max_height_diff_m": "m",
    "eer_btu_wh": "Btu/(W.h)",
    "cop_ww": "W/W",
    "liquid_line_in": "in",
    "gas_line_in": "in",
    "source_page": "page",
}
