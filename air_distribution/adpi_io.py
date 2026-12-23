"""CSV input adapter for occupied-zone ADPI samples.

CSV rows must explicitly identify whether they belong to the engineer-defined
occupied zone. This module validates coordinates against the current room
polygon and height; it does not establish the occupied-zone definition or
verify whether the CSV originated from measurements or a validated CFD model.
"""
from __future__ import annotations

import csv
import math
from pathlib import Path
from collections.abc import Iterable

from air_distribution.adpi import ADPIError, OccupiedZonePoint


_REQUIRED_COLUMNS = (
    "point_id",
    "x_m",
    "y_m",
    "z_m",
    "local_temperature_c",
    "local_velocity_m_s",
    "occupied_zone",
)


def _number(row: dict[str, str], column: str, row_number: int) -> float:
    raw = row.get(column)
    if raw is None or not str(raw).strip():
        raise ADPIError(f"CSV row {row_number}: {column} is required")
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ADPIError(f"CSV row {row_number}: {column} must be numeric") from exc
    if not math.isfinite(value):
        raise ADPIError(f"CSV row {row_number}: {column} must be finite")
    return value


def read_adpi_samples_csv(
    path: str | Path,
    *,
    room_geometry: object,
) -> tuple[OccupiedZonePoint, ...]:
    """Read and validate occupied-zone points from a CSV file.

    Required columns:
      point_id,x_m,y_m,z_m,local_temperature_c,local_velocity_m_s,occupied_zone

    occupied_zone must be true/false. Only true rows enter the ADPI denominator.
    """
    if not getattr(room_geometry, "is_valid", False):
        raise ADPIError("a valid closed room geometry is required before importing ADPI samples")
    geometry_height = float(getattr(room_geometry, "height_m", 0.0))
    if not math.isfinite(geometry_height) or geometry_height <= 0:
        raise ADPIError("room geometry must have a finite positive height")

    source = Path(path)
    try:
        stream = source.open("r", encoding="utf-8-sig", newline="")
    except OSError as exc:
        raise ADPIError(f"cannot read ADPI CSV file: {exc}") from exc

    samples: list[OccupiedZonePoint] = []
    seen_ids: set[str] = set()
    with stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None:
            raise ADPIError("ADPI CSV is empty or has no header")
        missing = [column for column in _REQUIRED_COLUMNS if column not in reader.fieldnames]
        if missing:
            raise ADPIError("ADPI CSV is missing required columns: " + ", ".join(missing))

        for row_number, row in enumerate(reader, start=2):
            flag = str(row.get("occupied_zone") or "").strip().casefold()
            if flag not in {"true", "false", "1", "0", "yes", "no"}:
                raise ADPIError(
                    f"CSV row {row_number}: occupied_zone must be true/false, 1/0, or yes/no"
                )
            if flag in {"false", "0", "no"}:
                continue

            point_id = str(row.get("point_id") or "").strip()
            if not point_id:
                raise ADPIError(f"CSV row {row_number}: point_id is required")
            if point_id in seen_ids:
                raise ADPIError(f"CSV row {row_number}: duplicate point_id {point_id!r}")
            seen_ids.add(point_id)

            x = _number(row, "x_m", row_number)
            y = _number(row, "y_m", row_number)
            z = _number(row, "z_m", row_number)
            temperature = _number(row, "local_temperature_c", row_number)
            velocity = _number(row, "local_velocity_m_s", row_number)
            if z < 0 or z > geometry_height:
                raise ADPIError(
                    f"CSV row {row_number}: z_m lies outside the room height"
                )
            if not room_geometry.contains_point(x, y):
                raise ADPIError(
                    f"CSV row {row_number}: point ({x:g}, {y:g}) lies outside the room footprint"
                )
            if velocity < 0:
                raise ADPIError(f"CSV row {row_number}: local_velocity_m_s cannot be negative")

            samples.append(OccupiedZonePoint(
                point_id=point_id,
                x_m=x,
                y_m=y,
                z_m=z,
                local_temperature_c=temperature,
                local_velocity_m_s=velocity,
            ))

    if not samples:
        raise ADPIError("ADPI CSV contains no rows marked inside the occupied zone")
    return tuple(samples)


__all__ = ["read_adpi_samples_csv"]
