"""Registry-driven catalog access for the equipment selection engine.

The selection engine already works against a table prefix. This module supplies
that prefix from the :class:`~catalog.registry.CatalogRegistry` instead of from
a hard-coded list, which is what lets a newly imported catalog be selected with
no change to :class:`~equipment_selection.engine.EquipmentSelectionEngine`.

The legacy :class:`~equipment_selection.models.CATALOGS` tuple is preserved for
backward compatibility; :class:`RegistryCatalogSource` produces the same
:class:`~equipment_selection.models.CatalogSpec` objects from live registry data
so the UI can migrate at its own pace.
"""
from __future__ import annotations

import sqlite3
from dataclasses import replace
from typing import Iterable

from catalog.registry import CatalogEntry, CatalogRegistry

from .engine import EquipmentSelectionEngine
from .models import CatalogSpec, EquipmentSelectionRequest, EquipmentSelectionResult
from .repository import EquipmentRepository

ALL_CATALOGS_LABEL = "All Catalogs"


class RegistryCatalogSource:
    """Turn registry entries into selection requests and repositories."""

    def __init__(self, registry: CatalogRegistry):
        self.registry = registry

    # -- discovery -------------------------------------------------------
    def entries(self, *, enabled_only: bool = True) -> list[CatalogEntry]:
        return self.registry.list(enabled=enabled_only)

    def catalog_specs(self, *, enabled_only: bool = True) -> tuple[CatalogSpec, ...]:
        """Catalog labels and prefixes, in the shape the UI already consumes."""
        specs = [CatalogSpec(ALL_CATALOGS_LABEL, None)]
        for entry in self.entries(enabled_only=enabled_only):
            specs.append(CatalogSpec(entry.name, entry.table_prefix))
        return tuple(specs)

    def entry_for_label(self, label: str) -> CatalogEntry | None:
        for entry in self.registry.list():
            if entry.name == label:
                return entry
        return None

    def entry_for_prefix(self, prefix: str | None) -> CatalogEntry | None:
        if prefix is None:
            return None
        for entry in self.registry.list():
            if entry.table_prefix == prefix:
                return entry
        return None

    def catalog_id_for_label(self, label: str) -> str | None:
        entry = self.entry_for_label(label)
        return entry.catalog_id if entry else None

    # -- selection -------------------------------------------------------
    def request_for(
        self,
        catalog_id: str,
        *,
        version: str | None = None,
        **request_kwargs,
    ) -> EquipmentSelectionRequest:
        """Build a selection request for a registered catalog."""
        entry = self.registry.get(catalog_id, version)
        return EquipmentSelectionRequest(
            catalog_label=entry.name,
            catalog_prefix=entry.table_prefix,
            **request_kwargs,
        )

    def repository(
        self, connection: sqlite3.Connection, catalog_id: str, *,
        version: str | None = None,
    ) -> EquipmentRepository:
        """Return a repository bound to a registered catalog's tables."""
        self.registry.resolve_prefix(catalog_id, version)  # raises if unknown
        return EquipmentRepository(connection)

    def engine(
        self, connection: sqlite3.Connection, catalog_id: str, *,
        version: str | None = None,
    ) -> EquipmentSelectionEngine:
        return EquipmentSelectionEngine(self.repository(connection, catalog_id, version=version))

    def select(
        self,
        connection: sqlite3.Connection,
        catalog_id: str,
        *,
        version: str | None = None,
        **request_kwargs,
    ) -> list[EquipmentSelectionResult]:
        """Select equipment from a registered catalog by id."""
        entry = self.registry.get(catalog_id, version)
        if not entry.enabled:
            raise ValueError(f"catalog {catalog_id!r} is disabled")
        request = self.request_for(catalog_id, version=version, **request_kwargs)
        results = self.engine(connection, catalog_id, version=version).select(request)
        # Provenance travels with the result, so a saved project keeps the
        # catalog identity and version the selection was made against.
        return self.annotate_results(results, catalog_id, version=version)

    # -- provenance retention -------------------------------------------
    def annotate_results(
        self,
        results: Iterable[EquipmentSelectionResult],
        catalog_id: str,
        *,
        version: str | None = None,
    ) -> list[EquipmentSelectionResult]:
        """Attach catalog identity and version to selection results.

        A project that saved a selection keeps the catalog version it was made
        against, even after a newer version is imported. This is how a catalog
        update avoids silently invalidating existing project selections.
        """
        entry = self.registry.get(catalog_id, version)
        annotated = []
        for result in results:
            source = dict(result.source)
            source["catalog_id"] = entry.catalog_id
            source["catalog_version"] = entry.version
            source["catalog_sha256"] = entry.source_sha256
            source["catalog_name"] = entry.name
            source["manufacturer"] = entry.manufacturer
            annotated.append(replace(result, source=source, manufacturer=entry.manufacturer))
        return annotated


def catalog_specs_from_registry(registry: CatalogRegistry) -> tuple[CatalogSpec, ...]:
    """Module-level convenience wrapper."""
    return RegistryCatalogSource(registry).catalog_specs()
