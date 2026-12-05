from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from catalog_import_history import (
    HISTORY_TABLE,
    LEGACY_SNAPSHOT_TABLE,
    SOURCES_TABLE,
    ImportHistoryError,
    catalog_table_fingerprint,
    copy_import_history,
    ensure_history_schema,
    latest_successful_import,
    record_import_event,
)
from catalog_provenance import (
    CatalogDefinition,
    CatalogSourceSpec,
    hash_catalog_sources,
)


def _definition_and_manifest(tmp_path: Path):
    source = tmp_path / "catalog.xlsx"
    source.write_bytes(b"catalog-source-v1")
    definition = CatalogDefinition(
        "qdmt", "Carrier / Miraco",
        (CatalogSourceSpec("qdmt", source),),
        ("equipment_model",),
        legacy_hash_key="qdmt_sha256",
    )
    return definition, hash_catalog_sources(definition, root=tmp_path)


def _db(connection: sqlite3.Connection):
    connection.execute(
        "CREATE TABLE equipment_model (id INTEGER PRIMARY KEY, model TEXT, value REAL)"
    )
    connection.executemany(
        "INSERT INTO equipment_model (id, model, value) VALUES (?, ?, ?)",
        [(2, "B", 2.5), (1, "A", 1.25)],
    )


def test_schema_is_additive_and_records_every_source_and_import_field(tmp_path):
    definition, manifest = _definition_and_manifest(tmp_path)
    connection = sqlite3.connect(":memory:")
    _db(connection)
    db_hash = catalog_table_fingerprint(connection, definition)

    import_id = record_import_event(
        connection, definition, manifest,
        import_status="SUCCESS", importer_version="test-importer",
        database_build_version="test-build", records_imported=2,
        validation_summary={"valid": True, "warnings": []},
        database_fingerprint=db_hash, imported_at_utc="2026-01-02T03:04:05+00:00",
    )

    record = latest_successful_import(connection, "qdmt")
    assert record is not None
    assert record["import_id"] == import_id
    assert record["manufacturer"] == "Carrier / Miraco"
    assert record["source_fingerprint"] == manifest.fingerprint
    assert record["importer_version"] == "test-importer"
    assert record["database_build_version"] == "test-build"
    assert record["records_imported"] == 2
    assert record["records_rejected"] == 0
    assert record["validation_summary"] == {"valid": True, "warnings": []}
    assert record["database_fingerprint"] == db_hash
    assert record["sources"] == [{
        "key": "qdmt", "path": "catalog.xlsx", "sha256": manifest.sources[0].sha256,
        "size_bytes": len(b"catalog-source-v1"), "required": 1,
        "status": "PRESENT", "error": None,
    }]
    # Existing metadata remains an independent legacy table; the history layer
    # does not create, replace, or rewrite it.
    assert connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (HISTORY_TABLE,)
    ).fetchone()
    assert connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (SOURCES_TABLE,)
    ).fetchone()


def test_success_event_is_idempotent_unless_duplicate_is_explicit(tmp_path):
    definition, manifest = _definition_and_manifest(tmp_path)
    connection = sqlite3.connect(":memory:")
    _db(connection)
    db_hash = catalog_table_fingerprint(connection, definition)
    args = dict(
        import_status="SUCCESS", importer_version="test-importer",
        database_build_version="test-build", records_imported=2,
        database_fingerprint=db_hash,
    )

    first = record_import_event(connection, definition, manifest, **args)
    repeated = record_import_event(connection, definition, manifest, **args)
    explicit = record_import_event(
        connection, definition, manifest, allow_duplicate_success=True, **args
    )

    assert first == repeated
    assert explicit != first
    assert connection.execute(
        f"SELECT COUNT(*) FROM {HISTORY_TABLE} WHERE import_status='SUCCESS'"
    ).fetchone()[0] == 2


def test_failed_import_event_is_recorded_but_never_returned_as_success(tmp_path):
    definition, manifest = _definition_and_manifest(tmp_path)
    connection = sqlite3.connect(":memory:")
    _db(connection)

    import_id = record_import_event(
        connection, definition, manifest,
        import_status="FAILED", importer_version="test-importer",
        database_build_version="test-build", records_imported=0,
        validation_summary={"phase": "load"}, error_message="synthetic failure",
    )

    assert import_id
    assert latest_successful_import(connection, "qdmt") is None
    event = connection.execute(
        f"SELECT import_status, error_message FROM {HISTORY_TABLE} WHERE import_id=?",
        (import_id,),
    ).fetchone()
    assert event == ("FAILED", "synthetic failure")


def test_table_fingerprint_is_independent_of_insert_order_and_detects_changes():
    definition = CatalogDefinition("qdmt", "Carrier", (), ("equipment_model",))
    left = sqlite3.connect(":memory:")
    right = sqlite3.connect(":memory:")
    _db(left)
    right.execute(
        "CREATE TABLE equipment_model (id INTEGER PRIMARY KEY, model TEXT, value REAL)"
    )
    right.executemany(
        "INSERT INTO equipment_model (id, model, value) VALUES (?, ?, ?)",
        [(1, "A", 1.25), (2, "B", 2.5)],
    )
    baseline = catalog_table_fingerprint(left, definition)
    assert catalog_table_fingerprint(right, definition) == baseline
    right.execute("UPDATE equipment_model SET value=2.6 WHERE id=2")
    assert catalog_table_fingerprint(right, definition) != baseline


def test_table_fingerprint_fails_if_a_required_table_is_missing():
    connection = sqlite3.connect(":memory:")
    definition = CatalogDefinition("qdmt", "Carrier", (), ("equipment_model",))
    with pytest.raises(ImportHistoryError, match="missing"):
        catalog_table_fingerprint(connection, definition)


def test_copy_history_preserves_events_into_staging_database(tmp_path):
    definition, manifest = _definition_and_manifest(tmp_path)
    old_path = tmp_path / "old.sqlite"
    with sqlite3.connect(old_path) as old:
        _db(old)
        old.execute("CREATE TABLE _metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        old.execute(
            "INSERT INTO _metadata (key, value) VALUES ('qdmt_sha256', ?)",
            ("historical-hash-must-survive",),
        )
        record_import_event(
            old, definition, manifest,
            import_status="SUCCESS", importer_version="test-importer",
            database_build_version="test-build", records_imported=2,
            database_fingerprint=catalog_table_fingerprint(old, definition),
        )
    with sqlite3.connect(":memory:") as staging:
        copied = copy_import_history(old_path, staging)
        assert copied == 1
        assert latest_successful_import(staging, "qdmt") is not None
        assert staging.execute(
            f"SELECT metadata_value FROM {LEGACY_SNAPSHOT_TABLE} "
            "WHERE metadata_key='qdmt_sha256'"
        ).fetchone()[0] == "historical-hash-must-survive"


def test_history_write_rolls_back_with_the_import_transaction(tmp_path):
    definition, manifest = _definition_and_manifest(tmp_path)
    connection = sqlite3.connect(":memory:")
    _db(connection)
    ensure_history_schema(connection)
    connection.commit()

    connection.execute("BEGIN")
    record_import_event(
        connection, definition, manifest,
        import_status="FAILED", importer_version="test-importer",
        database_build_version="test-build", records_imported=0,
        error_message="rollback test",
    )
    connection.rollback()

    assert connection.execute(f"SELECT COUNT(*) FROM {HISTORY_TABLE}").fetchone()[0] == 0
    assert connection.execute(f"SELECT COUNT(*) FROM {SOURCES_TABLE}").fetchone()[0] == 0
