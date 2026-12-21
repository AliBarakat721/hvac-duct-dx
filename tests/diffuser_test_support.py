"""Test fixtures for workflows that need a deliberately approved diffuser catalog."""
from __future__ import annotations

import hashlib
import json

from diffuser_catalog_records import operating_points
from diffuser_selection.service import (
    DiffuserCatalog,
    DiffuserCatalogRegistry,
    DiffuserSelectionService,
)


def approved_test_diffuser_service() -> DiffuserSelectionService:
    """Build test-only verified data; this is not a production catalog override."""
    records = []
    for point in operating_points():
        record = dict(point.__dict__)
        # Integration tests exercise allocation/dependency behavior, not the
        # supplier-verification gate. Mark only the fixture copy as approved.
        record["verification_status"] = "verified"
        record["automatic_selection_approved"] = True
        record["family_engine_approved"] = True
        record["nc_basis_verified"] = True
        record["throw_basis_verified"] = True
        if record.get("family") in {"3SCD", "4SCD"}:
            record["directional_flow_cfm_each"] = record.get("airflow_cfm")
        if record.get("catalog_ak_raw_ft2") is not None:
            record["calculator_ak_ft2"] = record["catalog_ak_raw_ft2"]
        records.append(record)
    catalog = DiffuserCatalog(
        catalog_id="approved_test_diffusers",
        manufacturer="Test fixture only",
        version="1",
        records=tuple(records),
        source_file="tests/diffuser_test_support.py",
        source_sha256=hashlib.sha256(
            json.dumps(records, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest(),
    )
    return DiffuserSelectionService(DiffuserCatalogRegistry((catalog,)))
