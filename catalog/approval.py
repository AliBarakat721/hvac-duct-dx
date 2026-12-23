"""Traceable supplier and family-engineering approval ledger for catalogs.

The ledger stores approvals against an exact source revision, archive SHA-256,
and normalized dataset fingerprint. Any source change invalidates prior release
approvals. Audit events are append-only and hash chained.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterable, Iterator, Mapping

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SOURCE_TABLE = "catalog_source_revision"
_APPROVAL_TABLE = "catalog_family_approval"
_AUDIT_TABLE = "catalog_approval_audit"


class CatalogApprovalError(ValueError):
    """Raised when an approval cannot be safely recorded or used."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def dataset_fingerprint(dataset: Mapping[str, Any]) -> str:
    """Return a deterministic SHA-256 for the complete normalized dataset."""
    encoded = json.dumps(
        dataset, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _digest(value: str, field: str) -> str:
    normalized = str(value or "").strip().lower()
    if not _SHA256.fullmatch(normalized):
        raise CatalogApprovalError(f"{field} must be a 64-character SHA-256 hex digest")
    return normalized


def source_bytes_sha256(source_bytes: bytes) -> str:
    """Hash exact source archive/document bytes; never trust a supplied digest."""
    if not isinstance(source_bytes, bytes) or not source_bytes:
        raise CatalogApprovalError("source_bytes must contain the exact non-empty source bytes")
    return hashlib.sha256(source_bytes).hexdigest()


def _required_text(value: str, field: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise CatalogApprovalError(f"{field} is required")
    return normalized


def _evidence(values: Iterable[str]) -> list[str]:
    if isinstance(values, (str, bytes)):
        raise CatalogApprovalError("evidence and confirmation values must be a collection, not one string")
    result = sorted({str(value).strip() for value in values if str(value).strip()})
    if not result:
        raise CatalogApprovalError("at least one evidence reference is required")
    return result


class CatalogApprovalLedger:
    """SQLite-backed approval state and append-only audit history.

    The caller owns the SQLite connection and its lifecycle. Approval records
    are scoped to a family and exact source fingerprint; there is no global
    catalog approval shortcut.
    """

    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection
        self.ensure_schema()

    def _execute(self, sql: str, parameters: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        """Use named rows without changing the caller's connection row factory."""
        cursor = self.connection.cursor()
        cursor.row_factory = sqlite3.Row
        cursor.execute(sql, parameters)
        return cursor

    def ensure_schema(self) -> None:
        """Create additive tables without committing the caller's transaction."""
        statements = (
            f"""CREATE TABLE IF NOT EXISTS {_SOURCE_TABLE} (
                catalog_id TEXT PRIMARY KEY,
                source_revision TEXT NOT NULL,
                source_sha256 TEXT NOT NULL,
                dataset_fingerprint TEXT NOT NULL,
                source_bytes BLOB,
                updated_at TEXT NOT NULL
            )""",
            f"""CREATE TABLE IF NOT EXISTS {_APPROVAL_TABLE} (
                approval_id INTEGER PRIMARY KEY AUTOINCREMENT,
                catalog_id TEXT NOT NULL,
                family TEXT NOT NULL,
                source_revision TEXT NOT NULL,
                source_sha256 TEXT NOT NULL,
                dataset_fingerprint TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                supplier_verified INTEGER NOT NULL DEFAULT 0,
                supplier_name TEXT,
                supplier_reference TEXT,
                supplier_revision TEXT,
                supplier_test_basis TEXT,
                supplier_definitions_json TEXT NOT NULL DEFAULT '[]',
                supplier_evidence_json TEXT NOT NULL DEFAULT '[]',
                supplier_verified_by TEXT,
                supplier_verified_at TEXT,
                family_engine_approved INTEGER NOT NULL DEFAULT 0,
                approver TEXT,
                approval_rationale TEXT,
                approval_evidence_json TEXT NOT NULL DEFAULT '[]',
                approved_at TEXT,
                invalidated_at TEXT,
                invalidation_reason TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(catalog_id, family, source_revision, source_sha256, dataset_fingerprint)
            )""",
            f"""CREATE TABLE IF NOT EXISTS {_AUDIT_TABLE} (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                catalog_id TEXT NOT NULL,
                family TEXT,
                event_type TEXT NOT NULL,
                actor TEXT NOT NULL,
                recorded_at TEXT NOT NULL,
                source_revision TEXT,
                source_sha256 TEXT,
                dataset_fingerprint TEXT,
                detail_json TEXT NOT NULL,
                previous_event_hash TEXT NOT NULL,
                event_hash TEXT NOT NULL UNIQUE
            )""",
            f"""CREATE TRIGGER IF NOT EXISTS catalog_approval_audit_no_update
                BEFORE UPDATE ON {_AUDIT_TABLE}
                BEGIN SELECT RAISE(ABORT, 'catalog approval audit is append-only'); END""",
            f"""CREATE TRIGGER IF NOT EXISTS catalog_approval_audit_no_delete
                BEFORE DELETE ON {_AUDIT_TABLE}
                BEGIN SELECT RAISE(ABORT, 'catalog approval audit is append-only'); END""",
        )
        with self._transaction():
            for statement in statements:
                self.connection.execute(statement)
            columns = {
                row[1] for row in self.connection.execute(
                    f"PRAGMA table_info({_SOURCE_TABLE})"
                ).fetchall()
            }
            if "source_bytes" not in columns:
                self.connection.execute(
                    f"ALTER TABLE {_SOURCE_TABLE} ADD COLUMN source_bytes BLOB"
                )

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        """Keep ledger writes atomic without committing an outer app transaction."""
        cursor = self.connection.cursor()
        cursor.execute("SAVEPOINT catalog_approval_ledger")
        try:
            yield
            cursor.execute("RELEASE SAVEPOINT catalog_approval_ledger")
        except Exception:
            cursor.execute("ROLLBACK TO SAVEPOINT catalog_approval_ledger")
            cursor.execute("RELEASE SAVEPOINT catalog_approval_ledger")
            raise

    def _audit(
        self, *, catalog_id: str, family: str | None, event_type: str,
        actor: str, source_revision: str | None, source_sha256: str | None,
        fingerprint: str | None, detail: Mapping[str, Any],
    ) -> None:
        previous = self._execute(
            f"SELECT event_hash FROM {_AUDIT_TABLE} ORDER BY event_id DESC LIMIT 1"
        ).fetchone()
        previous_hash = previous["event_hash"] if previous else "0" * 64
        recorded_at = utc_now()
        payload = {
            "catalog_id": catalog_id, "family": family, "event_type": event_type,
            "actor": actor, "recorded_at": recorded_at,
            "source_revision": source_revision, "source_sha256": source_sha256,
            "dataset_fingerprint": fingerprint, "detail": dict(detail),
            "previous_event_hash": previous_hash,
        }
        canonical = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        event_hash = hashlib.sha256(canonical).hexdigest()
        self._execute(
            f"""INSERT INTO {_AUDIT_TABLE} (
                catalog_id, family, event_type, actor, recorded_at,
                source_revision, source_sha256, dataset_fingerprint,
                detail_json, previous_event_hash, event_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                catalog_id, family, event_type, actor, recorded_at,
                source_revision, source_sha256, fingerprint,
                json.dumps(dict(detail), ensure_ascii=False, sort_keys=True),
                previous_hash, event_hash,
            ),
        )

    def register_source_revision(
        self, *, catalog_id: str, source_revision: str, source_bytes: bytes,
        dataset: Mapping[str, Any], actor: str,
    ) -> bool:
        """Register current source identity and invalidate approvals on drift.

        Returns True when the source identity changed. The archive digest and
        normalized dataset fingerprint are deliberately tracked separately.
        """
        catalog_id = _required_text(catalog_id, "catalog_id")
        source_revision = _required_text(source_revision, "source_revision")
        source_sha256 = source_bytes_sha256(source_bytes)
        fingerprint = dataset_fingerprint(dataset)
        actor = _required_text(actor, "actor")
        current = self._execute(
            f"SELECT * FROM {_SOURCE_TABLE} WHERE catalog_id=?", (catalog_id,)
        ).fetchone()
        identity = (source_revision, source_sha256, fingerprint)
        changed = current is not None and (
            current["source_revision"], current["source_sha256"],
            current["dataset_fingerprint"],
        ) != identity
        now = utc_now()
        with self._transaction():
            self._execute(
                f"""INSERT INTO {_SOURCE_TABLE} (
                    catalog_id, source_revision, source_sha256,
                    dataset_fingerprint, source_bytes, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(catalog_id) DO UPDATE SET
                    source_revision=excluded.source_revision,
                    source_sha256=excluded.source_sha256,
                    dataset_fingerprint=excluded.dataset_fingerprint,
                    source_bytes=excluded.source_bytes,
                    updated_at=excluded.updated_at""",
                (catalog_id, source_revision, source_sha256, fingerprint, sqlite3.Binary(source_bytes), now),
            )
            if changed:
                stale = self._execute(
                    f"""SELECT approval_id, family FROM {_APPROVAL_TABLE}
                    WHERE catalog_id=? AND status!='invalidated'
                    AND (supplier_verified=1 OR family_engine_approved=1)""", (catalog_id,)
                ).fetchall()
                self._execute(
                    f"""UPDATE {_APPROVAL_TABLE}
                    SET status='invalidated', invalidated_at=?, invalidation_reason=?,
                        family_engine_approved=0, updated_at=?
                    WHERE catalog_id=? AND status!='invalidated'
                      AND (supplier_verified=1 OR family_engine_approved=1)""",
                    (now, "source_revision_or_fingerprint_changed", now, catalog_id),
                )
                self._audit(
                    catalog_id=catalog_id, family=None, event_type="source_changed",
                    actor=actor, source_revision=source_revision,
                    source_sha256=source_sha256, fingerprint=fingerprint,
                    detail={
                        "previous_source_revision": current["source_revision"],
                        "previous_source_sha256": current["source_sha256"],
                        "previous_dataset_fingerprint": current["dataset_fingerprint"],
                        "invalidated_approval_ids": [row["approval_id"] for row in stale],
                        "invalidated_families": sorted({row["family"] for row in stale}),
                    },
                )
            elif current is None:
                self._audit(
                    catalog_id=catalog_id, family=None, event_type="source_registered",
                    actor=actor, source_revision=source_revision,
                    source_sha256=source_sha256, fingerprint=fingerprint,
                    detail={"status": "approval_required"},
                )
        return changed

    def _assert_current(
        self, *, catalog_id: str, source_revision: str,
        source_bytes: bytes | None, dataset: Mapping[str, Any],
    ) -> None:
        fingerprint = dataset_fingerprint(dataset)
        current = self._execute(
            f"SELECT * FROM {_SOURCE_TABLE} WHERE catalog_id=?", (catalog_id,)
        ).fetchone()
        if current is None:
            raise CatalogApprovalError(
                "approval source identity does not match the registered current revision"
            )
        if source_bytes is None:
            source_bytes = current["source_bytes"]
        if not isinstance(source_bytes, bytes) or not source_bytes:
            raise CatalogApprovalError(
                "exact source archive bytes are not stored in the application database"
            )
        source_sha256 = source_bytes_sha256(source_bytes)
        if (
            current["source_revision"], current["source_sha256"],
            current["dataset_fingerprint"],
        ) != (source_revision, source_sha256, fingerprint):
            raise CatalogApprovalError(
                "approval source identity does not match the registered current revision"
            )

    def is_source_registered(
        self, *, catalog_id: str, source_revision: str,
        dataset: Mapping[str, Any], source_bytes: bytes | None = None,
        expected_source_sha256: str | None = None,
    ) -> bool:
        """Verify the exact current source archive and normalized dataset without implying approval."""
        catalog_id = _required_text(catalog_id, "catalog_id")
        source_revision = _required_text(source_revision, "source_revision")
        row = self._execute(
            f"SELECT * FROM {_SOURCE_TABLE} WHERE catalog_id=?", (catalog_id,)
        ).fetchone()
        if row is None or row["source_revision"] != source_revision:
            return False
        registered_bytes = bytes(row["source_bytes"] or b"")
        candidate_bytes = registered_bytes if source_bytes is None else source_bytes
        if not candidate_bytes:
            return False
        return bool(
            source_bytes_sha256(candidate_bytes) == row["source_sha256"]
            and (
                expected_source_sha256 is None
                or row["source_sha256"] == _required_text(
                    expected_source_sha256, "expected_source_sha256"
                )
            )
            and dataset_fingerprint(dataset) == row["dataset_fingerprint"]
            and self.verify_audit_chain()
        )

    def record_supplier_verification(
        self, *, catalog_id: str, family: str, source_revision: str,
        source_bytes: bytes, dataset: Mapping[str, Any], supplier_name: str,
        supplier_reference: str, supplier_revision: str, test_basis: str,
        definitions_confirmed: Iterable[str], evidence_refs: Iterable[str],
        actor: str,
    ) -> int:
        """Record written supplier confirmation for one family and source."""
        catalog_id = _required_text(catalog_id, "catalog_id")
        family = _required_text(family, "family")
        actor = _required_text(actor, "actor")
        source_sha256 = source_bytes_sha256(source_bytes)
        fingerprint = dataset_fingerprint(dataset)
        supplier_name = _required_text(supplier_name, "supplier_name")
        supplier_reference = _required_text(supplier_reference, "supplier_reference")
        supplier_revision = _required_text(supplier_revision, "supplier_revision")
        test_basis = _required_text(test_basis, "test_basis")
        definitions = _evidence(definitions_confirmed)
        evidence = _evidence(evidence_refs)
        self._assert_current(
            catalog_id=catalog_id, source_revision=source_revision,
            source_bytes=source_bytes, dataset=dataset,
        )
        now = utc_now()
        with self._transaction():
            existing = self._execute(
                f"""SELECT approval_id FROM {_APPROVAL_TABLE}
                WHERE catalog_id=? AND family=? AND source_revision=?
                AND source_sha256=? AND dataset_fingerprint=?""",
                (catalog_id, family, source_revision, source_sha256, fingerprint),
            ).fetchone()
            if existing:
                approval_id = existing["approval_id"]
                self._execute(
                    f"""UPDATE {_APPROVAL_TABLE} SET
                    status='pending', supplier_verified=1, supplier_name=?,
                    supplier_reference=?, supplier_revision=?, supplier_test_basis=?,
                    supplier_definitions_json=?, supplier_evidence_json=?,
                    supplier_verified_by=?, supplier_verified_at=?,
                    family_engine_approved=0, approver=NULL, approval_rationale=NULL,
                    approval_evidence_json='[]', approved_at=NULL,
                    invalidated_at=NULL, invalidation_reason=NULL, updated_at=?
                    WHERE approval_id=?""",
                    (
                        supplier_name, supplier_reference, supplier_revision, test_basis,
                        json.dumps(definitions), json.dumps(evidence), actor, now,
                        now, approval_id,
                    ),
                )
            else:
                cursor = self._execute(
                    f"""INSERT INTO {_APPROVAL_TABLE} (
                    catalog_id, family, source_revision, source_sha256,
                    dataset_fingerprint, status, supplier_verified, supplier_name,
                    supplier_reference, supplier_revision, supplier_test_basis,
                    supplier_definitions_json, supplier_evidence_json,
                    supplier_verified_by, supplier_verified_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 'pending', 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        catalog_id, family, source_revision, source_sha256, fingerprint,
                        supplier_name, supplier_reference, supplier_revision, test_basis,
                        json.dumps(definitions), json.dumps(evidence), actor, now, now, now,
                    ),
                )
                approval_id = cursor.lastrowid
            self._audit(
                catalog_id=catalog_id, family=family,
                event_type="supplier_verified", actor=actor,
                source_revision=source_revision, source_sha256=source_sha256,
                fingerprint=fingerprint,
                detail={
                    "approval_id": approval_id, "supplier_name": supplier_name,
                    "supplier_reference": supplier_reference,
                    "supplier_revision": supplier_revision, "test_basis": test_basis,
                    "definitions_confirmed": definitions, "evidence_refs": evidence,
                    "engineering_approval_reset": True,
                },
            )
        return int(approval_id)

    def approve_family(
        self, *, catalog_id: str, family: str, source_revision: str,
        source_bytes: bytes, dataset: Mapping[str, Any], approver: str, rationale: str,
        evidence_refs: Iterable[str],
    ) -> int:
        """Record independent family-specific engineering approval."""
        catalog_id = _required_text(catalog_id, "catalog_id")
        family = _required_text(family, "family")
        approver = _required_text(approver, "approver")
        rationale = _required_text(rationale, "rationale")
        source_sha256 = source_bytes_sha256(source_bytes)
        fingerprint = dataset_fingerprint(dataset)
        evidence = _evidence(evidence_refs)
        self._assert_current(
            catalog_id=catalog_id, source_revision=source_revision,
            source_bytes=source_bytes, dataset=dataset,
        )
        row = self._execute(
            f"""SELECT * FROM {_APPROVAL_TABLE}
            WHERE catalog_id=? AND family=? AND source_revision=?
            AND source_sha256=? AND dataset_fingerprint=? AND supplier_verified=1""",
            (catalog_id, family, source_revision, source_sha256, fingerprint),
        ).fetchone()
        if row is None:
            raise CatalogApprovalError(
                "supplier verification for this exact family and source revision is required first"
            )
        supplier_actor = str(row["supplier_verified_by"] or "").strip().casefold()
        engineering_actor = approver.strip().casefold()
        if not supplier_actor or supplier_actor == engineering_actor:
            raise CatalogApprovalError(
                "family engineering approver must be a different person from supplier verifier"
            )
        now = utc_now()
        with self._transaction():
            self._execute(
                f"""UPDATE {_APPROVAL_TABLE} SET
                status='active', family_engine_approved=1, approver=?,
                approval_rationale=?, approval_evidence_json=?, approved_at=?,
                updated_at=? WHERE approval_id=?""",
                (approver, rationale, json.dumps(evidence), now, now, row["approval_id"]),
            )
            self._audit(
                catalog_id=catalog_id, family=family,
                event_type="family_engineering_approved", actor=approver,
                source_revision=source_revision, source_sha256=source_sha256,
                fingerprint=fingerprint,
                detail={
                    "approval_id": row["approval_id"], "rationale": rationale,
                    "evidence_refs": evidence,
                    "supplier_verification_event_required": True,
                },
            )
        return int(row["approval_id"])

    def is_approved_for_selection(
        self, *, catalog_id: str, family: str, source_revision: str,
        source_bytes: bytes | None, dataset: Mapping[str, Any],
    ) -> bool:
        """Fail closed using exact source bytes stored with the current DB revision."""
        fingerprint = dataset_fingerprint(dataset)
        try:
            self._assert_current(
                catalog_id=catalog_id, source_revision=source_revision,
                source_bytes=source_bytes, dataset=dataset,
            )
            current = self._execute(
                f"SELECT source_bytes FROM {_SOURCE_TABLE} WHERE catalog_id=?",
                (catalog_id,),
            ).fetchone()
            effective_bytes = source_bytes if source_bytes is not None else current["source_bytes"]
            source_sha256 = source_bytes_sha256(effective_bytes)
        except (CatalogApprovalError, TypeError, KeyError):
            return False
        row = self._execute(
            f"""SELECT 1 FROM {_APPROVAL_TABLE}
            WHERE catalog_id=? AND family=? AND source_revision=?
            AND source_sha256=? AND dataset_fingerprint=?
            AND status='active' AND supplier_verified=1
            AND family_engine_approved=1
            AND supplier_verified_at IS NOT NULL AND approved_at IS NOT NULL""",
            (catalog_id, family, source_revision, source_sha256, fingerprint),
        ).fetchone()
        return row is not None

    def family_statuses(
        self, *, catalog_id: str, families: Iterable[str],
    ) -> list[dict[str, Any]]:
        """Return current and invalidated approval metadata for the approval UI."""
        current = self._execute(
            f"SELECT * FROM {_SOURCE_TABLE} WHERE catalog_id=?", (catalog_id,)
        ).fetchone()
        statuses: list[dict[str, Any]] = []
        for family in sorted({_required_text(value, "family") for value in families}):
            row = self._execute(
                f"""SELECT * FROM {_APPROVAL_TABLE}
                WHERE catalog_id=? AND family=?
                ORDER BY approval_id DESC LIMIT 1""",
                (catalog_id, family),
            ).fetchone()
            is_current = bool(
                current is not None and row is not None
                and row["source_revision"] == current["source_revision"]
                and row["source_sha256"] == current["source_sha256"]
                and row["dataset_fingerprint"] == current["dataset_fingerprint"]
            )
            status = "not_registered" if row is None else str(row["status"])
            if row is not None and not is_current and status != "invalidated":
                status = "stale"
            statuses.append({
                "family": family,
                "status": status,
                "source_revision": row["source_revision"] if row else (
                    current["source_revision"] if current else None
                ),
                "source_sha256": row["source_sha256"] if row else (
                    current["source_sha256"] if current else None
                ),
                "dataset_fingerprint": row["dataset_fingerprint"] if row else (
                    current["dataset_fingerprint"] if current else None
                ),
                "supplier_verified": bool(row["supplier_verified"]) if row else False,
                "supplier_name": row["supplier_name"] if row else None,
                "supplier_reference": row["supplier_reference"] if row else None,
                "supplier_revision": row["supplier_revision"] if row else None,
                "supplier_test_basis": row["supplier_test_basis"] if row else None,
                "supplier_definitions": json.loads(row["supplier_definitions_json"]) if row else [],
                "supplier_evidence": json.loads(row["supplier_evidence_json"]) if row else [],
                "supplier_verified_by": row["supplier_verified_by"] if row else None,
                "supplier_verified_at": row["supplier_verified_at"] if row else None,
                "family_engine_approved": bool(row["family_engine_approved"]) if row else False,
                "approver": row["approver"] if row else None,
                "approval_rationale": row["approval_rationale"] if row else None,
                "approval_evidence": json.loads(row["approval_evidence_json"]) if row else [],
                "approved_at": row["approved_at"] if row else None,
                "invalidation_reason": row["invalidation_reason"] if row else None,
                "invalidated_at": row["invalidated_at"] if row else None,
                "automatic_selection_eligible": bool(
                    is_current and row is not None and row["status"] == "active"
                    and row["supplier_verified"] and row["family_engine_approved"]
                    and current["source_bytes"]
                ),
            })
        return statuses

    def audit_events(self, *, catalog_id: str | None = None) -> list[dict[str, Any]]:
        """Return audit events in append order for display/export."""
        if catalog_id is None:
            rows = self._execute(
                f"SELECT * FROM {_AUDIT_TABLE} ORDER BY event_id"
            ).fetchall()
        else:
            rows = self._execute(
                f"SELECT * FROM {_AUDIT_TABLE} WHERE catalog_id=? ORDER BY event_id",
                (catalog_id,),
            ).fetchall()
        return [
            {**dict(row), "detail": json.loads(row["detail_json"])}
            for row in rows
        ]

    def verify_audit_chain(self) -> bool:
        """Verify event hashes and previous-event links across the complete ledger."""
        previous = "0" * 64
        rows = self._execute(
            f"SELECT * FROM {_AUDIT_TABLE} ORDER BY event_id"
        ).fetchall()
        for row in rows:
            if row["previous_event_hash"] != previous:
                return False
            payload = {
                "catalog_id": row["catalog_id"], "family": row["family"],
                "event_type": row["event_type"], "actor": row["actor"],
                "recorded_at": row["recorded_at"],
                "source_revision": row["source_revision"],
                "source_sha256": row["source_sha256"],
                "dataset_fingerprint": row["dataset_fingerprint"],
                "detail": json.loads(row["detail_json"]),
                "previous_event_hash": previous,
            }
            canonical = json.dumps(
                payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
            calculated = hashlib.sha256(canonical).hexdigest()
            if calculated != row["event_hash"]:
                return False
            previous = calculated
        return True
