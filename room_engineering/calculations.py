"""Pure room engineering calculations with explicit units and assumptions."""
from __future__ import annotations

import math

from .models import EngineeringValue, RoomLoads


class CalculationError(ValueError):
    """Raised when an engineering calculation receives invalid inputs."""


def calculated(value: float, unit: str, *, description: str) -> EngineeringValue:
    if not math.isfinite(value):
        raise CalculationError(f"{description}: result is not finite.")
    return EngineeringValue(value, unit, "calculated", raw_value=None)


def area_from_dimensions(length_m: float, width_m: float) -> EngineeringValue:
    """Floor area = length × width; inputs and output are in metres/metres²."""
    if not all(math.isfinite(v) and v > 0 for v in (length_m, width_m)):
        raise CalculationError("Room dimensions must be finite and greater than zero.")
    return calculated(length_m * width_m, "m²", description="Room area")


def volume_from_area_height(area_m2: float, height_m: float) -> EngineeringValue:
    """Room volume = floor area × ceiling height; inputs m²/m and output m³."""
    if not all(math.isfinite(v) and v > 0 for v in (area_m2, height_m)):
        raise CalculationError("Area and ceiling height must be finite and greater than zero.")
    return calculated(area_m2 * height_m, "m³", description="Room volume")


def aggregate_loads(*loads: EngineeringValue | None) -> EngineeringValue | None:
    """Sum loads already normalized to watts; missing inputs remain missing."""
    present = [item for item in loads if item is not None]
    if not present:
        return None
    if any(item.unit != "W" for item in present):
        raise CalculationError("Load aggregation requires watts.")
    if any(item.value is None or item.state != "extracted" for item in present):
        raise CalculationError("Load aggregation requires valid, normalized engineering values.")
    return calculated(math.fsum(float(item.value) for item in present), "W", description="Load aggregation")


def latent_from_total_and_sensible(total: EngineeringValue, sensible: EngineeringValue) -> EngineeringValue:
    """Latent load = total cooling load − sensible cooling load, in watts."""
    if total.unit != "W" or sensible.unit != "W":
        raise CalculationError("Cooling loads must be in watts.")
    if any(
        item.value is None or item.state != "extracted"
        for item in (total, sensible)
    ):
        raise CalculationError("Latent-load calculation requires valid, normalized cooling loads.")
    latent = float(total.value) - float(sensible.value)
    if latent < -1e-9:
        raise CalculationError("Sensible cooling load exceeds total cooling load.")
    return calculated(max(0.0, latent), "W", description="Latent cooling load")


def air_changes_per_hour(airflow_m3_s: float, volume_m3: float) -> EngineeringValue:
    """ACH = supply airflow (m³/s) × 3600 / room volume (m³)."""
    if not math.isfinite(airflow_m3_s) or airflow_m3_s < 0:
        raise CalculationError("Airflow must be finite and non-negative.")
    if not math.isfinite(volume_m3) or volume_m3 <= 0:
        raise CalculationError("Room volume must be finite and greater than zero.")
    return calculated(airflow_m3_s * 3600.0 / volume_m3, "1/h", description="Air changes per hour")


def total_is_consistent(loads: RoomLoads, *, tolerance: float = 0.02) -> bool | None:
    """Return whether sensible + latent agrees with total within relative tolerance."""
    total = loads.total_cooling_w
    sensible = loads.sensible_cooling_w
    latent = loads.latent_cooling_w
    if total is None or sensible is None or latent is None:
        return None
    if total.unit != sensible.unit or total.unit != latent.unit or total.unit != "W":
        raise CalculationError("Cooling loads must all be in watts.")
    if any(
        item.value is None or item.state != "extracted"
        for item in (total, sensible, latent)
    ):
        raise CalculationError("Cooling-load consistency requires valid, normalized values.")
    return abs((float(sensible.value) + float(latent.value)) - float(total.value)) <= max(abs(float(total.value)), 1.0) * tolerance
