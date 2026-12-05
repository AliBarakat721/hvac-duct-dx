from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

from catalog_import_history import (
    catalog_table_fingerprint,
    ensure_history_schema,
    record_import_event,
)
from catalog_provenance import (
    CatalogDefinition,
    CatalogSourceSpec,
    hash_catalog_sources,
)
from catalog_verification import (
    VerificationStatus,
    format_status_line,
    format_status_summary,
    format_status_tooltip,
    verify_all_catalogs,
    verify_catalog,
)


def _source(path: Path, payload: bytes = b"source-v1") -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return hashlib.sha256(payload).hexdigest()


def _db(path: Path, *, metadata: dict[str, str] | None = None):
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE equipment_model (id INTEGER PRIMARY KEY, system_model TEXT)"
        )
        connection.execute("INSERT INTO equipment_model VALUES (1, 'MODEL-A')")
        connection.execute("CREATE TABLE miraco_equipment_model (id INTEGER PRIMARY KEY, model TEXT)")
        connection.execute("INSERT INTO miraco_equipment_model VALUES (1, 'MIRACO-A')")
        connection.execute("CREATE TABLE rooftop_equipment_model (id INTEGER PRIMARY KEY, model TEXT)")
        connection.execute("INSERT INTO rooftop_equipment_model VALUES (1, 'RT-A')")
        connection.execute("CREATE TABLE _metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        connection.executemany(
            "INSERT INTO _metadata (key, value) VALUES (?, ?)",
            (metadata or {}).items(),
        )


def _qdmt(path: Path, *, override: Path | None = None):
    return CatalogDefinition(
        "qdmt", "Carrier / Miraco",
        (CatalogSourceSpec("qdmt_workbook", path),
         CatalogSourceSpec("manual_unit_overrides", override or path.with_name("overrides.json"), False)),
        ("equipment_model",), "qdmt_sha256",
    )


def _miraco(path: Path):
    return CatalogDefinition(
        "miraco", "Carrier / Miraco",
        (CatalogSourceSpec("miraco_workbook", path),),
        ("miraco_equipment_model",), "miraco_sha256", "miraco_loaded",
    )


def _rooftop(paths: tuple[Path, Path, Path]):
    return CatalogDefinition(
        "rooftop", "Carrier",
        tuple(CatalogSourceSpec(key, path) for key, path in zip(
            ("50tff", "50tj", "50tjs"), paths, strict=True)),
        ("rooftop_equipment_model",), None, "rooftop_loaded",
    )


def test_legacy_qdmt_mismatch_preserves_hash_and_reports_source_changed(tmp_path):
    source = tmp_path / "qdmt.xlsx"
    current_hash = _source(source)
    old_hash = "f" * 64
    db = tmp_path / "hvac.sqlite"
    _db(db, metadata={"qdmt_sha256": old_hash})
    definition = _qdmt(source)
    with sqlite3.connect(db) as connection:
        result = verify_catalog(connection, definition, hash_catalog_sources(definition, root=tmp_path))
        assert connection.execute(
            "SELECT value FROM _metadata WHERE key='qdmt_sha256'"
        ).fetchone()[0] == old_hash

    assert result.status is VerificationStatus.SOURCE_CHANGED
    assert result.recorded_source_fingerprint == old_hash
    assert result.current_source_fingerprint is not None
    assert result.sources[0]["sha256"] == current_hash
    assert any("not verified" in detail for detail in (result.message, *result.details))


def test_legacy_miraco_hash_match_is_match_with_limited_evidence(tmp_path):
    source = tmp_path / "miraco.xlsx"
    current_hash = _source(source)
    db = tmp_path / "hvac.sqlite"
    _db(db, metadata={"miraco_sha256": current_hash, "miraco_loaded": "1"})
    definition = _miraco(source)

    with sqlite3.connect(db) as connection:
        result = verify_catalog(connection, definition, hash_catalog_sources(definition, root=tmp_path))

    assert result.status is VerificationStatus.MATCH
    assert result.evidence == "legacy_sha256"
    assert "no import-history" in result.message


def test_rooftop_loaded_flag_without_hash_is_unknown_not_match(tmp_path):
    paths = tuple(tmp_path / f"{name}.xlsx" for name in ("50TFF", "50TJ", "50TJS"))
    for path in paths:
        _source(path)
    db = tmp_path / "hvac.sqlite"
    _db(db, metadata={"rooftop_loaded": "1"})
    definition = _rooftop(paths)

    with sqlite3.connect(db) as connection:
        result = verify_catalog(connection, definition, hash_catalog_sources(definition, root=tmp_path))

    assert result.status is VerificationStatus.DATABASE_PROVENANCE_MISSING
    assert result.evidence == "legacy_loaded_flag"
    assert "no source fingerprint" in result.details[0]


def test_successful_rooftop_import_tracks_each_source_and_aggregate(tmp_path):
    paths = tuple(tmp_path / f"{name}.xlsx" for name in ("50TFF", "50TJ", "50TJS"))
    for path in paths:
        _source(path)
    definition = _rooftop(paths)
    manifest = hash_catalog_sources(definition, root=tmp_path)
    db = tmp_path / "hvac.sqlite"
    _db(db)
    with sqlite3.connect(db) as connection:
        ensure_history_schema(connection)
        record_import_event(
            connection, definition, manifest,
            import_status="SUCCESS", importer_version="test", database_build_version="test",
            records_imported=1, database_fingerprint=catalog_table_fingerprint(connection, definition),
        )
        result = verify_catalog(connection, definition, manifest)
    assert result.status is VerificationStatus.MATCH
    assert len(result.sources) == 3
    assert result.current_source_fingerprint == manifest.fingerprint


def test_modifying_one_rooftop_workbook_reports_source_changed(tmp_path):
    paths = tuple(tmp_path / f"{name}.xlsx" for name in ("50TFF", "50TJ", "50TJS"))
    for path in paths:
        _source(path)
    definition = _rooftop(paths)
    original_manifest = hash_catalog_sources(definition, root=tmp_path)
    db = tmp_path / "hvac.sqlite"
    _db(db)
    with sqlite3.connect(db) as connection:
        record_import_event(
            connection, definition, original_manifest,
            import_status="SUCCESS", importer_version="test", database_build_version="test",
            records_imported=1, database_fingerprint=catalog_table_fingerprint(connection, definition),
        )
    paths[1].write_bytes(b"changed 50TJ workbook")

    with sqlite3.connect(db) as connection:
        result = verify_catalog(
            connection, definition, hash_catalog_sources(definition, root=tmp_path)
        )

    assert result.status is VerificationStatus.SOURCE_CHANGED
    assert result.recorded_source_fingerprint != result.current_source_fingerprint
    assert any("50tj" in detail for detail in result.details)


def test_missing_imported_rooftop_workbook_reports_source_missing(tmp_path):
    paths = tuple(tmp_path / f"{name}.xlsx" for name in ("50TFF", "50TJ", "50TJS"))
    for path in paths:
        _source(path)
    definition = _rooftop(paths)
    original_manifest = hash_catalog_sources(definition, root=tmp_path)
    db = tmp_path / "hvac.sqlite"
    _db(db)
    with sqlite3.connect(db) as connection:
        record_import_event(
            connection, definition, original_manifest,
            import_status="SUCCESS", importer_version="test", database_build_version="test",
            records_imported=1, database_fingerprint=catalog_table_fingerprint(connection, definition),
        )
    paths[2].unlink()

    with sqlite3.connect(db) as connection:
        result = verify_catalog(
            connection, definition, hash_catalog_sources(definition, root=tmp_path)
        )

    assert result.status is VerificationStatus.SOURCE_MISSING
    assert any("50TJS.xlsx" in detail for detail in result.details)


def test_database_table_mutation_reports_database_mismatch(tmp_path):
    source = tmp_path / "qdmt.xlsx"
    _source(source)
    definition = _qdmt(source)
    manifest = hash_catalog_sources(definition, root=tmp_path)
    db = tmp_path / "hvac.sqlite"
    _db(db)
    with sqlite3.connect(db) as connection:
        record_import_event(
            connection, definition, manifest,
            import_status="SUCCESS", importer_version="test", database_build_version="test",
            records_imported=1, database_fingerprint=catalog_table_fingerprint(connection, definition),
        )
        connection.execute("UPDATE equipment_model SET system_model='TAMPERED'")
        result = verify_catalog(connection, definition, manifest)

    assert result.status is VerificationStatus.DATABASE_MISMATCH
    assert result.current_database_fingerprint != result.recorded_database_fingerprint


def test_history_success_with_missing_table_is_database_mismatch(tmp_path):
    source = tmp_path / "qdmt.xlsx"
    _source(source)
    definition = CatalogDefinition("qdmt", "Carrier", (CatalogSourceSpec("qdmt_workbook", source),),
                                   ("missing_table",), "qdmt_sha256")
    manifest = hash_catalog_sources(definition, root=tmp_path)
    db = tmp_path / "hvac.sqlite"
    _db(db)
    with sqlite3.connect(db) as connection:
        # Insert a valid event against a temporary matching table, then remove it.
        connection.execute("CREATE TABLE missing_table (id INTEGER)")
        connection.execute("INSERT INTO missing_table VALUES (1)")
        record_import_event(
            connection, definition, manifest,
            import_status="SUCCESS", importer_version="test", database_build_version="test",
            records_imported=1, database_fingerprint=catalog_table_fingerprint(connection, definition),
        )
        connection.execute("DROP TABLE missing_table")
        result = verify_catalog(connection, definition, manifest)
    assert result.status is VerificationStatus.DATABASE_MISMATCH


def test_current_qdmt_source_without_complete_legacy_provenance_is_database_mismatch(tmp_path):
    source = tmp_path / "qdmt.xlsx"
    _source(source)
    override = tmp_path / "overrides.json"
    _source(override, b"override")
    db = tmp_path / "hvac.sqlite"
    _db(db, metadata={"qdmt_sha256": hashlib.sha256(source.read_bytes()).hexdigest()})
    definition = _qdmt(source, override=override)

    with sqlite3.connect(db) as connection:
        result = verify_catalog(connection, definition, hash_catalog_sources(definition, root=tmp_path))
    assert result.status is VerificationStatus.DATABASE_MISMATCH
    assert result.evidence == "legacy_partial_sha256"


def test_verify_all_is_read_only_and_formats_all_statuses(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    qdmt = data / "qdmt.xlsx"
    miraco = data / "miraco.xlsx"
    rooftop_paths = tuple(data / f"{name}.xlsx" for name in ("50TFF", "50TJ", "50TJS"))
    qdmt_hash = _source(qdmt)
    miraco_hash = _source(miraco)
    for path in rooftop_paths:
        _source(path)
    db = tmp_path / "hvac.sqlite"
    _db(db, metadata={
        "qdmt_sha256": "f" * 64,
        "miraco_sha256": miraco_hash,
        "miraco_loaded": "1",
        "rooftop_loaded": "1",
    })
    definitions = {
        "qdmt": _qdmt(qdmt),
        "miraco": _miraco(miraco),
        "rooftop": _rooftop(rooftop_paths),
    }
    before = db.read_bytes()
    sources_before = {path: path.read_bytes() for path in (qdmt, miraco, *rooftop_paths)}

    results = verify_all_catalogs(db, data, definitions=definitions)

    assert [item.status for item in results] == [
        VerificationStatus.SOURCE_CHANGED,
        VerificationStatus.MATCH,
        VerificationStatus.DATABASE_PROVENANCE_MISSING,
    ]
    assert db.read_bytes() == before
    assert {path: path.read_bytes() for path in sources_before} == sources_before
    line = format_status_line(results)
    summary = format_status_summary(results)
    tooltip = format_status_tooltip(results)
    assert "QDMT SOURCE_CHANGED" in line
    assert "MIRACO MATCH" in line
    assert "ROOFTOP DATABASE_PROVENANCE_MISSING" in line
    assert "QDMT source changed" in summary
    assert "MIRACO verified" in summary
    assert "ROOFTOP provenance unknown" in summary
    assert "historical build is not verified" in tooltip
    assert len(qdmt_hash) == 64


def test_inaccessible_source_returns_verification_error(tmp_path, monkeypatch):
    source = tmp_path / "protected.xlsx"
    source.write_bytes(b"source")
    definition = _qdmt(source)

    def inaccessible(_path, *_args, **_kwargs):
        raise PermissionError("access denied")

    monkeypatch.setattr(Path, "open", inaccessible)
    manifest = hash_catalog_sources(definition, root=tmp_path)
    with sqlite3.connect(":memory:") as connection:
        result = verify_catalog(connection, definition, manifest)

    assert result.status is VerificationStatus.VERIFICATION_ERROR
    assert any("access denied" in detail for detail in result.details)
