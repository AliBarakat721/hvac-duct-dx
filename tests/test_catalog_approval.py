from __future__ import annotations

import hashlib
import sqlite3

import pytest

from catalog.approval import (
    CatalogApprovalError,
    CatalogApprovalLedger,
    dataset_fingerprint,
)


def _ledger():
    connection = sqlite3.connect(":memory:")
    return connection, CatalogApprovalLedger(connection)


def _source():
    dataset = {"catalog_id": "demo", "operating_points": [{"flow": 400}]}
    return {
        "catalog_id": "demo",
        "source_revision": "rev-A",
        "source_bytes": b"exact source archive revision A",
        "dataset": dataset,
        "actor": "catalog-owner",
    }


def _supplier(ledger, source):
    return ledger.record_supplier_verification(
        **source,
        family="square_scd1_scd2_supply",
        supplier_name="Al-Andalosia",
        supplier_reference="SUP-EMAIL-2026-01",
        supplier_revision="Controlled PDF Rev A",
        test_basis="Manufacturer test report reference MFR-TEST-01",
        definitions_confirmed=(
            "Total pressure definition",
            "NC rating basis",
            "Throw terminal velocity basis",
        ),
        evidence_refs=("evidence/supplier-confirmation.pdf",),
    )


def test_dataset_fingerprint_is_deterministic_and_sensitive_to_changes():
    original = {"b": 2, "a": [1, 3]}
    assert dataset_fingerprint(original) == dataset_fingerprint({"a": [1, 3], "b": 2})
    assert dataset_fingerprint(original) != dataset_fingerprint({"a": [1, 4], "b": 2})


def test_family_requires_supplier_verification_before_engineering_approval():
    connection, ledger = _ledger()
    source = _source()
    ledger.register_source_revision(**source)

    with pytest.raises(CatalogApprovalError, match="supplier verification"):
        ledger.approve_family(
            catalog_id=source["catalog_id"],
            family="square_scd1_scd2_supply",
            source_revision=source["source_revision"],
            source_bytes=source["source_bytes"],
            dataset=source["dataset"],
            approver="HVAC reviewer",
            rationale="Reviewed against the controlled manufacturer test basis.",
            evidence_refs=("evidence/engineering-review.pdf",),
        )
    connection.close()


def test_automatic_selection_requires_both_approval_stages_and_exact_source():
    connection, ledger = _ledger()
    source = _source()
    ledger.register_source_revision(**source)
    _supplier(ledger, source)

    args = {
        "catalog_id": source["catalog_id"],
        "family": "square_scd1_scd2_supply",
        "source_revision": source["source_revision"],
        "source_bytes": source["source_bytes"],
        "dataset": source["dataset"],
    }
    assert not ledger.is_approved_for_selection(**args)

    ledger.approve_family(
        **args,
        approver="Independent HVAC approver",
        rationale="Family performance definitions and source rows reviewed.",
        evidence_refs=("evidence/family-approval.pdf",),
    )
    assert ledger.is_approved_for_selection(**args)
    assert not ledger.is_approved_for_selection(
        **{**args, "dataset": {"catalog_id": "demo", "operating_points": [{"flow": 401}]}}
    )
    connection.close()


def test_source_change_invalidates_active_family_approval():
    connection, ledger = _ledger()
    source = _source()
    ledger.register_source_revision(**source)
    _supplier(ledger, source)
    args = {
        "catalog_id": source["catalog_id"],
        "family": "square_scd1_scd2_supply",
        "source_revision": source["source_revision"],
        "source_bytes": source["source_bytes"],
        "dataset": source["dataset"],
    }
    ledger.approve_family(
        **args,
        approver="Independent HVAC approver",
        rationale="Approved exact source revision.",
        evidence_refs=("evidence/approval.pdf",),
    )
    assert ledger.is_approved_for_selection(**args)

    changed = {
        **source,
        "source_revision": "rev-B",
        "source_bytes": b"exact source archive revision B",
        "dataset": {"catalog_id": "demo", "operating_points": [{"flow": 401}]},
        "actor": "catalog-owner",
    }
    assert ledger.register_source_revision(**changed)
    assert not ledger.is_approved_for_selection(**args)
    events = ledger.audit_events(catalog_id="demo")
    assert events[-1]["event_type"] == "source_changed"
    assert events[-1]["detail"]["invalidated_families"] == ["square_scd1_scd2_supply"]
    connection.close()


def test_supplier_reverification_resets_family_engineering_approval():
    connection, ledger = _ledger()
    source = _source()
    ledger.register_source_revision(**source)
    _supplier(ledger, source)
    args = {
        "catalog_id": source["catalog_id"],
        "family": "square_scd1_scd2_supply",
        "source_revision": source["source_revision"],
        "source_bytes": source["source_bytes"],
        "dataset": source["dataset"],
    }
    ledger.approve_family(
        **args,
        approver="Independent HVAC approver",
        rationale="Initial approval.",
        evidence_refs=("evidence/approval.pdf",),
    )
    assert ledger.is_approved_for_selection(**args)

    _supplier(ledger, source)
    assert not ledger.is_approved_for_selection(**args)
    connection.close()


def test_missing_supplier_evidence_fails_closed():
    connection, ledger = _ledger()
    source = _source()
    ledger.register_source_revision(**source)
    with pytest.raises(CatalogApprovalError, match="evidence reference"):
        ledger.record_supplier_verification(
            **source,
            family="round_ccd_supply",
            supplier_name="Al-Andalosia",
            supplier_reference="SUP-1",
            supplier_revision="Rev A",
            test_basis="Test basis",
            definitions_confirmed=("Throw basis",),
            evidence_refs=(),
        )
    connection.close()


def test_audit_chain_is_hash_linked_and_append_only():
    connection, ledger = _ledger()
    source = _source()
    ledger.register_source_revision(**source)
    _supplier(ledger, source)

    assert ledger.verify_audit_chain()
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        connection.execute("DELETE FROM catalog_approval_audit")
    connection.close()

def test_source_change_invalidates_supplier_verification_before_family_approval():
    connection, ledger = _ledger()
    source = _source()
    ledger.register_source_revision(**source)
    _supplier(ledger, source)

    changed = {
        **source,
        "source_revision": "rev-B",
        "source_bytes": b"another source archive revision B",
        "dataset": {
            "catalog_id": "demo",
            "operating_points": [{"flow": 401}],
        },
        "actor": "catalog-owner",
    }
    assert ledger.register_source_revision(**changed)
    events = ledger.audit_events(catalog_id="demo")
    assert events[-1]["event_type"] == "source_changed"
    assert events[-1]["detail"]["invalidated_families"] == ["square_scd1_scd2_supply"]
    connection.close()




def test_family_approval_rejects_same_actor_even_with_case_variation():
    connection, ledger = _ledger()
    source = _source()
    ledger.register_source_revision(**source)
    _supplier(ledger, source)
    with pytest.raises(CatalogApprovalError, match="different person"):
        ledger.approve_family(
            catalog_id=source["catalog_id"],
            family="square_scd1_scd2_supply",
            source_revision=source["source_revision"],
            source_bytes=source["source_bytes"],
            dataset=source["dataset"],
            approver=" CATALOG-OWNER ",
            rationale="Attempted self-approval.",
            evidence_refs=("evidence/engineering-review.pdf",),
        )
    connection.close()


def test_source_sha256_is_computed_from_exact_bytes_not_caller_supplied_digest():
    from catalog.approval import source_bytes_sha256

    payload = b"manufacturer-controlled source archive"
    assert source_bytes_sha256(payload) == hashlib.sha256(payload).hexdigest()
    with pytest.raises(CatalogApprovalError, match="source_bytes"):
        source_bytes_sha256("a" * 64)  # type: ignore[arg-type]



def test_ledger_uses_same_database_connection_without_changing_row_factory():
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE application_state (value TEXT)")
    connection.execute("INSERT INTO application_state VALUES ('uncommitted')")
    original_factory = connection.row_factory
    ledger = CatalogApprovalLedger(connection)
    assert connection.row_factory is original_factory
    tables = {
        row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    assert {
        "catalog_source_revision",
        "catalog_family_approval",
        "catalog_approval_audit",
    }.issubset(tables)
    assert ledger.verify_audit_chain()
    source = _source()
    ledger.register_source_revision(**source)
    assert connection.in_transaction
    connection.rollback()
    assert connection.execute(
        "SELECT COUNT(*) FROM application_state"
    ).fetchone()[0] == 0
    connection.close()
