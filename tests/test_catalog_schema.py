"""Canonical schema contract tests."""
from __future__ import annotations

import pytest

from catalog.errors import CatalogSchemaError
from catalog.schema import (
    CANONICAL_FIELDS,
    FIELD_INDEX,
    INCH_FIELDS,
    OPTIONAL_FIELDS,
    REQUIRED_FIELDS,
    CanonicalEquipment,
    CatalogProvenance,
    FieldStatus,
    FieldType,
    IssueSeverity,
    coerce_record,
    describe_schema,
    has_errors,
    validate_record,
)


def _valid_values(**overrides):
    values = {
        "equipment_id": "test:AU-24K",
        "manufacturer": "Aurora",
        "model": "AU-24K",
        "category": "duct_split",
        "source_document": "Aurora 2024 Catalogue",
        "total_capacity_btuh": 24000.0,
        "sensible_capacity_btuh": 16800.0,
        "airflow_cfm": 800.0,
    }
    values.update(overrides)
    return values


def test_schema_declares_required_optional_and_extension_statuses():
    statuses = {spec.status for spec in CANONICAL_FIELDS}
    assert FieldStatus.REQUIRED in statuses
    assert FieldStatus.OPTIONAL in statuses
    assert set(REQUIRED_FIELDS) == {
        "equipment_id", "manufacturer", "model", "category", "source_document",
    }
    assert set(REQUIRED_FIELDS).isdisjoint(OPTIONAL_FIELDS)


def test_every_field_declares_a_type_and_units_where_meaningful():
    for spec in CANONICAL_FIELDS:
        assert spec.type is not None
        if spec.name.endswith(("_btuh", "_cfm", "_inwg", "_kg", "_v", "_hz", "_w")):
            assert spec.unit, f"{spec.name} must declare a unit"


def test_inch_fields_are_declared_once_and_are_strings():
    assert INCH_FIELDS <= set(FIELD_INDEX)
    for name in INCH_FIELDS:
        assert FIELD_INDEX[name].type is FieldType.STRING


def test_coerce_record_rejects_unknown_fields():
    with pytest.raises(CatalogSchemaError):
        coerce_record(_valid_values(not_a_field=1))


def test_coerce_record_canonicalizes_inch_fields():
    record = coerce_record(_valid_values(liquid_line_in="3/8\u201d"))
    assert record.values["liquid_line_in"] == "3/8"


def test_validate_record_accepts_a_complete_record():
    record = coerce_record(_valid_values())
    assert validate_record(record) == []
    assert record.missing_required == ()
    assert not has_errors(validate_record(record))


def test_validate_record_errors_on_each_missing_required_field():
    record = coerce_record({"model": "AU-24K"})
    issues = validate_record(record)
    missing = {issue.field for issue in issues if issue.severity is IssueSeverity.ERROR}
    assert set(REQUIRED_FIELDS) - {"model"} <= missing


def test_validate_record_errors_when_sensible_exceeds_total():
    record = coerce_record(_valid_values(
        total_capacity_btuh=20000.0, sensible_capacity_btuh=24000.0,
    ))
    issues = validate_record(record)
    assert any("sensible" in issue.message.lower() for issue in issues)


def test_validate_record_warns_on_zero_where_zero_is_meaningless():
    record = coerce_record(_valid_values(airflow_cfm=0))
    issues = validate_record(record)
    assert any(issue.severity is IssueSeverity.WARNING for issue in issues)


def test_missing_reports_absent_optional_fields_without_inventing_values():
    record = coerce_record(_valid_values())
    assert "refrigerant" in record.missing
    assert "refrigerant" not in record.values


def test_provenance_is_never_overwritten_by_with_provenance():
    original = CatalogProvenance(
        catalog_id="aurora", manufacturer="Aurora", catalog_name="Aurora",
        catalog_version="1", source_path="/tmp/aurora.csv",
        source_sha256="a" * 64, source_document="Aurora 2024",
        imported_at="2024-01-01T00:00:00Z", importer_version="1.0.0",
        adapter_id="generic", row_number=2, import_status="imported",
        validation_status="valid", import_run_id="run-1",
    )
    record = CanonicalEquipment(values=_valid_values(), provenance=original)
    replacement = CatalogProvenance(
        catalog_id="other", manufacturer="Other", catalog_name="Other",
        catalog_version="9", source_path="/tmp/other.csv",
        source_sha256="b" * 64, source_document="Other",
        imported_at="2024-02-01T00:00:00Z", importer_version="1.0.0",
        adapter_id="generic", row_number=9, import_status="imported",
        validation_status="valid", import_run_id="run-2",
    )
    assert record.with_provenance(replacement).provenance == original


def test_provenance_carries_full_audit_trail():
    provenance = CatalogProvenance(
        catalog_id="aurora", manufacturer="Aurora", catalog_name="Aurora",
        catalog_version="2", source_path="/tmp/aurora.csv",
        source_sha256="c" * 64, source_document="Aurora 2024",
        imported_at="2024-01-01T00:00:00Z", importer_version="1.0.0",
        adapter_id="generic", row_number=3, import_status="imported",
        validation_status="valid", import_run_id="run-3",
    )
    payload = provenance.as_dict()
    for key in (
        "catalog_id", "manufacturer", "catalog_name", "catalog_version",
        "source_path", "source_sha256", "source_document", "imported_at",
        "importer_version", "adapter_id", "row_number", "import_status",
        "validation_status", "import_run_id",
    ):
        assert payload[key] not in (None, "")


def test_describe_schema_is_json_ready():
    described = describe_schema()
    assert len(described) == len(CANONICAL_FIELDS)
    assert {"name", "type", "status"} <= set(described[0])
