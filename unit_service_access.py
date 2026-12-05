"""Generic service-access metadata for indoor units (pure, no GUI).

Sides are relative to the unit itself, not to the plan view:

* ``front`` is the supply-air face; ``rear`` is the opposite face.
* ``left`` / ``right`` are as seen when facing the supply-air face.
* ``top`` / ``bottom`` are the ceiling-side and floor-side faces.
* ``multiple`` means more than one side is documented (the source text should
  say which).

A side is recorded only when the catalogue or installation manual states it.
Otherwise the side is ``None`` and the source field may hold a note such as
"Not specified in supplied catalog". Nothing here depends on a model name or
manufacturer.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

SERVICE_ACCESS_SIDES: tuple[str, ...] = (
    "left", "right", "front", "rear", "top", "bottom", "multiple")


@dataclass(frozen=True)
class ServiceAccess:
    side: str | None = None
    source: str | None = None

    @property
    def is_documented(self) -> bool:
        return self.side is not None


def parse_service_access(record: Mapping[str, object]) -> ServiceAccess:
    """Read ``service_access_side`` / ``service_access_source`` from a record.

    Missing keys, ``None``, blank text and ``"unspecified"`` all mean "not
    documented" and give ``side=None``. A documented side must come with a
    non-empty source, so an undocumented guess cannot be stored.
    """
    raw_side = record.get("service_access_side")
    side: str | None
    if raw_side is None or not str(raw_side).strip() \
            or str(raw_side).strip().lower() == "unspecified":
        side = None
    else:
        side = str(raw_side).strip().lower()
        if side not in SERVICE_ACCESS_SIDES:
            raise ValueError(
                f"Invalid service_access_side {raw_side!r}; expected one of "
                f"{', '.join(SERVICE_ACCESS_SIDES)} or None.")
    raw_source = record.get("service_access_source")
    source = str(raw_source).strip() if raw_source is not None else ""
    if side is not None and not source:
        raise ValueError(
            "service_access_side requires service_access_source: record the "
            "side only when the catalogue or manual states it.")
    return ServiceAccess(side, source or None)
