"""Read-only catalog source and operational-database verification."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Iterable, Mapping

from catalog_import_history import (
    ImportHistoryError,
    catalog_table_fingerprint,
    latest_successful_import,
    table_exists,
)
from catalog_provenance import (
    CatalogDefinition,
    SourceManifest,
    default_catalog_definitions,
    hash_catalog_sources,
)


class VerificationStatus(StrEnum):
    MATCH = "MATCH"
    SOURCE_CHANGED = "SOURCE_CHANGED"
    SOURCE_MISSING = "SOURCE_MISSING"
    DATABASE_PROVENANCE_MISSING = "DATABASE_PROVENANCE_MISSING"
    DATABASE_MISMATCH = "DATABASE_MISMATCH"
    VERIFICATION_ERROR = "VERIFICATION_ERROR"


@dataclass(frozen=True)
class CatalogVerificationResult:
    catalog_id: str
    manufacturer: str
    status: VerificationStatus
    message: str
    sources: tuple[dict[str, Any], ...]
    current_source_fingerprint: str | None = None
    recorded_source_fingerprint: str | None = None
    current_database_fingerprint: str | None = None
    recorded_database_fingerprint: str | None = None
    import_id: str | None = None
    evidence: str = "none"
    details: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["status"] = self.status.value
        result["sources"] = [dict(item) for item in self.sources]
        result["details"] = list(self.details)
        return result


def _metadata(connection: sqlite3.Connection) -> dict[str, str]:
    if not table_exists(connection, "_metadata"):
        return {}
    try:
        return {
            str(key): str(value)
            for key, value in connection.execute("SELECT key, value FROM _metadata")
        }
    except sqlite3.Error as exc:
        raise ImportHistoryError(f"Could not read legacy catalog metadata: {exc}") from exc


def _source_map(sources: Iterable[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    return {str(source["key"]): source for source in sources}


def _result(
    definition: CatalogDefinition,
    manifest: SourceManifest,
    status: VerificationStatus,
    message: str,
    *,
    recorded_source_fingerprint: str | None = None,
    current_database_fingerprint: str | None = None,
    recorded_database_fingerprint: str | None = None,
    import_id: str | None = None,
    evidence: str = "none",
    details: Iterable[str] = (),
) -> CatalogVerificationResult:
    return CatalogVerificationResult(
        catalog_id=definition.catalog_id,
        manufacturer=definition.manufacturer,
        status=status,
        message=message,
        sources=tuple(source.as_dict() for source in manifest.sources),
        current_source_fingerprint=manifest.fingerprint,
        recorded_source_fingerprint=recorded_source_fingerprint,
        current_database_fingerprint=current_database_fingerprint,
        recorded_database_fingerprint=recorded_database_fingerprint,
        import_id=import_id,
        evidence=evidence,
        details=tuple(details),
    )


def verify_catalog(
    connection: sqlite3.Connection,
    definition: CatalogDefinition,
    manifest: SourceManifest,
) -> CatalogVerificationResult:
    """Verify a catalog without changing the database or its source files."""
    if definition.catalog_id != manifest.catalog_id:
        return _result(
            definition, manifest, VerificationStatus.VERIFICATION_ERROR,
            "Catalog definition and source manifest do not agree.",
        )
    if manifest.inaccessible:
        details = tuple(
            f"{source.path}: {source.error or 'source is inaccessible'}"
            for source in manifest.inaccessible
        )
        return _result(
            definition, manifest, VerificationStatus.VERIFICATION_ERROR,
            "One or more catalog source files could not be read.", details=details,
        )
    if manifest.missing_required:
        details = tuple(
            f"Missing required source: {source.path}"
            for source in manifest.missing_required
        )
        return _result(
            definition, manifest, VerificationStatus.SOURCE_MISSING,
            "One or more expected catalog source files are missing.", details=details,
        )

    try:
        history = latest_successful_import(connection, definition.catalog_id)
        metadata = _metadata(connection)
    except (sqlite3.Error, ImportHistoryError, ValueError, TypeError) as exc:
        return _result(
            definition, manifest, VerificationStatus.VERIFICATION_ERROR,
            "Catalog provenance could not be read from the operational database.",
            details=(f"{type(exc).__name__}: {exc}",),
        )

    if history is not None:
        stored_sources = _source_map(history.get("sources", []))
        current_sources = {source.key: source for source in manifest.sources}
        source_differences: list[str] = []
        missing_after_import: list[str] = []
        if set(stored_sources) != set(current_sources):
            source_differences.append(
                "The set of source files differs from the successful import manifest."
            )
        for key in sorted(set(stored_sources) & set(current_sources)):
            recorded = stored_sources[key]
            current = current_sources[key]
            if current.status == "MISSING" and recorded.get("status") == "PRESENT":
                missing_after_import.append(current.path)
            elif (recorded.get("sha256") != current.sha256
                  or recorded.get("size_bytes") != current.size_bytes
                  or recorded.get("path") != current.path
                  or recorded.get("status") != current.status):
                source_differences.append(
                    f"Source {key} differs from import {history['import_id']}."
                )
        if missing_after_import:
            return _result(
                definition, manifest, VerificationStatus.SOURCE_MISSING,
                "A source used for the last successful import is now missing.",
                recorded_source_fingerprint=history["source_fingerprint"],
                import_id=history["import_id"], evidence="import_history",
                details=tuple(f"Missing imported source: {path}" for path in missing_after_import),
            )
        if source_differences or manifest.fingerprint != history["source_fingerprint"]:
            return _result(
                definition, manifest, VerificationStatus.SOURCE_CHANGED,
                "Current catalog sources differ from the last successful import.",
                recorded_source_fingerprint=history["source_fingerprint"],
                import_id=history["import_id"], evidence="import_history",
                details=source_differences or (
                    "The aggregate source fingerprint changed.",
                ),
            )
        try:
            current_db_fingerprint = catalog_table_fingerprint(connection, definition)
        except (sqlite3.Error, ImportHistoryError) as exc:
            return _result(
                definition, manifest, VerificationStatus.DATABASE_MISMATCH,
                "The successful import record exists, but current catalog tables cannot be verified.",
                recorded_source_fingerprint=history["source_fingerprint"],
                recorded_database_fingerprint=history.get("database_fingerprint"),
                import_id=history["import_id"], evidence="import_history",
                details=(f"{type(exc).__name__}: {exc}",),
            )
        if current_db_fingerprint != history.get("database_fingerprint"):
            return _result(
                definition, manifest, VerificationStatus.DATABASE_MISMATCH,
                "Catalog tables differ from their recorded successful import fingerprint.",
                recorded_source_fingerprint=history["source_fingerprint"],
                current_database_fingerprint=current_db_fingerprint,
                recorded_database_fingerprint=history.get("database_fingerprint"),
                import_id=history["import_id"], evidence="import_history",
                details=("Operational database content has changed since the recorded import.",),
            )
        return _result(
            definition, manifest, VerificationStatus.MATCH,
            "Catalog source files and operational tables match the recorded import.",
            recorded_source_fingerprint=history["source_fingerprint"],
            current_database_fingerprint=current_db_fingerprint,
            recorded_database_fingerprint=history.get("database_fingerprint"),
            import_id=history["import_id"], evidence="import_history",
        )

    # Legacy metadata remains readable. A source SHA is useful evidence, but
    # never synthesize hashes for catalogs which had no historical hash.
    legacy_hash = metadata.get(definition.legacy_hash_key or "")
    if legacy_hash:
        legacy_source = next(
            (source for source in manifest.sources
             if source.key in {"qdmt_workbook", "miraco_workbook"}),
            None,
        )
        if legacy_source is None or not legacy_source.sha256:
            return _result(
                definition, manifest, VerificationStatus.SOURCE_MISSING,
                "The source corresponding to legacy database provenance is missing.",
                recorded_source_fingerprint=legacy_hash, evidence="legacy_sha256",
                details=(f"Legacy metadata key: {definition.legacy_hash_key}",),
            )
        if legacy_hash.lower() != legacy_source.sha256.lower():
            return _result(
                definition, manifest, VerificationStatus.SOURCE_CHANGED,
                "The current source differs from the hash recorded in the existing database; its historical build is not verified against the current source.",
                recorded_source_fingerprint=legacy_hash,
                evidence="legacy_sha256",
                details=(
                    f"Current SHA-256: {legacy_source.sha256}",
                    f"Recorded SHA-256: {legacy_hash}",
                    "The historical hash was preserved; no source or database rebuild was performed.",
                ),
            )
        if definition.catalog_id == "qdmt":
            override = next(
                (source for source in manifest.sources if source.key == "manual_unit_overrides"),
                None,
            )
            if override and override.status == "PRESENT":
                return _result(
                    definition, manifest, VerificationStatus.DATABASE_MISMATCH,
                    "The legacy QDMT workbook hash matches, but the database has no historical hash for the manual override input or catalog-table fingerprint.",
                    recorded_source_fingerprint=legacy_hash,
                    evidence="legacy_partial_sha256",
                    details=(
                        "Legacy metadata predates complete catalog provenance.",
                        "The database contents cannot be fully established from the recorded evidence.",
                    ),
                )
        return _result(
            definition, manifest, VerificationStatus.MATCH,
            "The current workbook SHA-256 matches the legacy database provenance; no import-history or table fingerprint is available.",
            recorded_source_fingerprint=legacy_hash,
            evidence="legacy_sha256",
            details=("Legacy hash match; verification is limited to source-hash evidence.",),
        )

    legacy_loaded = metadata.get(definition.legacy_loaded_key or "")
    if legacy_loaded == "1" or definition.catalog_id == "rooftop":
        detail = (
            "Legacy metadata only records that this catalog was loaded; it contains no source fingerprint."
            if legacy_loaded == "1" else
            "No source hash or successful import-history record exists for this catalog."
        )
    else:
        detail = "No reliable source hash or successful import-history record exists for this catalog."
    return _result(
        definition, manifest, VerificationStatus.DATABASE_PROVENANCE_MISSING,
        "The operational database does not contain enough historical provenance to verify this catalog.",
        evidence="legacy_loaded_flag" if legacy_loaded == "1" else "none",
        details=(detail,),
    )


def verify_all_catalogs(
    database_path: Path,
    data_dir: Path,
    *,
    definitions: Mapping[str, CatalogDefinition] | None = None,
) -> tuple[CatalogVerificationResult, ...]:
    """Verify all known catalogs against the configured operational database."""
    database_path, data_dir = Path(database_path), Path(data_dir)
    catalog_definitions = dict(definitions or default_catalog_definitions(data_dir))
    manifests = {
        catalog_id: hash_catalog_sources(definition, root=data_dir.parent)
        for catalog_id, definition in catalog_definitions.items()
    }
    if not database_path.is_file():
        return tuple(
            _result(
                definition, manifests[catalog_id], VerificationStatus.VERIFICATION_ERROR,
                "Operational database file is missing.",
                details=(str(database_path),),
            )
            for catalog_id, definition in catalog_definitions.items()
        )
    try:
        uri = f"file:{database_path.resolve().as_posix()}?mode=ro"
        connection = sqlite3.connect(uri, uri=True)
    except (OSError, sqlite3.Error) as exc:
        return tuple(
            _result(
                definition, manifests[catalog_id], VerificationStatus.VERIFICATION_ERROR,
                "Operational database could not be opened read-only.",
                details=(f"{type(exc).__name__}: {exc}",),
            )
            for catalog_id, definition in catalog_definitions.items()
        )
    try:
        connection.execute("PRAGMA query_only = ON")
        return tuple(
            verify_catalog(connection, definition, manifests[catalog_id])
            for catalog_id, definition in catalog_definitions.items()
        )
    finally:
        connection.close()


def format_status_line(results: Iterable[CatalogVerificationResult]) -> str:
    """Compact status text suitable for a persistent application indicator."""
    return "Catalogs: " + " · ".join(
        f"{result.catalog_id.upper()} {result.status.value}"
        for result in results
    )


def format_status_summary(results: Iterable[CatalogVerificationResult]) -> str:
    """Render a compact human-readable indicator with explicit unknown states."""
    labels = {
        VerificationStatus.MATCH: "verified",
        VerificationStatus.SOURCE_CHANGED: "source changed",
        VerificationStatus.SOURCE_MISSING: "source missing",
        VerificationStatus.DATABASE_PROVENANCE_MISSING: "provenance unknown",
        VerificationStatus.DATABASE_MISMATCH: "database mismatch",
        VerificationStatus.VERIFICATION_ERROR: "verification error",
    }
    return "Catalogs: " + " · ".join(
        f"{result.catalog_id.upper()} {labels[result.status]}"
        for result in results
    )


def format_status_tooltip(results: Iterable[CatalogVerificationResult]) -> str:
    """Detailed, user-readable explanation for each catalog's status."""
    return "\n".join(
        f"{result.catalog_id.upper()} — {result.status.value}: {result.message}"
        + ("\n  " + "\n  ".join(result.details) if result.details else "")
        for result in results
    )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Verify catalog workbook provenance without modifying the database."
    )
    parser.add_argument("--db", type=Path, required=True, help="Operational SQLite database")
    parser.add_argument("--data-dir", type=Path, required=True, help="Catalog source directory")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        results = verify_all_catalogs(args.db, args.data_dir)
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(f"Verification failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps([result.as_dict() for result in results], indent=2, ensure_ascii=False))
    else:
        print(format_status_line(results))
        print(format_status_tooltip(results))
    return 0 if all(result.status == VerificationStatus.MATCH for result in results) else 1


if __name__ == "__main__":  # pragma: no cover - CLI smoke-tested separately
    raise SystemExit(main())
