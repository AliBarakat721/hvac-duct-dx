"""Centralized catalog registry.

The registry is the single place that knows which catalogs exist, what
manufacturer and category each one covers, which version is current, where its
source came from, whether it is enabled, and which physical table prefix its
rows live under.

It is deliberately generic. Nothing here mentions Carrier, Miraco, or
Al-Andalosia: a catalog is described by data (a :class:`CatalogEntry`), and any
adapter can register one. That is what allows a fourth catalog to be added
without touching the selection engine.

Three stores are provided:

``InMemoryRegistryStore``
    For tests and for a process that rebuilds the registry from source each run.
``JsonRegistryStore``
    A portable manifest, useful for review and for shipping a known-good state.
``SqliteRegistryStore``
    Transactional storage in the application database, so an import and its
    registry entry commit or roll back together.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Protocol

from .errors import CatalogRegistryError, DuplicateCatalogError

REGISTRY_SCHEMA_VERSION = 1
REGISTRY_TABLE = "catalog_registry"
REGISTRY_HISTORY_TABLE = "catalog_registry_history"

#: Entry status values. ``imported`` means rows are present and validated.
STATUS_IMPORTED = "imported"
STATUS_FAILED = "failed"
STATUS_PENDING = "pending"
STATUS_DISABLED = "disabled"

#: Validation status values.
VALIDATION_VALID = "valid"
VALIDATION_WARNINGS = "warnings"
VALIDATION_INVALID = "invalid"
VALIDATION_UNVERIFIED = "unverified"


def utc_now() -> str:
    """Return an ISO-8601 UTC timestamp with a ``Z`` suffix."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class CatalogEntry:
    """Everything the application needs to know about one catalog."""

    catalog_id: str
    manufacturer: str
    name: str
    category: str
    version: str
    table_prefix: str
    adapter_id: str
    source_path: str = ""
    source_sha256: str = ""
    source_document: str = ""
    imported_at: str = ""
    importer_version: str = ""
    record_count: int = 0
    import_status: str = STATUS_PENDING
    validation_status: str = VALIDATION_UNVERIFIED
    enabled: bool = True
    metadata: Mapping[str, Any] = field(default_factory=dict)
    previous_version: str | None = None
    import_run_id: str | None = None

    def __post_init__(self) -> None:
        if not self.catalog_id or not self.catalog_id.strip():
            raise CatalogRegistryError("catalog_id must be a non-empty string")
        if self.table_prefix is None:
            raise CatalogRegistryError("table_prefix must be a string")
        # An empty prefix is legal and meaningful: it addresses the legacy,
        # unprefixed QDMT tables that predate the registry. Every catalog
        # imported through the engine gets its own non-empty prefix.
        if not self.adapter_id:
            raise CatalogRegistryError("adapter_id must be a non-empty string")

    @property
    def key(self) -> tuple[str, str]:
        """Uniqueness key: a catalog id may have several retained versions."""
        return (self.catalog_id, self.version)

    def as_dict(self) -> dict[str, Any]:
        return {
            "catalog_id": self.catalog_id,
            "manufacturer": self.manufacturer,
            "name": self.name,
            "category": self.category,
            "version": self.version,
            "table_prefix": self.table_prefix,
            "adapter_id": self.adapter_id,
            "source_path": self.source_path,
            "source_sha256": self.source_sha256,
            "source_document": self.source_document,
            "imported_at": self.imported_at,
            "importer_version": self.importer_version,
            "record_count": self.record_count,
            "import_status": self.import_status,
            "validation_status": self.validation_status,
            "enabled": self.enabled,
            "metadata": dict(self.metadata),
            "previous_version": self.previous_version,
            "import_run_id": self.import_run_id,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "CatalogEntry":
        return cls(
            catalog_id=payload["catalog_id"],
            manufacturer=payload.get("manufacturer", ""),
            name=payload.get("name", ""),
            category=payload.get("category", ""),
            version=str(payload.get("version", "1")),
            table_prefix=payload["table_prefix"],
            adapter_id=payload["adapter_id"],
            source_path=payload.get("source_path", ""),
            source_sha256=payload.get("source_sha256", ""),
            source_document=payload.get("source_document", ""),
            imported_at=payload.get("imported_at", ""),
            importer_version=payload.get("importer_version", ""),
            record_count=int(payload.get("record_count", 0) or 0),
            import_status=payload.get("import_status", STATUS_PENDING),
            validation_status=payload.get("validation_status", VALIDATION_UNVERIFIED),
            enabled=bool(payload.get("enabled", True)),
            metadata=dict(payload.get("metadata") or {}),
            previous_version=payload.get("previous_version"),
            import_run_id=payload.get("import_run_id"),
        )


class RegistryStore(Protocol):
    """Persistence contract for the registry."""

    def load(self) -> list[CatalogEntry]: ...

    def save(self, entries: Iterable[CatalogEntry]) -> None: ...


class InMemoryRegistryStore:
    """Non-persistent store; the default for tests."""

    def __init__(self, entries: Iterable[CatalogEntry] = ()):
        self._entries = list(entries)

    def load(self) -> list[CatalogEntry]:
        return list(self._entries)

    def save(self, entries: Iterable[CatalogEntry]) -> None:
        self._entries = list(entries)


class JsonRegistryStore:
    """JSON manifest store, written atomically."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def load(self) -> list[CatalogEntry]:
        if not self.path.exists():
            return []
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        entries = payload.get("catalogs", []) if isinstance(payload, dict) else payload
        return [CatalogEntry.from_dict(item) for item in entries]

    def save(self, entries: Iterable[CatalogEntry]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "registry_schema_version": REGISTRY_SCHEMA_VERSION,
            "written_at": utc_now(),
            "catalogs": [entry.as_dict() for entry in entries],
        }
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(self.path)


class SqliteRegistryStore:
    """Transactional registry storage inside the application database."""

    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection
        #: When false, callers own the transaction (used by the import engine so
        #: that catalog rows and the registry entry commit atomically).
        self.autocommit = True
        self.ensure_schema()

    def ensure_schema(self) -> None:
        self.connection.executescript(
            f"""
            CREATE TABLE IF NOT EXISTS {REGISTRY_TABLE} (
                catalog_id TEXT NOT NULL,
                version TEXT NOT NULL,
                manufacturer TEXT NOT NULL,
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                table_prefix TEXT NOT NULL,
                adapter_id TEXT NOT NULL,
                source_path TEXT,
                source_sha256 TEXT,
                source_document TEXT,
                imported_at TEXT,
                importer_version TEXT,
                record_count INTEGER DEFAULT 0,
                import_status TEXT,
                validation_status TEXT,
                enabled INTEGER DEFAULT 1,
                metadata_json TEXT,
                previous_version TEXT,
                import_run_id TEXT,
                PRIMARY KEY (catalog_id, version)
            );
            CREATE TABLE IF NOT EXISTS {REGISTRY_HISTORY_TABLE} (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                catalog_id TEXT NOT NULL,
                version TEXT NOT NULL,
                event TEXT NOT NULL,
                recorded_at TEXT NOT NULL,
                detail_json TEXT
            );
            """
        )

    def load(self) -> list[CatalogEntry]:
        rows = self.connection.execute(
            f"SELECT * FROM {REGISTRY_TABLE} ORDER BY catalog_id, version"
        ).fetchall()
        columns = [description[0] for description in self.connection.execute(
            f"SELECT * FROM {REGISTRY_TABLE} LIMIT 0"
        ).description]
        entries = []
        for row in rows:
            payload = dict(zip(columns, row))
            payload["metadata"] = json.loads(payload.pop("metadata_json") or "{}")
            payload["enabled"] = bool(payload["enabled"])
            entries.append(CatalogEntry.from_dict(payload))
        return entries

    def save(self, entries: Iterable[CatalogEntry]) -> None:
        entries = list(entries)
        self.connection.execute(f"DELETE FROM {REGISTRY_TABLE}")
        self.connection.executemany(
            f"""
            INSERT INTO {REGISTRY_TABLE} (
                catalog_id, version, manufacturer, name, category, table_prefix,
                adapter_id, source_path, source_sha256, source_document,
                imported_at, importer_version, record_count, import_status,
                validation_status, enabled, metadata_json, previous_version,
                import_run_id
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            [
                (
                    e.catalog_id, e.version, e.manufacturer, e.name, e.category,
                    e.table_prefix, e.adapter_id, e.source_path, e.source_sha256,
                    e.source_document, e.imported_at, e.importer_version,
                    e.record_count, e.import_status, e.validation_status,
                    int(e.enabled), json.dumps(dict(e.metadata), sort_keys=True),
                    e.previous_version, e.import_run_id,
                )
                for e in entries
            ],
        )

    def record_event(self, catalog_id: str, version: str, event: str,
                     detail: Mapping[str, Any] | None = None) -> None:
        self.connection.execute(
            f"INSERT INTO {REGISTRY_HISTORY_TABLE} "
            "(catalog_id, version, event, recorded_at, detail_json) VALUES (?,?,?,?,?)",
            (catalog_id, version, event, utc_now(),
             json.dumps(dict(detail or {}), sort_keys=True)),
        )


class CatalogRegistry:
    """In-memory view over a :class:`RegistryStore` with validation."""

    def __init__(self, store: RegistryStore | None = None):
        self.store: RegistryStore = store or InMemoryRegistryStore()
        self._entries: dict[tuple[str, str], CatalogEntry] = {
            entry.key: entry for entry in self.store.load()
        }

    # -- construction helpers -------------------------------------------
    @classmethod
    def from_json(cls, path: str | Path) -> "CatalogRegistry":
        return cls(JsonRegistryStore(path))

    @classmethod
    def from_sqlite(cls, connection: sqlite3.Connection) -> "CatalogRegistry":
        return cls(SqliteRegistryStore(connection))

    def _persist(self) -> None:
        self.store.save(self._entries.values())
        if isinstance(self.store, SqliteRegistryStore) and self.store.autocommit:
            self.store.connection.commit()

    def _event(self, entry: CatalogEntry, event: str,
               detail: Mapping[str, Any] | None = None) -> None:
        if isinstance(self.store, SqliteRegistryStore):
            self.store.record_event(entry.catalog_id, entry.version, event, detail)

    # -- registration ----------------------------------------------------
    def register(self, entry: CatalogEntry, *, replace_existing: bool = False) -> CatalogEntry:
        """Add a catalog entry.

        Raises :class:`DuplicateCatalogError` when the ``(catalog_id, version)``
        pair already exists and ``replace_existing`` is false. Replacing records
        the superseded entry in the registry history.
        """
        if entry.key in self._entries and not replace_existing:
            raise DuplicateCatalogError(
                f"catalog {entry.catalog_id!r} version {entry.version!r} "
                "is already registered"
            )
        previous = self._entries.get(entry.key)
        if previous is not None:
            entry = replace(entry, previous_version=previous.version)
            self._event(previous, "replaced", {"previous": previous.as_dict()})
        self._entries[entry.key] = entry
        self._event(entry, "registered", {"entry": entry.as_dict()})
        self._persist()
        return entry

    def unregister(self, catalog_id: str, version: str | None = None) -> None:
        """Remove one version, or every version when ``version`` is None."""
        keys = [key for key in self._entries if key[0] == catalog_id
                and (version is None or key[1] == version)]
        if not keys:
            raise CatalogRegistryError(
                f"catalog {catalog_id!r} version {version!r} is not registered"
            )
        for key in keys:
            entry = self._entries.pop(key)
            self._event(entry, "unregistered", {})
        self._persist()

    # -- lookup ----------------------------------------------------------
    def get(self, catalog_id: str, version: str | None = None) -> CatalogEntry:
        """Return one entry, defaulting to the newest version."""
        if version is not None:
            entry = self._entries.get((catalog_id, version))
            if entry is None:
                raise CatalogRegistryError(
                    f"catalog {catalog_id!r} version {version!r} is not registered"
                )
            return entry
        candidates = [e for (cid, _), e in self._entries.items() if cid == catalog_id]
        if not candidates:
            raise CatalogRegistryError(f"catalog {catalog_id!r} is not registered")
        return max(candidates, key=lambda e: _version_sort_key(e.version))

    def find_by_id(self, catalog_id: str, version: str | None = None) -> CatalogEntry | None:
        """Return an entry or ``None`` instead of raising."""
        try:
            return self.get(catalog_id, version)
        except CatalogRegistryError:
            return None

    def exists(self, catalog_id: str, version: str | None = None) -> bool:
        return self.find_by_id(catalog_id, version) is not None

    def list(
        self,
        *,
        manufacturer: str | None = None,
        category: str | None = None,
        enabled: bool | None = None,
        adapter_id: str | None = None,
        latest_only: bool = True,
    ) -> list[CatalogEntry]:
        """List entries with optional filters; newest version per id by default."""
        entries = list(self._entries.values())
        if manufacturer is not None:
            wanted = manufacturer.strip().lower()
            entries = [e for e in entries if e.manufacturer.strip().lower() == wanted]
        if category is not None:
            wanted = category.strip().lower()
            entries = [e for e in entries if e.category.strip().lower() == wanted]
        if enabled is not None:
            entries = [e for e in entries if e.enabled is enabled]
        if adapter_id is not None:
            entries = [e for e in entries if e.adapter_id == adapter_id]
        if latest_only:
            newest: dict[str, CatalogEntry] = {}
            for entry in entries:
                current = newest.get(entry.catalog_id)
                if current is None or _version_sort_key(entry.version) > _version_sort_key(
                    current.version
                ):
                    newest[entry.catalog_id] = entry
            entries = list(newest.values())
        return sorted(entries, key=lambda e: (e.manufacturer, e.catalog_id, e.version))

    def versions(self, catalog_id: str) -> list[CatalogEntry]:
        """All retained versions of one catalog, oldest first."""
        entries = [e for (cid, _), e in self._entries.items() if cid == catalog_id]
        return sorted(entries, key=lambda e: _version_sort_key(e.version))

    def manufacturers(self) -> list[str]:
        return sorted({e.manufacturer for e in self._entries.values() if e.manufacturer})

    def categories(self) -> list[str]:
        return sorted({e.category for e in self._entries.values() if e.category})

    # -- state transitions ----------------------------------------------
    def set_enabled(self, catalog_id: str, enabled: bool,
                    version: str | None = None) -> CatalogEntry:
        entry = self.get(catalog_id, version)
        updated = replace(entry, enabled=enabled)
        self._entries[updated.key] = updated
        self._event(updated, "enabled" if enabled else "disabled", {})
        self._persist()
        return updated

    def enable(self, catalog_id: str, version: str | None = None) -> CatalogEntry:
        return self.set_enabled(catalog_id, True, version)

    def disable(self, catalog_id: str, version: str | None = None) -> CatalogEntry:
        return self.set_enabled(catalog_id, False, version)

    def update_metadata(self, catalog_id: str, metadata: Mapping[str, Any],
                        version: str | None = None) -> CatalogEntry:
        entry = self.get(catalog_id, version)
        merged = dict(entry.metadata)
        merged.update(metadata)
        updated = replace(entry, metadata=merged)
        self._entries[updated.key] = updated
        self._event(updated, "metadata_updated", {"metadata": dict(metadata)})
        self._persist()
        return updated

    def update_status(self, catalog_id: str, *, import_status: str | None = None,
                      validation_status: str | None = None,
                      record_count: int | None = None,
                      version: str | None = None) -> CatalogEntry:
        entry = self.get(catalog_id, version)
        updated = replace(
            entry,
            import_status=import_status or entry.import_status,
            validation_status=validation_status or entry.validation_status,
            record_count=entry.record_count if record_count is None else record_count,
        )
        self._entries[updated.key] = updated
        self._persist()
        return updated

    # -- integration helpers --------------------------------------------
    def resolve_prefix(self, catalog_id: str, version: str | None = None) -> str:
        """Return the physical table prefix for a catalog.

        This is the stable interface the equipment selection layer uses so that
        it never has to know a manufacturer or a file name.
        """
        return self.get(catalog_id, version).table_prefix

    def enabled_catalogs(self) -> list[CatalogEntry]:
        return self.list(enabled=True)

    def as_dict(self) -> dict[str, Any]:
        return {
            "registry_schema_version": REGISTRY_SCHEMA_VERSION,
            "catalogs": [e.as_dict() for e in self.list(latest_only=False)],
        }


def _version_sort_key(version: str) -> tuple:
    """Sort versions numerically when possible, lexically otherwise."""
    parts = []
    for token in str(version).replace("-", ".").split("."):
        parts.append((0, int(token)) if token.isdigit() else (1, token))
    return tuple(parts)
