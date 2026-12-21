"""Bootstrap the registry from the catalogs already present in the database.

The three legacy catalogs (QDMT ducted split, Miraco, Carrier rooftop) and the
Al-Andalosia diffuser table predate the registry. This module registers them as
ordinary :class:`~catalog.registry.CatalogEntry` objects so that the selection
layer can reach them through the same stable interface as any newly imported
catalog.

Registration is descriptive, not destructive: it records what is already in the
database and never rewrites catalog rows.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from .registry import (
    STATUS_IMPORTED,
    STATUS_PENDING,
    VALIDATION_UNVERIFIED,
    VALIDATION_VALID,
    CatalogEntry,
    CatalogRegistry,
    utc_now,
)
from .storage import count_records, table_exists

#: Legacy catalog descriptions. ``table_prefix`` matches the physical tables.
LEGACY_CATALOGS: tuple[dict[str, Any], ...] = (
    {
        "catalog_id": "qdmt",
        "manufacturer": "Carrier",
        "name": "QDMT Ceiling-Concealed Ducted Split (12-60 kBtu)",
        "category": "duct_split",
        "version": "1",
        "table_prefix": "",
        "adapter_id": "carrier",
        "source_document": "Ceiling Concealed Ducted Split Systems.xlsx",
        "metadata_key": "qdmt_sha256",
        "file_key": "qdmt_file",
    },
    {
        "catalog_id": "miraco",
        "manufacturer": "Miraco",
        "name": "Miraco 50UB/38BB/40AB (55-300 MBH)",
        "category": "duct_split",
        "version": "1",
        "table_prefix": "miraco_",
        "adapter_id": "miraco",
        "source_document": "Carrier_Miraco_HVAC_Selection_Database_v3.xlsx",
        "metadata_key": "miraco_sha256",
        "file_key": "miraco_file",
    },
    {
        "catalog_id": "rooftop",
        "manufacturer": "Carrier",
        "name": "Carrier Rooftops 50TFF/50TJS/50TJ (5-25 ton)",
        "category": "rooftop",
        "version": "1",
        "table_prefix": "rooftop_",
        "adapter_id": "carrier",
        "source_document": "50TFF / 50TJ / 50TJS product data workbooks",
        "metadata_key": None,
        "file_key": None,
    },
)

DIFFUSER_CATALOG = {
    "catalog_id": "al_andalosia_diffusers",
    "manufacturer": "Al-Andalosia",
    "name": "Al-Andalosia Circular & Square Ceiling Diffusers",
    "category": "diffuser",
    "version": "1",
    "table_prefix": "al_andalosia_",
    "adapter_id": "al_andalosia",
    "source_document": "Al-Andalosia diffuser selection tables",
}

DIFFUSER_CATALOG_2026 = {
    "catalog_id": "al_andalosia_air_outlets_2026",
    "manufacturer": "Al-Andalosia",
    "name": "Al-Andalosia Air Outlets 2026 (pending verification)",
    "category": "diffuser",
    "version": "2026.12.21",
    "table_prefix": "al_andalosia_2026_",
    "adapter_id": "al_andalosia",
}



def _metadata(connection: sqlite3.Connection) -> dict[str, str]:
    if not table_exists(connection, "_metadata"):
        return {}
    return {str(key): str(value) for key, value in connection.execute(
        "SELECT key, value FROM _metadata"
    )}


def _diffuser_count() -> int:
    try:
        from diffuser_catalog_records import operating_points
    except ImportError:  # pragma: no cover - optional module
        return 0
    return len(operating_points())


def bootstrap_registry(
    connection: sqlite3.Connection,
    registry: CatalogRegistry | None = None,
    *,
    data_dir: str | Path | None = None,
    include_diffusers: bool = True,
    include_al_andalosia_2026: bool = True,
    replace_existing: bool = False,
) -> CatalogRegistry:
    """Register every catalog already present in the database."""
    registry = registry or CatalogRegistry()
    metadata = _metadata(connection)
    data_dir = Path(data_dir) if data_dir is not None else None

    for spec in LEGACY_CATALOGS:
        prefix = spec["table_prefix"]
        stored = count_records(connection, prefix) if table_exists(
            connection, f"{prefix}equipment_model"
        ) else 0
        if stored == 0 and prefix:
            continue
        sha = metadata.get(spec["metadata_key"]) if spec["metadata_key"] else ""
        source_path = ""
        if data_dir is not None and spec["file_key"]:
            candidate = data_dir / metadata.get(spec["file_key"], "")
            if candidate.is_file():
                source_path = str(candidate)
        entry = CatalogEntry(
            catalog_id=spec["catalog_id"],
            manufacturer=spec["manufacturer"],
            name=spec["name"],
            category=spec["category"],
            version=spec["version"],
            table_prefix=prefix,
            adapter_id=spec["adapter_id"],
            source_path=source_path,
            source_sha256=sha or "",
            source_document=spec["source_document"],
            imported_at=metadata.get("build_timestamp_utc", ""),
            importer_version="build_db",
            record_count=stored,
            import_status=STATUS_IMPORTED,
            validation_status=VALIDATION_VALID if sha else VALIDATION_UNVERIFIED,
            enabled=True,
            metadata={"legacy": True, "registered_at": utc_now()},
        )
        registry.register(entry, replace_existing=replace_existing)

    if include_diffusers:
        entry = CatalogEntry(
            catalog_id=DIFFUSER_CATALOG["catalog_id"],
            manufacturer=DIFFUSER_CATALOG["manufacturer"],
            name=DIFFUSER_CATALOG["name"],
            category=DIFFUSER_CATALOG["category"],
            version=DIFFUSER_CATALOG["version"],
            table_prefix=DIFFUSER_CATALOG["table_prefix"],
            adapter_id=DIFFUSER_CATALOG["adapter_id"],
            source_document=DIFFUSER_CATALOG["source_document"],
            imported_at=utc_now(),
            importer_version="diffuser_catalog_records",
            record_count=_diffuser_count(),
            import_status=STATUS_IMPORTED,
            validation_status=VALIDATION_UNVERIFIED,
            enabled=True,
            metadata={
                "legacy": True,
                "stored_in_database": False,
                "note": "vendor table lives in diffuser_catalog_records.py",
            },
        )
        registry.register(entry, replace_existing=replace_existing)

    if include_al_andalosia_2026:
        from .al_andalosia_2026 import load_packaged_catalog, validate_dataset

        dataset, manifest = load_packaged_catalog()
        validation_issues = validate_dataset(dataset, manifest)
        archive = manifest["source_archive"]
        entry = CatalogEntry(
            catalog_id=DIFFUSER_CATALOG_2026["catalog_id"],
            manufacturer=DIFFUSER_CATALOG_2026["manufacturer"],
            name=DIFFUSER_CATALOG_2026["name"],
            category=DIFFUSER_CATALOG_2026["category"],
            version=DIFFUSER_CATALOG_2026["version"],
            table_prefix=DIFFUSER_CATALOG_2026["table_prefix"],
            adapter_id=DIFFUSER_CATALOG_2026["adapter_id"],
            source_sha256=archive["sha256"],
            source_document=archive["filename"],
            importer_version="al_andalosia_2026_dataset",
            # This count describes the packaged source dataset, not SQLite rows.
            # Keep stored_in_database=False so consistency checks never expect tables.
            record_count=len(dataset["operating_points"]),
            import_status=STATUS_PENDING,
            validation_status=(
                VALIDATION_VALID if not validation_issues else VALIDATION_UNVERIFIED
            ),
            enabled=False,
            metadata={
                "legacy": False,
                "stored_in_database": False,
                "source_data_user_reviewed": False,
                "source_data_user_reviewed_families": [
                    "square_scd1_scd2_supply", "square_scd3", "square_scd1_scd2_return",
                ],
                "source_data_user_reviewed_record_count": sum(
                    point.get("family") in {
                        "square_scd1_scd2_supply", "square_scd3", "square_scd1_scd2_return",
                    } for point in dataset["operating_points"]
                ),
                "source_data_review_pending_families": ["round_ccd_supply", "round_ceiling_diffuser_supply"],
                "review_scope": (
                    "repository owner reviewed square diffuser source values; "
                    "round_ccd_supply and round_ceiling_diffuser_supply remain outside the square source-review scope"
                ),
                "engineering_selection_approved": False,
                "source_dataset_path": (
                    "catalog/manufacturers/al_andalosia/2026/operating_points.json"
                ),
                "source_manifest_path": (
                    "catalog/manufacturers/al_andalosia/2026/manifest.json"
                ),
                "source_pdf_count": len(manifest["source_documents"]),
                "source_operating_point_count": len(dataset["operating_points"]),
                "automatic_selection_approved": False,
                "transcription_status": "partial_owner_review_with_round_rcd_pending_review",
                "structural_validation_errors": validation_issues,
            },
        )
        registry.register(entry, replace_existing=replace_existing)

    return registry


def verify_registry_consistency(
    connection: sqlite3.Connection, registry: CatalogRegistry,
) -> list[dict[str, Any]]:
    """Compare registry record counts with the rows actually stored."""
    findings: list[dict[str, Any]] = []
    for entry in registry.list(latest_only=False):
        if not entry.metadata.get("stored_in_database", True):
            continue
        table = f"{entry.table_prefix}equipment_model"
        if not table_exists(connection, table):
            findings.append({
                "catalog_id": entry.catalog_id,
                "version": entry.version,
                "issue": "table_missing",
                "table": table,
                "expected": entry.record_count,
                "actual": 0,
            })
            continue
        actual = count_records(connection, entry.table_prefix)
        if actual != entry.record_count:
            findings.append({
                "catalog_id": entry.catalog_id,
                "version": entry.version,
                "issue": "record_count_mismatch",
                "table": table,
                "expected": entry.record_count,
                "actual": actual,
            })
    return findings


#: The two copies of the catalog database that must stay in step.
ROOT_DATABASE = "hvac_equipment.sqlite"
PACKAGED_DATABASE = "hap/resources/hvac_equipment.sqlite"


def compare_database_copies(
    root: str | Path = ROOT_DATABASE,
    packaged: str | Path = PACKAGED_DATABASE,
) -> dict[str, Any]:
    """Report whether the working copy and the packaged copy agree.

    ``hvac_equipment.sqlite`` at the repository root is the working copy that
    build and reconciliation scripts write to. ``hap/resources/hvac_equipment.sqlite``
    is the copy shipped inside the wheel and read at runtime. They are the same
    database by contract: the packaged copy is a byte-for-byte snapshot of the
    working copy at release time.

    Returns a dict with ``identical``, both hashes, both sizes, and the
    per-table row counts that disagree (empty when the files are identical).
    """
    import hashlib

    root = Path(root)
    packaged = Path(packaged)

    def _digest(path: Path) -> str:
        hasher = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                hasher.update(chunk)
        return hasher.hexdigest()

    result: dict[str, Any] = {
        "root_path": str(root),
        "packaged_path": str(packaged),
        "root_exists": root.is_file(),
        "packaged_exists": packaged.is_file(),
        "root_sha256": "",
        "packaged_sha256": "",
        "root_size": 0,
        "packaged_size": 0,
        "identical": False,
        "row_count_differences": {},
    }
    if not (root.is_file() and packaged.is_file()):
        return result

    result["root_sha256"] = _digest(root)
    result["packaged_sha256"] = _digest(packaged)
    result["root_size"] = root.stat().st_size
    result["packaged_size"] = packaged.stat().st_size
    result["identical"] = result["root_sha256"] == result["packaged_sha256"]

    if not result["identical"]:
        try:
            with sqlite3.connect(f"file:{root}?mode=ro", uri=True) as left, \
                    sqlite3.connect(f"file:{packaged}?mode=ro", uri=True) as right:
                left_tables = {
                    row[0] for row in left.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
                right_tables = {
                    row[0] for row in right.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
                for table in sorted(left_tables | right_tables):
                    if table == "sqlite_sequence":
                        continue
                    left_count = (
                        left.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                        if table in left_tables else None
                    )
                    right_count = (
                        right.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                        if table in right_tables else None
                    )
                    if left_count != right_count:
                        result["row_count_differences"][table] = {
                            "root": left_count, "packaged": right_count,
                        }
        except sqlite3.DatabaseError as exc:
            # One of the copies is not a readable database at all. That is a
            # difference worth reporting, not a crash.
            result["row_count_differences"] = {"error": str(exc)}
    return result


def sync_database_copies(
    root: str | Path = ROOT_DATABASE,
    packaged: str | Path = PACKAGED_DATABASE,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Copy the working database over the packaged copy, atomically.

    Refuses to run when the working copy is missing or fails
    ``PRAGMA integrity_check``, so a corrupt database can never be shipped.
    """
    import os
    import shutil
    import tempfile

    root = Path(root)
    packaged = Path(packaged)
    if not root.is_file():
        raise FileNotFoundError(f"working database not found: {root}")
    with sqlite3.connect(f"file:{root}?mode=ro", uri=True) as connection:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity != "ok":
        raise RuntimeError(f"refusing to sync a corrupt database: {integrity}")

    before = compare_database_copies(root, packaged)
    if before["identical"] or dry_run:
        return {"changed": False, "dry_run": dry_run, **before}

    packaged.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=str(packaged.parent), suffix=".sqlite")
    os.close(handle)
    try:
        shutil.copyfile(root, temporary)
        os.replace(temporary, packaged)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)

    after = compare_database_copies(root, packaged)
    if not after["identical"]:
        raise RuntimeError("database copies still differ after sync")
    return {"changed": True, "dry_run": False, **after}
