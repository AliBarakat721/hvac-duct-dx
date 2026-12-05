"""Catalog registry tests: identity, versions, filters, persistence."""
from __future__ import annotations

import sqlite3

import pytest

from catalog.errors import CatalogRegistryError
from catalog.registry import (
    STATUS_IMPORTED,
    VALIDATION_VALID,
    CatalogEntry,
    CatalogRegistry,
    InMemoryRegistryStore,
    JsonRegistryStore,
    SqliteRegistryStore,
)


def _entry(catalog_id="aurora", version="1", **overrides):
    payload = {
        "catalog_id": catalog_id,
        "manufacturer": "Aurora",
        "name": "Aurora Ducted Split",
        "category": "duct_split",
        "version": version,
        "table_prefix": f"{catalog_id}_",
        "adapter_id": "generic",
        "source_sha256": "a" * 64,
        "record_count": 2,
        "import_status": STATUS_IMPORTED,
        "validation_status": VALIDATION_VALID,
    }
    payload.update(overrides)
    return CatalogEntry(**payload)


def test_register_and_get_round_trip():
    registry = CatalogRegistry()
    registry.register(_entry())
    assert registry.exists("aurora")
    assert registry.get("aurora").name == "Aurora Ducted Split"


def test_duplicate_registration_is_rejected_unless_explicitly_replacing():
    registry = CatalogRegistry()
    registry.register(_entry())
    with pytest.raises(CatalogRegistryError):
        registry.register(_entry())
    replaced = registry.register(_entry(name="Renamed"), replace_existing=True)
    assert replaced.name == "Renamed"


def test_versions_are_retained_and_latest_is_the_default():
    registry = CatalogRegistry()
    registry.register(_entry(version="1"))
    registry.register(_entry(version="2", record_count=3))
    registry.register(_entry(version="10", record_count=4))
    assert [entry.version for entry in registry.versions("aurora")] == ["1", "2", "10"]
    assert registry.get("aurora").version == "10"
    assert registry.get("aurora", "1").record_count == 2


def test_resolve_prefix_is_the_stable_selection_interface():
    registry = CatalogRegistry()
    registry.register(_entry(version="1", table_prefix="aurora_v1_"))
    registry.register(_entry(version="2", table_prefix="aurora_v2_"))
    assert registry.resolve_prefix("aurora") == "aurora_v2_"
    assert registry.resolve_prefix("aurora", "1") == "aurora_v1_"
    with pytest.raises(CatalogRegistryError):
        registry.resolve_prefix("missing")


def test_filters_are_independent_of_hardcoded_manufacturers():
    registry = CatalogRegistry()
    registry.register(_entry("aurora", manufacturer="Aurora", category="duct_split"))
    registry.register(_entry("zenith", manufacturer="Zenith", category="rooftop"))
    registry.register(_entry("zenith", version="2", manufacturer="Zenith",
                            category="rooftop"))
    assert {e.catalog_id for e in registry.list(manufacturer="Aurora")} == {"aurora"}
    assert {e.catalog_id for e in registry.list(category="rooftop")} == {"zenith"}
    assert {e.version for e in registry.list(category="rooftop", latest_only=False)} == {"1", "2"}
    assert {e.version for e in registry.list(category="rooftop", latest_only=True)} == {"2"}
    assert registry.manufacturers() == ["Aurora", "Zenith"]
    assert registry.categories() == ["duct_split", "rooftop"]


def test_disable_hides_a_catalog_from_selection_but_keeps_it_registered():
    registry = CatalogRegistry()
    registry.register(_entry())
    registry.disable("aurora")
    assert registry.get("aurora").enabled is False
    # Enablement is independent of import status: the rows are still there and
    # still imported, they are simply not offered to the selection engine.
    assert registry.get("aurora").import_status == STATUS_IMPORTED
    assert registry.enabled_catalogs() == []
    assert [e.catalog_id for e in registry.list(enabled=False)] == ["aurora"]
    registry.enable("aurora")
    assert [e.catalog_id for e in registry.enabled_catalogs()] == ["aurora"]


def test_update_metadata_and_status_do_not_lose_existing_fields():
    registry = CatalogRegistry()
    registry.register(_entry(metadata={"legacy": False}))
    registry.update_metadata("aurora", {"reviewed_by": "qa"})
    entry = registry.get("aurora")
    assert entry.metadata == {"legacy": False, "reviewed_by": "qa"}
    registry.update_status("aurora", validation_status="warnings")
    assert registry.get("aurora").validation_status == "warnings"
    assert registry.get("aurora").record_count == 2


def test_json_store_persists_across_instances(tmp_path):
    path = tmp_path / "registry.json"
    first = CatalogRegistry(JsonRegistryStore(path))
    first.register(_entry())
    second = CatalogRegistry.from_json(path)
    assert second.get("aurora").table_prefix == "aurora_"


def test_sqlite_store_persists_and_records_history(tmp_path):
    connection = sqlite3.connect(tmp_path / "catalog.sqlite")
    store = SqliteRegistryStore(connection)
    registry = CatalogRegistry(store)
    registry.register(_entry())
    registry.update_metadata("aurora", {"note": "reviewed"})
    reopened = CatalogRegistry.from_sqlite(connection)
    assert reopened.get("aurora").metadata["note"] == "reviewed"
    events = connection.execute(
        "SELECT event FROM catalog_registry_history ORDER BY id"
    ).fetchall()
    assert [row[0] for row in events] == ["registered", "metadata_updated"]


def test_in_memory_store_is_the_default_and_isolated():
    first = CatalogRegistry(InMemoryRegistryStore())
    second = CatalogRegistry()
    first.register(_entry())
    assert not second.exists("aurora")


def test_unregister_removes_only_the_requested_version():
    registry = CatalogRegistry()
    registry.register(_entry(version="1"))
    registry.register(_entry(version="2"))
    registry.unregister("aurora", "1")
    assert [e.version for e in registry.versions("aurora")] == ["2"]


def test_entry_requires_identity_and_prefix_but_allows_legacy_empty_prefix():
    with pytest.raises(CatalogRegistryError):
        _entry(catalog_id="")
    with pytest.raises(CatalogRegistryError):
        _entry(adapter_id="")
    legacy = _entry("qdmt", table_prefix="")
    assert legacy.table_prefix == ""
