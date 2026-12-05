"""Manufacturer adapter interface and adapter discovery.

An adapter is the *only* place manufacturer-specific knowledge lives: which
column headings a vendor uses, how a vendor spells a model number, which
category its product belongs to, and any extra validation the vendor's data
needs.

The import engine and the registry know nothing about manufacturers. They ask
the :class:`AdapterRegistry` for the best adapter for a given set of columns,
then call the adapter's methods through this interface. Adding a manufacturer
therefore means adding a module and registering it -- not editing the selection
engine.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from ..errors import CatalogRegistryError
from ..schema import CanonicalEquipment, ValidationIssue


@dataclass(frozen=True)
class AdapterContext:
    """Ambient information an adapter needs while building a record."""

    catalog_id: str
    catalog_name: str
    catalog_version: str
    source_document: str
    default_manufacturer: str | None = None
    default_category: str | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)


class ManufacturerAdapter(ABC):
    """Contract every manufacturer adapter implements."""
    #: Stable identifier used in registry entries and provenance.
    adapter_id: str = ""
    #: Human-readable manufacturer name.
    manufacturer: str = ""
    #: Equipment categories this adapter can produce.
    categories: tuple[str, ...] = ()
    #: Canonical field -> candidate source column headings (lower-case).
    column_aliases: Mapping[str, Sequence[str]] = {}
    #: Canonical fields this adapter is able to populate at all.
    supported_fields: tuple[str, ...] = ()

    # -- discovery -------------------------------------------------------
    def detect(self, columns: Iterable[str]) -> float:
        """Return a 0..1 confidence that these columns belong to this adapter.

        The default implementation scores the fraction of this adapter's
        aliases that are present, which is enough for well-formed vendor
        exports. Adapters with ambiguous headings should override it.
        """
        available = {str(column).strip().lower() for column in columns}
        if not available or not self.column_aliases:
            return 0.0
        hits = 0
        for aliases in self.column_aliases.values():
            if any(alias.lower() in available for alias in aliases):
                hits += 1
        return hits / len(self.column_aliases)

    # -- mapping ---------------------------------------------------------
    def default_mapping(self, columns: Iterable[str]) -> dict[str, str]:
        """Map canonical field names to the actual column headings present."""
        available = {str(column).strip().lower(): str(column) for column in columns}
        mapping: dict[str, str] = {}
        for canonical, aliases in self.column_aliases.items():
            for alias in aliases:
                actual = available.get(alias.lower())
                if actual is not None:
                    mapping[canonical] = actual
                    break
        return mapping

    # -- record construction --------------------------------------------
    @abstractmethod
    def build_record(
        self,
        row: Mapping[str, Any],
        mapping: Mapping[str, str],
        context: AdapterContext,
        *,
        row_number: int | None = None,
    ) -> CanonicalEquipment:
        """Turn one source row into a canonical record."""

    # -- validation ------------------------------------------------------
    def validate(self, record: CanonicalEquipment) -> list[ValidationIssue]:
        """Adapter-specific validation, applied after schema validation."""
        return []

    # -- provenance / documentation --------------------------------------
    def describe(self) -> dict[str, Any]:
        return {
            "adapter_id": self.adapter_id,
            "manufacturer": self.manufacturer,
            "categories": list(self.categories),
            "supported_fields": list(self.supported_fields),
        }


class AdapterRegistry:
    """Discoverable collection of manufacturer adapters."""

    def __init__(self, adapters: Iterable[ManufacturerAdapter] = ()):
        self._adapters: dict[str, ManufacturerAdapter] = {}
        for adapter in adapters:
            self.register(adapter)

    def register(self, adapter: ManufacturerAdapter, *, replace_existing: bool = False) -> None:
        if not adapter.adapter_id:
            raise CatalogRegistryError("adapter_id must be set on every adapter")
        if adapter.adapter_id in self._adapters and not replace_existing:
            raise CatalogRegistryError(
                f"adapter {adapter.adapter_id!r} is already registered"
            )
        self._adapters[adapter.adapter_id] = adapter

    def get(self, adapter_id: str) -> ManufacturerAdapter:
        try:
            return self._adapters[adapter_id]
        except KeyError as exc:
            raise CatalogRegistryError(f"unknown adapter {adapter_id!r}") from exc

    def find(self, adapter_id: str) -> ManufacturerAdapter | None:
        return self._adapters.get(adapter_id)

    def all(self) -> list[ManufacturerAdapter]:
        return sorted(self._adapters.values(), key=lambda a: a.adapter_id)

    def for_manufacturer(self, manufacturer: str) -> list[ManufacturerAdapter]:
        wanted = manufacturer.strip().lower()
        return [a for a in self.all() if a.manufacturer.strip().lower() == wanted]

    def discover(
        self,
        columns: Iterable[str],
        *,
        manufacturer: str | None = None,
        minimum_confidence: float = 0.2,
    ) -> tuple[ManufacturerAdapter, float] | None:
        """Return the highest-scoring adapter for these columns, or ``None``.

        ``manufacturer`` is a *hint*, not a filter. An adapter that claims the
        named manufacturer receives a small bonus, but every adapter remains a
        candidate. Otherwise a brand-new manufacturer -- whose name no adapter
        knows yet -- could never be imported, and a mislabelled file would fail
        for no engineering reason.
        """
        columns = list(columns)
        preferred = {
            adapter.adapter_id
            for adapter in (self.for_manufacturer(manufacturer) if manufacturer else [])
        }
        scored = []
        for adapter in self.all():
            score = adapter.detect(columns)
            if adapter.adapter_id in preferred:
                score = min(1.0, score + 0.05)
            scored.append((adapter, score))
        scored = [pair for pair in scored if pair[1] >= minimum_confidence]
        if not scored:
            return None
        scored.sort(key=lambda pair: (pair[1], pair[0].adapter_id), reverse=True)
        return scored[0]

    def score_all(self, columns: Iterable[str]) -> list[tuple[str, float]]:
        columns = list(columns)
        return sorted(
            ((adapter.adapter_id, adapter.detect(columns)) for adapter in self.all()),
            key=lambda pair: pair[1],
            reverse=True,
        )

    def describe(self) -> list[dict[str, Any]]:
        return [adapter.describe() for adapter in self.all()]


def mapped(row: Mapping[str, Any], mapping: Mapping[str, str], name: str,
           default: Any = None) -> Any:
    """Return the source cell mapped to ``name``, treating blanks as absent."""
    column = mapping.get(name)
    if column is None:
        return default
    value = row.get(column)
    if value is None:
        return default
    if isinstance(value, str) and not value.strip():
        return default
    return value


def derive_equipment_id(prefix: str, model: Any, row_number: int | None) -> str:
    """Build a stable, catalog-scoped equipment id from a model designation."""
    text = str(model).strip() if model is not None else ""
    if text:
        return f"{prefix}:{text}"
    return f"{prefix}:row-{row_number if row_number is not None else 'unknown'}"
