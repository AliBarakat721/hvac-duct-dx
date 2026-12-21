"""Catalog management: canonical schema, registry, generic import engine.

Public surface::

    from catalog import (
        CatalogRegistry, ImportEngine, default_adapter_registry,
        CanonicalEquipment, CANONICAL_FIELDS, validate_record,
    )

The package has no Qt, no UI, and no manufacturer-specific assumptions in its
core. Manufacturer knowledge lives only in :mod:`catalog.adapters`.
"""
from __future__ import annotations

from .adapters import (
    AdapterContext,
    AdapterRegistry,
    AlAndalosiaAdapter,
    CarrierAdapter,
    ManufacturerAdapter,
    MiracoAdapter,
    default_adapter_registry,
)
from .approval import (
    CatalogApprovalError,
    CatalogApprovalLedger,
    dataset_fingerprint,
    source_bytes_sha256,
)
from .errors import (
    CatalogError,
    CatalogImportError,
    CatalogRegistryError,
    CatalogSchemaError,
    CatalogValidationError,
    DuplicateCatalogError,
    MappingError,
    SourceFormatError,
)
from .import_engine import (
    IMPORTER_VERSION,
    DuplicateFinding,
    ImportEngine,
    ImportPlan,
    ImportResult,
    load_canonical_catalog,
)
from .readers import SourceInspection, detect_format, inspect_source, read_rows, sha256_file
from .registry import (
    CatalogEntry,
    CatalogRegistry,
    InMemoryRegistryStore,
    JsonRegistryStore,
    RegistryStore,
    SqliteRegistryStore,
)
from .schema import (
    CANONICAL_FIELDS,
    FIELD_INDEX,
    OPTIONAL_FIELDS,
    REQUIRED_FIELDS,
    CanonicalEquipment,
    CatalogProvenance,
    FieldSpec,
    FieldStatus,
    FieldType,
    IssueSeverity,
    ValidationIssue,
    coerce_record,
    describe_schema,
    has_errors,
    validate_record,
)
from .storage import (
    WriteResult,
    clear_catalog_rows,
    count_records,
    ensure_tables,
    read_records,
    snapshot_rows,
    table_name,
    write_records,
)

__all__ = [
    "AdapterContext",
    "CatalogApprovalError",
    "CatalogApprovalLedger",
    "AdapterRegistry",
    "AlAndalosiaAdapter",
    "CANONICAL_FIELDS",
    "CanonicalEquipment",
    "CarrierAdapter",
    "CatalogEntry",
    "CatalogError",
    "CatalogImportError",
    "CatalogProvenance",
    "CatalogRegistry",
    "CatalogRegistryError",
    "CatalogSchemaError",
    "CatalogValidationError",
    "DuplicateCatalogError",
    "DuplicateFinding",
    "FIELD_INDEX",
    "FieldSpec",
    "FieldStatus",
    "FieldType",
    "IMPORTER_VERSION",
    "ImportEngine",
    "ImportPlan",
    "ImportResult",
    "InMemoryRegistryStore",
    "IssueSeverity",
    "JsonRegistryStore",
    "ManufacturerAdapter",
    "MappingError",
    "MiracoAdapter",
    "OPTIONAL_FIELDS",
    "REQUIRED_FIELDS",
    "RegistryStore",
    "SourceFormatError",
    "SourceInspection",
    "SqliteRegistryStore",
    "ValidationIssue",
    "WriteResult",
    "clear_catalog_rows",
    "coerce_record",
    "count_records",
    "dataset_fingerprint",
    "source_bytes_sha256",
    "default_adapter_registry",
    "describe_schema",
    "detect_format",
    "ensure_tables",
    "has_errors",
    "inspect_source",
    "load_canonical_catalog",
    "read_records",
    "read_rows",
    "sha256_file",
    "snapshot_rows",
    "table_name",
    "validate_record",
    "write_records",
]
