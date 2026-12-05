"""SQLite persistence for catalog import provenance and history.

The schema is additive: legacy ``_metadata`` keys remain untouched. Importers
write into a staging database and record their event before the atomic replace;
failed imports may append a FAILED event to the existing database without
replacing any catalog tables.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from catalog_provenance import CatalogDefinition, SourceManifest

HISTORY_TABLE = "catalog_import_history"
SOURCES_TABLE = "catalog_import_sources"
LEGACY_SNAPSHOT_TABLE = "catalog_legacy_metadata"
HISTORY_SCHEMA_VERSION = 1


class ImportHistoryError(RuntimeError):
    """Raised when the import-history schema or repository cannot be used."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_history_schema(connection: sqlite3.Connection) -> None:
    """Create the additive, versioned import-history tables if absent."""
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {HISTORY_TABLE} (
            import_id TEXT PRIMARY KEY,
            catalog_id TEXT NOT NULL,
            manufacturer TEXT NOT NULL,
            source_fingerprint TEXT NOT NULL,
            imported_at_utc TEXT NOT NULL,
            importer_version TEXT NOT NULL,
            database_build_version TEXT NOT NULL,
            import_status TEXT NOT NULL CHECK (import_status IN ('SUCCESS', 'FAILED')),
            records_imported INTEGER NOT NULL CHECK (records_imported >= 0),
            records_rejected INTEGER NOT NULL CHECK (records_rejected >= 0),
            validation_summary_json TEXT NOT NULL,
            database_fingerprint TEXT,
            error_message TEXT,
            schema_version INTEGER NOT NULL DEFAULT {HISTORY_SCHEMA_VERSION}
        )
        """
    )
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {SOURCES_TABLE} (
            import_id TEXT NOT NULL,
            source_key TEXT NOT NULL,
            source_path TEXT NOT NULL,
            source_sha256 TEXT,
            source_size_bytes INTEGER,
            required INTEGER NOT NULL CHECK (required IN (0, 1)),
            source_status TEXT NOT NULL CHECK (
                source_status IN ('PRESENT', 'MISSING', 'INACCESSIBLE')
            ),
            source_error TEXT,
            PRIMARY KEY (import_id, source_key),
            FOREIGN KEY (import_id) REFERENCES {HISTORY_TABLE}(import_id)
                ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        f"CREATE INDEX IF NOT EXISTS idx_catalog_import_latest "
        f"ON {HISTORY_TABLE}(catalog_id, import_status, imported_at_utc)"
    )
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {LEGACY_SNAPSHOT_TABLE} (
            snapshot_id TEXT NOT NULL,
            source_database TEXT NOT NULL,
            captured_at_utc TEXT NOT NULL,
            metadata_key TEXT NOT NULL,
            metadata_value TEXT NOT NULL,
            PRIMARY KEY (snapshot_id, metadata_key)
        )
        """
    )


def _typed_value(value: Any) -> dict[str, Any]:
    """Encode SQLite values without conflating types or platform float formats."""
    if value is None:
        return {"type": "null"}
    if isinstance(value, bytes):
        return {"type": "blob", "value": value.hex()}
    if isinstance(value, bool):
        return {"type": "integer", "value": int(value)}
    if isinstance(value, int):
        return {"type": "integer", "value": value}
    if isinstance(value, float):
        return {"type": "real", "value": value.hex()}
    return {"type": "text", "value": str(value)}


def _quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def catalog_table_fingerprint(
    connection: sqlite3.Connection,
    definition: CatalogDefinition,
) -> str:
    """Hash the current contents and schemas of a catalog's operational tables."""
    digest = hashlib.sha256()
    for table_name in sorted(definition.table_names):
        table_literal = table_name.replace("'", "''")
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,),
        ).fetchone()
        if exists is None:
            raise ImportHistoryError(f"Required catalog table is missing: {table_name}")
        columns = [
            str(row[1]) for row in connection.execute(
                f"PRAGMA table_info({_quote_identifier(table_name)})"
            )
        ]
        if not columns:
            raise ImportHistoryError(f"Catalog table has no columns: {table_name}")
        header = json.dumps(
            {"table": table_name, "columns": columns},
            ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")
        digest.update(len(header).to_bytes(8, "big"))
        digest.update(header)
        ordered = ", ".join(_quote_identifier(column) for column in columns)
        cursor = connection.execute(
            f"SELECT {ordered} FROM {_quote_identifier(table_name)} "
            f"ORDER BY {ordered}"
        )
        row_count = 0
        for row in cursor:
            encoded = json.dumps(
                [_typed_value(value) for value in row],
                ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            ).encode("utf-8")
            digest.update(len(encoded).to_bytes(8, "big"))
            digest.update(encoded)
            row_count += 1
        digest.update(row_count.to_bytes(8, "big"))
        # Include the table name boundary even when a catalog table is empty.
        digest.update(table_literal.encode("utf-8"))
    return digest.hexdigest()


def record_import_event(
    connection: sqlite3.Connection,
    definition: CatalogDefinition,
    manifest: SourceManifest,
    *,
    import_status: str,
    importer_version: str,
    database_build_version: str,
    records_imported: int,
    records_rejected: int = 0,
    validation_summary: Mapping[str, Any] | None = None,
    database_fingerprint: str | None = None,
    error_message: str | None = None,
    imported_at_utc: str | None = None,
    allow_duplicate_success: bool = False,
) -> str:
    """Append one success/failure event and its individual source evidence.

    A repeated successful event with identical catalog, source, and database
    fingerprints is idempotent unless ``allow_duplicate_success`` is explicit.
    Failed events are always retained so a failed import is never represented
    as a successful one.
    """
    status = str(import_status).upper()
    if status not in {"SUCCESS", "FAILED"}:
        raise ValueError("import_status must be SUCCESS or FAILED")
    if manifest.catalog_id != definition.catalog_id:
        raise ValueError("manifest and catalog definition IDs differ")
    if records_imported < 0 or records_rejected < 0:
        raise ValueError("record counts must be non-negative")
    if status == "SUCCESS" and manifest.fingerprint is None:
        raise ValueError("cannot record SUCCESS without a complete source fingerprint")
    if status == "SUCCESS" and database_fingerprint is None:
        raise ValueError("cannot record SUCCESS without a database fingerprint")

    ensure_history_schema(connection)
    if status == "SUCCESS" and not allow_duplicate_success:
        row = connection.execute(
            f"""SELECT import_id FROM {HISTORY_TABLE}
                WHERE catalog_id=? AND source_fingerprint=?
                  AND database_fingerprint=? AND import_status='SUCCESS'
                ORDER BY imported_at_utc DESC, rowid DESC LIMIT 1""",
            (definition.catalog_id, manifest.fingerprint, database_fingerprint),
        ).fetchone()
        if row:
            return str(row[0])

    import_id = uuid.uuid4().hex
    summary_json = json.dumps(
        dict(validation_summary or {}),
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    )
    connection.execute(
        f"""INSERT INTO {HISTORY_TABLE} (
            import_id, catalog_id, manufacturer, source_fingerprint,
            imported_at_utc, importer_version, database_build_version,
            import_status, records_imported, records_rejected,
            validation_summary_json, database_fingerprint, error_message,
            schema_version
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            import_id, definition.catalog_id, definition.manufacturer,
            manifest.fingerprint or "", imported_at_utc or utc_now(),
            importer_version, database_build_version, status,
            int(records_imported), int(records_rejected), summary_json,
            database_fingerprint, error_message, HISTORY_SCHEMA_VERSION,
        ),
    )
    connection.executemany(
        f"""INSERT INTO {SOURCES_TABLE} (
            import_id, source_key, source_path, source_sha256,
            source_size_bytes, required, source_status, source_error
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            (
                import_id, source.key, source.path, source.sha256,
                source.size_bytes, int(source.required), source.status,
                source.error,
            )
            for source in manifest.sources
        ],
    )
    return import_id


def latest_successful_import(
    connection: sqlite3.Connection,
    catalog_id: str,
) -> dict[str, Any] | None:
    """Return the most recent successful provenance record and source rows."""
    if not table_exists(connection, HISTORY_TABLE):
        return None
    row = connection.execute(
        f"""SELECT import_id, catalog_id, manufacturer, source_fingerprint,
                   imported_at_utc, importer_version, database_build_version,
                   records_imported, records_rejected, validation_summary_json,
                   database_fingerprint
            FROM {HISTORY_TABLE}
            WHERE catalog_id=? AND import_status='SUCCESS'
            ORDER BY imported_at_utc DESC, rowid DESC LIMIT 1""",
        (catalog_id,),
    ).fetchone()
    if row is None:
        return None
    columns = (
        "import_id", "catalog_id", "manufacturer", "source_fingerprint",
        "imported_at_utc", "importer_version", "database_build_version",
        "records_imported", "records_rejected", "validation_summary_json",
        "database_fingerprint",
    )
    record = dict(zip(columns, row, strict=True))
    record["validation_summary"] = json.loads(record.pop("validation_summary_json"))
    if table_exists(connection, SOURCES_TABLE):
        source_rows = connection.execute(
            f"""SELECT source_key, source_path, source_sha256, source_size_bytes,
                       required, source_status, source_error
                FROM {SOURCES_TABLE} WHERE import_id=? ORDER BY source_key""",
            (record["import_id"],),
        ).fetchall()
        record["sources"] = [
            dict(zip((
                "key", "path", "sha256", "size_bytes", "required", "status", "error",
            ), source_row, strict=True))
            for source_row in source_rows
        ]
    else:
        record["sources"] = []
    return record


def table_exists(connection: sqlite3.Connection, table_name: str) -> bool:
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone() is not None


def copy_import_history(source_database: Path, destination: sqlite3.Connection) -> int:
    """Copy existing provenance history into a fresh staging DB, if present."""
    source_database = Path(source_database)
    if not source_database.is_file():
        ensure_history_schema(destination)
        return 0
    uri = f"file:{source_database.resolve().as_posix()}?mode=ro"
    try:
        source = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as exc:
        raise ImportHistoryError(f"Could not read previous import history: {exc}") from exc
    try:
        if not table_exists(source, HISTORY_TABLE):
            ensure_history_schema(destination)
            history_rows = []
            source_rows = []
        else:
            if not table_exists(source, SOURCES_TABLE):
                raise ImportHistoryError("History table exists but source-evidence table is missing")
            ensure_history_schema(destination)
            history_columns = [row[1] for row in source.execute(
                f"PRAGMA table_info({_quote_identifier(HISTORY_TABLE)})")]
            source_columns = [row[1] for row in source.execute(
                f"PRAGMA table_info({_quote_identifier(SOURCES_TABLE)})")]
            history_rows = source.execute(
                f"SELECT {', '.join(_quote_identifier(c) for c in history_columns)} "
                f"FROM {_quote_identifier(HISTORY_TABLE)}"
            ).fetchall()
            source_rows = source.execute(
                f"SELECT {', '.join(_quote_identifier(c) for c in source_columns)} "
                f"FROM {_quote_identifier(SOURCES_TABLE)}"
            ).fetchall()
        if history_rows:
            destination.executemany(
                f"INSERT INTO {_quote_identifier(HISTORY_TABLE)} "
                f"({', '.join(_quote_identifier(c) for c in history_columns)}) "
                f"VALUES ({', '.join('?' for _ in history_columns)})",
                history_rows,
            )
            destination.executemany(
                f"INSERT INTO {_quote_identifier(SOURCES_TABLE)} "
                f"({', '.join(_quote_identifier(c) for c in source_columns)}) "
                f"VALUES ({', '.join('?' for _ in source_columns)})",
                source_rows,
            )
        if table_exists(source, LEGACY_SNAPSHOT_TABLE):
            snapshot_columns = [row[1] for row in source.execute(
                f"PRAGMA table_info({_quote_identifier(LEGACY_SNAPSHOT_TABLE)})")]
            snapshots = source.execute(
                f"SELECT {', '.join(_quote_identifier(c) for c in snapshot_columns)} "
                f"FROM {_quote_identifier(LEGACY_SNAPSHOT_TABLE)}"
            ).fetchall()
            if snapshots:
                destination.executemany(
                    f"INSERT INTO {_quote_identifier(LEGACY_SNAPSHOT_TABLE)} "
                    f"({', '.join(_quote_identifier(c) for c in snapshot_columns)}) "
                    f"VALUES ({', '.join('?' for _ in snapshot_columns)})",
                    snapshots,
                )
        if table_exists(source, "_metadata"):
            legacy_rows = source.execute("SELECT key, value FROM _metadata ORDER BY key").fetchall()
            if legacy_rows:
                snapshot_id = uuid.uuid4().hex
                captured_at = utc_now()
                destination.executemany(
                    f"""INSERT INTO {LEGACY_SNAPSHOT_TABLE} (
                        snapshot_id, source_database, captured_at_utc,
                        metadata_key, metadata_value
                    ) VALUES (?, ?, ?, ?, ?)""",
                    [
                        (snapshot_id, str(source_database), captured_at, str(key), str(value))
                        for key, value in legacy_rows
                    ],
                )
        return len(history_rows)
    except sqlite3.Error as exc:
        raise ImportHistoryError(f"Could not copy previous import history: {exc}") from exc
    finally:
        source.close()
