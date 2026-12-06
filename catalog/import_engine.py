"""Generic catalog import engine.

The engine is manufacturer-agnostic. It inspects a source file, chooses an
adapter (or accepts an explicit one), maps columns, builds canonical records,
validates them, detects duplicates, and then writes them transactionally while
recording provenance and history.

Pipeline stages, each independently observable:

``inspect``  -> :class:`catalog.readers.SourceInspection`
``plan``     -> :class:`ImportPlan` (records, issues, duplicates, preview)
``apply``    -> :class:`ImportResult` (transactional write + registry entry)
``rollback`` -> restore the previous state of one import run

Nothing is written until ``apply`` is called, and ``apply`` refuses to write
when the plan contains blocking errors unless the caller explicitly overrides.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from .adapters.base import AdapterContext, AdapterRegistry, ManufacturerAdapter
from .errors import (
    CatalogImportError,
    CatalogValidationError,
    MappingError,
)
from .readers import SourceInspection, inspect_source, read_rows
from .readers import sha256_file
from .registry import (
    STATUS_FAILED,
    STATUS_IMPORTED,
    VALIDATION_VALID,
    VALIDATION_WARNINGS,
    CatalogEntry,
    CatalogRegistry,
    SqliteRegistryStore,
    utc_now,
)
from .schema import (
    REQUIRED_FIELDS,
    CanonicalEquipment,
    CatalogProvenance,
    IssueSeverity,
    ValidationIssue,
    has_errors,
    validate_record,
)
from .storage import (
    WriteResult,
    clear_catalog_rows,
    count_records,
    ensure_tables,
    read_records,
    restore_rows,
    snapshot_rows,
    table_name,
    table_exists,
    write_records,
)

IMPORTER_VERSION = "1.0.0"

RUN_TABLE = "catalog_import_run"
ISSUE_TABLE = "catalog_import_issue"
SNAPSHOT_TABLE = "catalog_import_snapshot"

STATUS_DRY_RUN = "dry_run"
STATUS_UNCHANGED = "unchanged"


@dataclass(frozen=True)
class DuplicateFinding:
    """A record that collides with another record or with stored data."""

    equipment_id: str | None
    model: str | None
    reason: str
    row_numbers: tuple[int, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "equipment_id": self.equipment_id,
            "model": self.model,
            "reason": self.reason,
            "row_numbers": list(self.row_numbers),
        }


@dataclass(frozen=True)
class ImportPlan:
    """Everything that would happen if this plan were applied."""

    catalog_id: str
    catalog_name: str
    catalog_version: str
    manufacturer: str
    category: str
    adapter_id: str
    table_prefix: str
    source_path: str
    source_sha256: str
    source_document: str
    mapping: Mapping[str, str]
    records: tuple[CanonicalEquipment, ...]
    issues: tuple[ValidationIssue, ...]
    duplicates: tuple[DuplicateFinding, ...]
    row_count: int
    inspection: SourceInspection | None = None
    warnings: tuple[str, ...] = ()
    unchanged: bool = False
    previous_entry: CatalogEntry | None = None

    @property
    def blocking_issues(self) -> tuple[ValidationIssue, ...]:
        return tuple(i for i in self.issues if i.severity is IssueSeverity.ERROR)

    @property
    def can_apply(self) -> bool:
        return not self.blocking_issues and not self.duplicates

    def preview(self, limit: int = 5) -> list[dict[str, Any]]:
        return [record.as_dict() for record in self.records[:limit]]

    def as_dict(self, *, preview_limit: int = 5) -> dict[str, Any]:
        return {
            "catalog_id": self.catalog_id,
            "catalog_name": self.catalog_name,
            "catalog_version": self.catalog_version,
            "manufacturer": self.manufacturer,
            "category": self.category,
            "adapter_id": self.adapter_id,
            "table_prefix": self.table_prefix,
            "source_path": self.source_path,
            "source_sha256": self.source_sha256,
            "source_document": self.source_document,
            "mapping": dict(self.mapping),
            "row_count": self.row_count,
            "record_count": len(self.records),
            "issues": [issue.as_dict() for issue in self.issues],
            "duplicates": [dup.as_dict() for dup in self.duplicates],
            "warnings": list(self.warnings),
            "unchanged": self.unchanged,
            "can_apply": self.can_apply,
            "preview": self.preview(preview_limit),
        }


@dataclass(frozen=True)
class ImportResult:
    """Outcome of applying (or rolling back) a plan."""

    run_id: str
    catalog_id: str
    version: str
    status: str
    row_count: int = 0
    write_result: WriteResult | None = None
    issues: tuple[ValidationIssue, ...] = ()
    registry_entry: CatalogEntry | None = None
    error: str | None = None
    integrity: str | None = None

    @property
    def ok(self) -> bool:
        return self.status in {STATUS_IMPORTED, STATUS_UNCHANGED, STATUS_DRY_RUN}

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "catalog_id": self.catalog_id,
            "version": self.version,
            "status": self.status,
            "row_count": self.row_count,
            "write_result": self.write_result.as_dict() if self.write_result else None,
            "issues": [issue.as_dict() for issue in self.issues],
            "error": self.error,
            "integrity": self.integrity,
            "registry_entry": self.registry_entry.as_dict() if self.registry_entry else None,
        }


def _now_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{uuid.uuid4().hex[:8]}"


def ensure_import_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        f"""
        CREATE TABLE IF NOT EXISTS {RUN_TABLE} (
            run_id TEXT PRIMARY KEY,
            catalog_id TEXT NOT NULL,
            version TEXT NOT NULL,
            adapter_id TEXT,
            table_prefix TEXT,
            source_path TEXT,
            source_sha256 TEXT,
            source_document TEXT,
            importer_version TEXT,
            started_at TEXT,
            finished_at TEXT,
            status TEXT,
            row_count INTEGER DEFAULT 0,
            equipment_rows INTEGER DEFAULT 0,
            cooling_rows INTEGER DEFAULT 0,
            airflow_rows INTEGER DEFAULT 0,
            sound_rows INTEGER DEFAULT 0,
            heating_rows INTEGER DEFAULT 0,
            previous_version TEXT,
            error TEXT
        );
        CREATE TABLE IF NOT EXISTS {ISSUE_TABLE} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            row_number INTEGER,
            field TEXT,
            severity TEXT,
            message TEXT
        );
        CREATE TABLE IF NOT EXISTS {SNAPSHOT_TABLE} (
            run_id TEXT NOT NULL,
            table_name TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            PRIMARY KEY (run_id, table_name)
        );
        """
    )


class ImportEngine:
    """Coordinate inspection, planning, transactional apply, and rollback."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        registry: CatalogRegistry,
        adapters: AdapterRegistry | None = None,
        *,
        importer_version: str = IMPORTER_VERSION,
    ):
        self.connection = connection
        self.registry = registry
        self.adapters = adapters or AdapterRegistry()
        self.importer_version = importer_version
        ensure_import_schema(connection)

    # -- planning --------------------------------------------------------
    def plan(
        self,
        source: str | Path,
        *,
        catalog_id: str,
        catalog_name: str | None = None,
        version: str = "1",
        adapter_id: str | None = None,
        mapping: Mapping[str, str] | None = None,
        table_prefix: str | None = None,
        manufacturer: str | None = None,
        category: str | None = None,
        source_document: str | None = None,
        sheet: str | None = None,
        table: str | None = None,
        json_key: str | None = None,
        header_row: int = 0,
        strict: bool = True,
    ) -> ImportPlan:
        """Build an :class:`ImportPlan` without touching the database."""
        source = Path(source)
        inspection = inspect_source(
            source, sheet=sheet, table=table, json_key=json_key, header_row=header_row,
        )
        columns, rows = read_rows(
            source, sheet=sheet, table=table, json_key=json_key, header_row=header_row,
        )

        adapter = self._resolve_adapter(adapter_id, columns, manufacturer)
        resolved_mapping = self._resolve_mapping(adapter, columns, mapping)

        resolved_prefix = (
            table_prefix if table_prefix is not None
            else self._default_prefix(catalog_id, version)
        )
        resolved_name = catalog_name or catalog_id.replace("_", " ").title()
        resolved_document = source_document or source.name

        context = AdapterContext(
            catalog_id=catalog_id,
            catalog_name=resolved_name,
            catalog_version=version,
            source_document=resolved_document,
            default_manufacturer=manufacturer or adapter.manufacturer,
            default_category=category or (adapter.categories[0] if adapter.categories else ""),
        )

        records: list[CanonicalEquipment] = []
        issues: list[ValidationIssue] = []
        for index, row in enumerate(rows, start=header_row + 2):
            try:
                record = adapter.build_record(row, resolved_mapping, context,
                                              row_number=index)
            except CatalogValidationError as exc:
                issues.append(ValidationIssue(
                    field="record", severity=IssueSeverity.ERROR,
                    message=str(exc), row_number=index,
                ))
                continue
            except Exception as exc:  # noqa: BLE001 - surfaced as a row-level issue
                issues.append(ValidationIssue(
                    field="record", severity=IssueSeverity.ERROR,
                    message=f"{type(exc).__name__}: {exc}", row_number=index,
                ))
                continue
            record = replace(
                record,
                provenance=CatalogProvenance(
                    catalog_id=catalog_id,
                    manufacturer=record.values.get("manufacturer") or context.default_manufacturer or "",
                    catalog_name=resolved_name,
                    catalog_version=version,
                    source_path=str(source),
                    source_sha256=inspection.sha256,
                    source_document=resolved_document,
                    imported_at=utc_now(),
                    importer_version=self.importer_version,
                    adapter_id=adapter.adapter_id,
                    row_number=index,
                    import_status="planned",
                    validation_status="pending",
                ),
            )
            record_issues = validate_record(record, row_number=index)
            record_issues.extend(adapter.validate(record))
            issues.extend(record_issues)
            records.append(record)

        duplicates = self._detect_duplicates(records, resolved_prefix, catalog_id)

        if not records and strict:
            issues.append(ValidationIssue(
                field="source", severity=IssueSeverity.ERROR,
                message="no records could be built from the source",
            ))

        previous = self.registry.find_by_id(catalog_id, version)
        unchanged = bool(
            previous is not None
            and previous.source_sha256 == inspection.sha256
            and previous.record_count == len(records)
            and previous.import_status == STATUS_IMPORTED
            and not duplicates
            and not has_errors(issues)
        )

        warnings = list(inspection.warnings)
        missing_columns = [name for name in REQUIRED_FIELDS if name not in resolved_mapping]
        if missing_columns:
            warnings.append(
                "required fields not mapped from source columns: "
                + ", ".join(missing_columns)
            )

        return ImportPlan(
            catalog_id=catalog_id,
            catalog_name=resolved_name,
            catalog_version=version,
            manufacturer=manufacturer or adapter.manufacturer,
            category=category or (adapter.categories[0] if adapter.categories else ""),
            adapter_id=adapter.adapter_id,
            table_prefix=resolved_prefix,
            source_path=str(source),
            source_sha256=inspection.sha256,
            source_document=resolved_document,
            mapping=dict(resolved_mapping),
            records=tuple(records),
            issues=tuple(issues),
            duplicates=tuple(duplicates),
            row_count=len(rows),
            inspection=inspection,
            warnings=tuple(warnings),
            unchanged=unchanged,
            previous_entry=previous,
        )

    # -- applying --------------------------------------------------------
    def apply(self, plan: ImportPlan, *, dry_run: bool = False) -> ImportResult:
        """Write the plan transactionally, or report what would happen."""
        run_id = _now_run_id()
        try:
            current_sha256 = sha256_file(plan.source_path)
        except OSError as exc:
            raise CatalogImportError(
                f"catalog source is unavailable after planning: {plan.source_path}"
            ) from exc
        if current_sha256 != plan.source_sha256:
            raise CatalogImportError(
                "catalog source changed after planning; create a new import plan "
                "before applying it"
            )
        if dry_run:
            return ImportResult(
                run_id=run_id,
                catalog_id=plan.catalog_id,
                version=plan.catalog_version,
                status=STATUS_DRY_RUN,
                row_count=len(plan.records),
                issues=plan.issues,
            )
        if plan.unchanged:
            return ImportResult(
                run_id=run_id,
                catalog_id=plan.catalog_id,
                version=plan.catalog_version,
                status=STATUS_UNCHANGED,
                row_count=len(plan.records),
                issues=plan.issues,
                registry_entry=plan.previous_entry,
            )
        if plan.duplicates:
            raise CatalogImportError(
                "plan contains duplicate records: "
                + "; ".join(dup.reason for dup in plan.duplicates)
            )
        if plan.blocking_issues:
            raise CatalogValidationError(
                f"plan contains {len(plan.blocking_issues)} blocking issue(s)",
                plan.blocking_issues,
            )

        store = self.registry.store
        owns_transaction = isinstance(store, SqliteRegistryStore)
        if owns_transaction:
            store.autocommit = False
        started = utc_now()
        snapshot: dict[str, list[dict[str, Any]]] = {}
        try:
            if self.connection.in_transaction:
                self.connection.commit()
            self.connection.execute("BEGIN IMMEDIATE")

            ensure_tables(self.connection, plan.table_prefix)
            if table_exists(self.connection, table_name(plan.table_prefix, "equipment")):
                snapshot = snapshot_rows(self.connection, plan.table_prefix)
            clear_catalog_rows(self.connection, plan.table_prefix)
            write_result = write_records(
                self.connection, plan.table_prefix, self._stamp_provenance(plan, run_id),
            )

            validation_status = (
                VALIDATION_WARNINGS if plan.issues else VALIDATION_VALID
            )
            entry = CatalogEntry(
                catalog_id=plan.catalog_id,
                manufacturer=plan.manufacturer,
                name=plan.catalog_name,
                category=plan.category,
                version=plan.catalog_version,
                table_prefix=plan.table_prefix,
                adapter_id=plan.adapter_id,
                source_path=plan.source_path,
                source_sha256=plan.source_sha256,
                source_document=plan.source_document,
                imported_at=utc_now(),
                importer_version=self.importer_version,
                record_count=write_result.equipment_rows,
                import_status=STATUS_IMPORTED,
                validation_status=validation_status,
                enabled=True,
                metadata={
                    "row_count": plan.row_count,
                    "table_rows": write_result.as_dict(),
                    "issues": len(plan.issues),
                },
                previous_version=(
                    plan.previous_entry.version if plan.previous_entry else None
                ),
                import_run_id=run_id,
            )
            self.registry.register(entry, replace_existing=True)

            self.connection.execute(
                f"INSERT INTO {RUN_TABLE} (run_id, catalog_id, version, adapter_id, "
                "table_prefix, source_path, source_sha256, source_document, "
                "importer_version, started_at, finished_at, status, row_count, "
                "equipment_rows, cooling_rows, airflow_rows, sound_rows, heating_rows, "
                "previous_version, error) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id, plan.catalog_id, plan.catalog_version, plan.adapter_id,
                    plan.table_prefix, plan.source_path, plan.source_sha256,
                    plan.source_document, self.importer_version, started, utc_now(),
                    STATUS_IMPORTED, len(plan.records), write_result.equipment_rows,
                    write_result.cooling_rows, write_result.airflow_rows,
                    write_result.sound_rows, write_result.heating_rows,
                    plan.previous_entry.version if plan.previous_entry else None, None,
                ),
            )
            self._record_issues(run_id, plan.issues)
            self._record_snapshot(run_id, snapshot)

            integrity = self.connection.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise CatalogImportError(f"integrity_check failed: {integrity}")
            self.connection.commit()
        except Exception as exc:  # noqa: BLE001 - roll back and report
            self.connection.rollback()
            if owns_transaction:
                store.autocommit = True
            self._record_failure(run_id, plan, started, str(exc))
            raise CatalogImportError(f"import failed and was rolled back: {exc}") from exc
        finally:
            if owns_transaction:
                store.autocommit = True

        return ImportResult(
            run_id=run_id,
            catalog_id=plan.catalog_id,
            version=plan.catalog_version,
            status=STATUS_IMPORTED,
            row_count=len(plan.records),
            write_result=write_result,
            issues=plan.issues,
            registry_entry=entry,
            integrity=integrity,
        )

    # -- rollback --------------------------------------------------------
    def rollback(self, run_id: str) -> ImportResult:
        """Restore the state that existed before ``run_id`` was applied."""
        row = self.connection.execute(
            f"SELECT * FROM {RUN_TABLE} WHERE run_id=?", (run_id,)
        ).fetchone()
        if row is None:
            raise CatalogImportError(f"unknown import run {run_id!r}")
        columns = [description[0] for description in self.connection.execute(
            f"SELECT * FROM {RUN_TABLE} LIMIT 0"
        ).description]
        run = dict(zip(columns, row))
        catalog_id = run["catalog_id"]
        version = run["version"]
        prefix = run["table_prefix"]

        store = self.registry.store
        owns_transaction = isinstance(store, SqliteRegistryStore)
        if owns_transaction:
            store.autocommit = False
        try:
            if self.connection.in_transaction:
                self.connection.commit()
            self.connection.execute("BEGIN IMMEDIATE")
            snapshot = self._load_snapshot(run_id)
            if snapshot:
                restore_rows(self.connection, prefix, snapshot)
            else:
                clear_catalog_rows(self.connection, prefix)
            self.registry.unregister(catalog_id, version)
            self.connection.execute(
                f"UPDATE {RUN_TABLE} SET status='rolled_back' WHERE run_id=?", (run_id,)
            )
            integrity = self.connection.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise CatalogImportError(f"integrity_check failed: {integrity}")
            self.connection.commit()
        except Exception as exc:  # noqa: BLE001
            self.connection.rollback()
            raise CatalogImportError(f"rollback failed: {exc}") from exc
        finally:
            if owns_transaction:
                store.autocommit = True

        return ImportResult(
            run_id=run_id,
            catalog_id=catalog_id,
            version=version,
            status="rolled_back",
            row_count=count_records(self.connection, prefix),
            integrity=integrity,
        )

    # -- history ---------------------------------------------------------
    def history(self, catalog_id: str | None = None) -> list[dict[str, Any]]:
        query = f"SELECT * FROM {RUN_TABLE}"
        parameters: tuple[Any, ...] = ()
        if catalog_id is not None:
            query += " WHERE catalog_id=?"
            parameters = (catalog_id,)
        query += " ORDER BY started_at"
        cursor = self.connection.execute(query, parameters)
        columns = [description[0] for description in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def issues_for(self, run_id: str) -> list[dict[str, Any]]:
        cursor = self.connection.execute(
            f"SELECT row_number, field, severity, message FROM {ISSUE_TABLE} "
            "WHERE run_id=? ORDER BY id", (run_id,),
        )
        return [
            {"row_number": r[0], "field": r[1], "severity": r[2], "message": r[3]}
            for r in cursor.fetchall()
        ]

    # -- helpers ---------------------------------------------------------
    def _resolve_adapter(
        self, adapter_id: str | None, columns: Iterable[str], manufacturer: str | None,
    ) -> ManufacturerAdapter:
        if adapter_id is not None:
            return self.adapters.get(adapter_id)
        discovered = self.adapters.discover(columns, manufacturer=manufacturer)
        if discovered is None:
            raise MappingError(
                "no adapter recognized these columns; supply adapter_id explicitly. "
                f"Column scores: {self.adapters.score_all(columns)}"
            )
        return discovered[0]

    def _resolve_mapping(
        self,
        adapter: ManufacturerAdapter,
        columns: Iterable[str],
        mapping: Mapping[str, str] | None,
    ) -> dict[str, str]:
        columns = list(columns)
        resolved = dict(adapter.default_mapping(columns))
        if mapping:
            available = {str(column).strip().lower(): str(column) for column in columns}
            for canonical, source_column in mapping.items():
                actual = available.get(str(source_column).strip().lower())
                if actual is None:
                    raise MappingError(
                        f"mapping for {canonical!r} references unknown column "
                        f"{source_column!r}; available: {columns}"
                    )
                resolved[canonical] = actual
        return resolved

    @staticmethod
    def _default_prefix(catalog_id: str, version: str = "1") -> str:
        """Physical table prefix for a catalog version.

        Version 1 keeps the bare ``<catalog_id>_`` prefix so the common case
        stays readable. Later versions get a version-qualified prefix, which
        means a version bump is additive by default: the previous version's
        rows stay on disk, so a project that selected from them keeps working
        and keeps its provenance.
        """
        if version in ("", "1", None):
            return f"{catalog_id}_"
        safe = "".join(ch if ch.isalnum() else "_" for ch in str(version))
        return f"{catalog_id}_v{safe}_"

    def _stamp_provenance(
        self, plan: "ImportPlan", run_id: str,
    ) -> list[CanonicalEquipment]:
        """Finalize each record's provenance with the real run identity.

        Planning records provenance as ``planned``/``pending`` because the run
        id does not exist yet. Before the rows are written, the status and run
        id are filled in so the stored row can always be traced back to the
        import that produced it.
        """
        invalid_rows = {
            issue.row_number for issue in plan.issues
            if issue.severity is IssueSeverity.ERROR and issue.row_number is not None
        }
        stamped: list[CanonicalEquipment] = []
        for record in plan.records:
            provenance = record.provenance
            if provenance is not None:
                row_number = provenance.row_number
                provenance = replace(
                    provenance,
                    import_status=STATUS_IMPORTED,
                    import_run_id=run_id,
                    validation_status=(
                        "invalid" if row_number in invalid_rows else "valid"
                    ),
                )
            stamped.append(CanonicalEquipment(
                values=dict(record.values),
                extensions=dict(record.extensions),
                provenance=provenance,
                original=dict(record.original),
            ))
        return stamped

    def _detect_duplicates(
        self, records: Iterable[CanonicalEquipment], prefix: str,
        catalog_id: str | None = None,
    ) -> list[DuplicateFinding]:
        findings: list[DuplicateFinding] = []
        seen_ids: dict[str, list[int]] = {}
        seen_models: dict[tuple[str, str], list[int]] = {}
        for record in records:
            row_number = record.provenance.row_number if record.provenance else None
            equipment_id = record.values.get("equipment_id")
            if equipment_id:
                seen_ids.setdefault(str(equipment_id), []).append(row_number or 0)
            model_key = (
                str(record.values.get("manufacturer") or "").lower(),
                str(record.values.get("model") or "").lower(),
            )
            if model_key[1]:
                seen_models.setdefault(model_key, []).append(row_number or 0)
        for equipment_id, rows in seen_ids.items():
            if len(rows) > 1:
                findings.append(DuplicateFinding(
                    equipment_id=equipment_id, model=None,
                    reason=f"equipment_id {equipment_id!r} appears {len(rows)} times",
                    row_numbers=tuple(rows),
                ))
        for (manufacturer, model), rows in seen_models.items():
            if len(rows) > 1:
                findings.append(DuplicateFinding(
                    equipment_id=None, model=model,
                    reason=(
                        f"model {model!r} from {manufacturer or 'unknown manufacturer'} "
                        f"appears {len(rows)} times"
                    ),
                    row_numbers=tuple(rows),
                ))
        # Collision against rows stored by *other* catalogs. Rows under this
        # catalog's own prefix are expected to be replaced by this import, so
        # they are deliberately not treated as duplicates -- that is what makes
        # re-importing the same file idempotent.
        for entry in self.registry.list(latest_only=False):
            # Same catalog, any version: rows are being replaced, not duplicated.
            if entry.table_prefix == prefix or (
                catalog_id is not None and entry.catalog_id == catalog_id
            ):
                continue
            equipment_table = table_name(entry.table_prefix, "equipment")
            if not table_exists(self.connection, equipment_table):
                continue
            stored_columns = {
                str(row[1]).lower()
                for row in self.connection.execute(
                    f'PRAGMA table_info("{equipment_table}")'
                )
            }
            existing_ids: set[str] = set()
            if "equipment_id" in stored_columns:
                existing_ids = {
                    str(row[0]).lower()
                    for row in self.connection.execute(
                        f'SELECT equipment_id FROM "{equipment_table}" '
                        "WHERE equipment_id IS NOT NULL"
                    )
                }
            model_column = (
                "model" if "model" in stored_columns
                else "system_model" if "system_model" in stored_columns
                else None
            )
            existing_models: set[str] = set()
            if model_column is not None:
                existing_models = {
                    str(row[0]).lower()
                    for row in self.connection.execute(
                        f'SELECT "{model_column}" FROM "{equipment_table}" '
                        f'WHERE "{model_column}" IS NOT NULL'
                    )
                }
            for equipment_id, rows in seen_ids.items():
                if equipment_id.lower() in existing_ids:
                    findings.append(DuplicateFinding(
                        equipment_id=equipment_id, model=None,
                        reason=(
                            f"equipment_id {equipment_id!r} already stored by catalog "
                            f"{entry.catalog_id!r}"
                        ),
                        row_numbers=tuple(rows),
                    ))
            for (manufacturer, model), rows in seen_models.items():
                if model in existing_models:
                    findings.append(DuplicateFinding(
                        equipment_id=None, model=model,
                        reason=(
                            f"model {model!r} from {manufacturer or 'unknown manufacturer'} "
                            f"already stored by catalog {entry.catalog_id!r}"
                        ),
                        row_numbers=tuple(rows),
                    ))
        return findings

    def _record_issues(self, run_id: str, issues: Iterable[ValidationIssue]) -> None:
        self.connection.executemany(
            f"INSERT INTO {ISSUE_TABLE} (run_id, row_number, field, severity, message) "
            "VALUES (?,?,?,?,?)",
            [
                (run_id, issue.row_number, issue.field, str(issue.severity), issue.message)
                for issue in issues
            ],
        )

    def _record_snapshot(self, run_id: str, snapshot: Mapping[str, list[dict[str, Any]]]) -> None:
        rows = [
            (run_id, name, json.dumps(payload))
            for name, payload in snapshot.items() if payload
        ]
        if rows:
            self.connection.executemany(
                f"INSERT OR REPLACE INTO {SNAPSHOT_TABLE} "
                "(run_id, table_name, payload_json) VALUES (?,?,?)",
                rows,
            )

    def _load_snapshot(self, run_id: str) -> dict[str, list[dict[str, Any]]]:
        cursor = self.connection.execute(
            f"SELECT table_name, payload_json FROM {SNAPSHOT_TABLE} WHERE run_id=?",
            (run_id,),
        )
        return {name: json.loads(payload) for name, payload in cursor.fetchall()}

    def _record_failure(self, run_id: str, plan: ImportPlan, started: str,
                        error: str) -> None:
        try:
            self.connection.execute(
                f"INSERT OR REPLACE INTO {RUN_TABLE} (run_id, catalog_id, version, "
                "adapter_id, table_prefix, source_path, source_sha256, source_document, "
                "importer_version, started_at, finished_at, status, row_count, error) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id, plan.catalog_id, plan.catalog_version, plan.adapter_id,
                    plan.table_prefix, plan.source_path, plan.source_sha256,
                    plan.source_document, self.importer_version, started, utc_now(),
                    STATUS_FAILED, len(plan.records), error,
                ),
            )
            self.connection.commit()
        except sqlite3.Error:  # pragma: no cover - best effort only
            pass


def load_canonical_catalog(
    connection: sqlite3.Connection, prefix: str, *, catalog_id: str | None = None,
) -> list[CanonicalEquipment]:
    """Convenience wrapper around :func:`catalog.storage.read_records`."""
    return read_records(connection, prefix, catalog_id=catalog_id)
