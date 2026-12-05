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

        Scored as the fraction of the *file's* columns this adapter can
        interpret. Normalising by the file, rather than by the adapter's own
        alias list, keeps the comparison fair between a narrow vendor adapter
        and the broad generic adapter: a file whose headings are all canonical
        scores highly for the generic adapter even though the adapter owns many
        aliases the file does not use. Normalising by the alias list instead
        penalises breadth and lets a short vendor list outscore the generic
        adapter on any canonical file. Adapters with ambiguous headings may
        still override this to add a vendor-specific bonus.
        """
        available = {str(column).strip().lower() for column in columns}
        if not available or not self.column_aliases:
            return 0.0
        hits = 0
        for aliases in self.column_aliases.values():
            if any(alias.lower() in available for alias in aliases):
                hits += 1
        return hits / len(available)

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

        Three rules keep a brand-new manufacturer's catalog away from an
        unrelated vendor adapter:

        1. Coverage (``detect``) is the primary signal: how much of *this file*
           the adapter understands. A canonical file scores highly for the
           generic adapter and poorly for a narrow vendor adapter.
        2. Ties are broken by *exclusive* vocabulary -- headings that only one
           vendor adapter knows. Headings shared by two vendors (``System
           Model``) are not evidence for either.
        3. When a manufacturer hint is supplied and no adapter claims it, the
           file almost certainly belongs to a new vendor; the generic adapter is
           preferred whenever it can interpret at least half the columns.
        """
        columns = list(columns)
        available = {str(column).strip().lower() for column in columns}
        preferred = {
            adapter.adapter_id
            for adapter in (self.for_manufacturer(manufacturer) if manufacturer else [])
        }
        owners = self._alias_owners()

        scored: list[tuple[ManufacturerAdapter, float, int, int]] = []
        for adapter in self.all():
            score = adapter.detect(columns)
            if adapter.adapter_id in preferred:
                score = min(1.0, score + 0.05)
            exclusive = _exclusive_alias_hits(adapter, available, owners)
            specificity = _specific_alias_hits(adapter, available, self._generic_alias_set())
            scored.append((adapter, score, exclusive, specificity))

        scored = [quad for quad in scored if quad[1] >= minimum_confidence]
        if not scored:
            return None

        # Prefer the generic adapter when it explains the file at least as well
        # as any vendor adapter, or when no vendor adapter recognises a heading
        # the generic adapter does not already know. In both cases the file
        # carries no vendor fingerprint and belongs to a new manufacturer.
        generic = next((q for q in scored if q[0].adapter_id == "generic"), None)
        if generic is not None:
            best_vendor = max(
                (q[1] for q in scored if q[0].adapter_id != "generic"), default=0.0
            )
            vendor_fingerprint = any(
                (q[2] > 0 or q[3] > 0)
                for q in scored
                if q[0].adapter_id != "generic"
            )
            if generic[1] > best_vendor or not vendor_fingerprint:
                return generic[0], generic[1]

        scored.sort(key=lambda q: (-q[1], -q[2], -q[3], q[0].adapter_id))
        adapter, score, _, _ = scored[0]
        return adapter, score

    def _generic_alias_set(self) -> set[str]:
        """Every heading the generic adapter already understands."""
        generic = self._adapters.get("generic")
        if generic is None:
            return set()
        aliases: set[str] = set()
        for values in generic.column_aliases.values():
            aliases.update(str(alias).strip().lower() for alias in values)
        return aliases

    def _alias_owners(self) -> dict[str, set[str]]:
        """Map each heading to the vendor adapters that claim it."""
        owners: dict[str, set[str]] = {}
        for adapter in self.all():
            if adapter.adapter_id == "generic":
                continue
            for values in adapter.column_aliases.values():
                for alias in values:
                    owners.setdefault(str(alias).strip().lower(), set()).add(adapter.adapter_id)
        return owners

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


def _specific_alias_hits(
    adapter: ManufacturerAdapter,
    available: set[str],
    generic_aliases: set[str],
) -> int:
    """Count canonical fields matched through vocabulary generic does not know.

    Zero means the adapter has nothing to say about this file that the generic
    adapter could not already handle, so it has no claim to the file.
    """
    if adapter.adapter_id == "generic" or not generic_aliases:
        return 0
    hits = 0
    for aliases in adapter.column_aliases.values():
        if any(
            str(alias).strip().lower() in available
            and str(alias).strip().lower() not in generic_aliases
            for alias in aliases
        ):
            hits += 1
    return hits


def _exclusive_alias_hits(adapter, available: set[str], owners: dict[str, set[str]]) -> int:
    """Count headings in ``available`` that only this vendor adapter claims."""
    if adapter.adapter_id == "generic":
        return 0
    hits = 0
    for values in adapter.column_aliases.values():
        for alias in values:
            key = str(alias).strip().lower()
            if key in available and owners.get(key) == {adapter.adapter_id}:
                hits += 1
                break
    return hits
