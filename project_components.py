"""Project-level equipment components shared by CAD, persistence, and views."""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping


@dataclass
class OutdoorUnitPlacement:
    """A project-coordinate outdoor unit, independent of any indoor room."""

    component_id: str
    x_m: float
    y_m: float
    rotation_deg: float = 0.0
    width_m: float = 1.008
    depth_m: float = 0.962
    height_m: float = 0.414
    connected_indoor_unit_ids: tuple[str, ...] = ()
    rotation_verified: bool = False

    def __post_init__(self) -> None:
        if not str(self.component_id).strip():
            raise ValueError("Outdoor unit component_id must be non-empty")
        for label, value in (("x_m", self.x_m), ("y_m", self.y_m),
                             ("rotation_deg", self.rotation_deg),
                             ("width_m", self.width_m), ("depth_m", self.depth_m),
                             ("height_m", self.height_m)):
            if not math.isfinite(float(value)):
                raise ValueError(f"Outdoor unit {label} must be finite")
        if self.width_m <= 0 or self.depth_m <= 0 or self.height_m <= 0:
            raise ValueError("Outdoor unit dimensions must be positive")
        if not isinstance(self.rotation_verified, bool):
            raise TypeError("Outdoor unit rotation_verified must be a bool")

    def to_dict(self) -> dict[str, Any]:
        return {
            "component_id": self.component_id,
            "x_m": float(self.x_m),
            "y_m": float(self.y_m),
            "rotation_deg": float(self.rotation_deg) % 360.0,
            "rotation_verified": self.rotation_verified,
            "width_m": float(self.width_m),
            "depth_m": float(self.depth_m),
            "height_m": float(self.height_m),
            "connected_indoor_unit_ids": list(self.connected_indoor_unit_ids),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "OutdoorUnitPlacement":
        return cls(
            component_id=str(data["component_id"]),
            x_m=float(data["x_m"]),
            y_m=float(data["y_m"]),
            rotation_deg=float(data.get("rotation_deg", 0.0)),
            width_m=float(data.get("width_m", 1.008)),
            depth_m=float(data.get("depth_m", 0.962)),
            height_m=float(data.get("height_m", 0.414)),
            connected_indoor_unit_ids=tuple(
                str(item) for item in data.get("connected_indoor_unit_ids", ())
            ),
            rotation_verified=data.get("rotation_verified", False),
        )


def normalize_project_components(
        data: Mapping[str, Any] | None,
        indoor_unit_ids: set[str] | None = None,
        *,
        validate_indoor_references: bool = False,
    ) -> dict[str, list[dict[str, Any]]]:
    """Validate and detach project-level component payloads."""
    source = data or {}
    raw = source.get("outdoor_units", [])
    if not isinstance(raw, list):
        raise ValueError("project_components.outdoor_units must be an array")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, Mapping):
            raise ValueError("Each outdoor unit must be an object")
        placement = OutdoorUnitPlacement.from_dict(item)
        if placement.component_id in seen:
            raise ValueError(f"Duplicate outdoor unit id {placement.component_id!r}")
        if validate_indoor_references:
            unknown = sorted(
                set(placement.connected_indoor_unit_ids)
                - set(indoor_unit_ids or ())
            )
            if unknown:
                raise ValueError(
                    f"Outdoor unit {placement.component_id!r} references "
                    f"unknown indoor unit id(s): {', '.join(unknown)}"
                )
        seen.add(placement.component_id)
        result.append(placement.to_dict())
    return {"outdoor_units": result}


__all__ = ["OutdoorUnitPlacement", "normalize_project_components"]
