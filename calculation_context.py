"""Explicit authorization context for project engineering calculations."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CalculationContext:
    """Project identity and room-registry authorization for a calculation."""

    mode: str
    room_registry: Any | None = None
    project_key: str | None = None

    def __post_init__(self) -> None:
        if self.mode not in {"canonical", "legacy"}:
            raise ValueError("calculation context mode must be canonical or legacy")
        if self.mode == "canonical":
            if self.room_registry is None or not getattr(self.room_registry, "has_rooms", False):
                raise ValueError("canonical calculation context requires a populated room registry")
        elif self.room_registry is not None or self.project_key is not None:
            raise ValueError("legacy calculation context cannot carry project registry state")

    @classmethod
    def canonical(cls, room_registry: Any, *, project_key: str | None = None) -> "CalculationContext":
        return cls("canonical", room_registry=room_registry, project_key=project_key)

    @classmethod
    def legacy(cls) -> "CalculationContext":
        return cls("legacy")

    @property
    def is_canonical(self) -> bool:
        return self.mode == "canonical"

    def require_ready(self, room_id: str, *, expected_system_id: str | None = None) -> None:
        if not self.is_canonical:
            return
        self.room_registry.require_ready_for_calculation(
            room_id,
            expected_system_id=expected_system_id,
            expected_project_key=self.project_key,
        )


__all__ = ["CalculationContext"]
