from __future__ import annotations

import json
from pathlib import Path

from duct_design import reference_extraction as extractor


def test_classifier_routes_pages_to_expected_catalogs():
    found = extractor._classify(
        "Rectangular duct friction tables and 90 degree elbow turning vane coefficients"
    )
    assert "friction/rectangular_duct.json" in found
    assert "fittings/elbows.json" in found


def test_extractor_writes_review_candidates_and_source_registry(tmp_path, monkeypatch):
    input_dir = tmp_path / "books"
    input_dir.mkdir()
    pdf = input_dir / "smacna.pdf"
    pdf.write_bytes(b"test fixture bytes")
    output_dir = tmp_path / "engineering"

    source = extractor.PdfSource(
        path=pdf,
        relative_path="smacna.pdf",
        sha256="a" * 64,
        title="SMACNA Test Reference",
        author="SMACNA",
        page_count=2,
    )
    candidate = {
        "candidate_id": "candidate-1",
        "source_id": "source-1",
        "source_file": "smacna.pdf",
        "source_sha256": "a" * 64,
        "document_title": "SMACNA Test Reference",
        "pdf_page": 2,
        "printed_page_hint": "14.6",
        "catalog": "friction/round_duct.json",
        "review_status": "NEEDS_ENGINEERING_REVIEW",
        "extraction_method": "pymupdf_text",
        "candidate_kind": "table",
        "table_index": 1,
        "table_title_hint": "Round duct friction",
        "rows": [["Airflow", "Diameter", "Friction"], ["1000", "12", "0.08"]],
        "evidence_text": "Round duct friction table",
    }
    monkeypatch.setattr(
        extractor,
        "_extract_pdf",
        lambda *_args, **_kwargs: (source, [candidate]),
    )

    summary = extractor.extract_reference_library(input_dir, output_dir)

    assert summary == {
        "pdf_files_found": 1,
        "pdf_files_ingested": 1,
        "pdf_files_failed": 0,
        "catalogs_written": len(extractor.CATALOGS),
        "candidates_written": 1,
    }

    catalog = json.loads((output_dir / "friction/round_duct.json").read_text())
    assert catalog["records"] == []
    assert catalog["candidates"][0]["rows"][1] == ["1000", "12", "0.08"]
    assert catalog["candidates"][0]["review_status"] == "NEEDS_ENGINEERING_REVIEW"

    registry = json.loads((output_dir / "sources/source_registry.json").read_text())
    assert registry["sources"][0]["title"] == "SMACNA Test Reference"
    assert registry["sources"][0]["sha256"] == "a" * 64
