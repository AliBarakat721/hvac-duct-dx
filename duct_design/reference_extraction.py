"""Evidence-first extraction of HVAC engineering reference PDFs.

This module harvests PDF text and detectable tables into review candidates. It
intentionally does NOT convert ambiguous table cells into trusted engineering
values. Only independently reviewed records belong in the runtime "records"
arrays; harvested material remains under "candidates".
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import fitz  # PyMuPDF


SCHEMA_VERSION = 1

# (relative JSON path, terms used to find relevant source pages)
CATALOGS: dict[str, tuple[str, ...]] = {
    "air_properties/air_density.json": (
        "air density", "density of air", "specific weight of air", "standard air",
    ),
    "air_properties/air_viscosity.json": (
        "dynamic viscosity", "kinematic viscosity", "viscosity of air",
    ),
    "friction/round_duct.json": (
        "round duct", "circular duct", "friction loss", "friction rate",
        "friction chart", "pressure drop",
    ),
    "friction/rectangular_duct.json": (
        "rectangular duct", "rectangular duct friction", "equivalent round",
        "rectangular duct sizing",
    ),
    "friction/equivalent_diameter.json": (
        "equivalent diameter", "circular equivalent", "equal friction",
    ),
    "fittings/elbows.json": (
        "elbow", "elbows", "turning vane", "turning vanes",
    ),
    "fittings/tees.json": (
        "tee", "tees", "branch takeoff", "dividing flow", "combining flow",
    ),
    "fittings/wyes.json": ("wye", "lateral fitting", "lateral takeoff"),
    "fittings/transitions.json": (
        "transition", "expansion", "contraction", "area change",
    ),
    "fittings/reducers.json": (
        "reducer", "reduction", "converging fitting", "diverging fitting",
    ),
    "fittings/dampers.json": (
        "damper", "volume control damper", "balancing damper",
    ),
    "design_criteria/velocity_limits.json": (
        "velocity", "recommended velocities", "maximum velocity",
        "noise criteria", "velocity limits",
    ),
    "design_criteria/aspect_ratio.json": (
        "aspect ratio", "width to height", "duct proportions",
    ),
    "terminals/diffusers.json": (
        "diffuser", "diffusers", "air terminal", "ceiling diffuser",
    ),
    "terminals/grilles.json": (
        "grille", "grilles", "register", "registers",
    ),
}


@dataclass(frozen=True)
class PdfSource:
    path: Path
    relative_path: str
    sha256: str
    title: str
    author: str
    page_count: int


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _source_id(relative_path: str, digest: str) -> str:
    return hashlib.sha256(f"{relative_path}:{digest}".encode()).hexdigest()[:16]


def _normalise_text(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def _classify(text: str) -> list[str]:
    lowered = text.casefold()
    return [
        catalog_path
        for catalog_path, terms in CATALOGS.items()
        if any(term in lowered for term in terms)
    ]


def _table_rows(page: fitz.Page) -> list[list[list[str]]]:
    """Return tables as rows/cells; unsupported PyMuPDF versions return none."""
    finder = getattr(page, "find_tables", None)
    if finder is None:
        return []
    try:
        found = finder()
        tables = getattr(found, "tables", ())
        output: list[list[list[str]]] = []
        for table in tables:
            rows = table.extract() or []
            cleaned = [
                [_normalise_text(cell) for cell in row]
                for row in rows
            ]
            cleaned = [row for row in cleaned if any(row)]
            if cleaned:
                output.append(cleaned)
        return output
    except Exception:
        # A failed table detector must not discard the page's text evidence.
        return []


def _printed_page_hint(text: str) -> str | None:
    """Conservative hint only; never claim a PDF index is a printed page."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for line in reversed(lines[-5:]):
        match = re.fullmatch(r"(?:page\s+)?([A-Z]?\d+(?:\.\d+)?)", line, re.I)
        if match:
            return match.group(1)
    return None


def _candidate_id(source_id: str, page_no: int, kind: str, index: int, catalog: str) -> str:
    raw = f"{source_id}:{page_no}:{kind}:{index}:{catalog}"
    return hashlib.sha256(raw.encode()).hexdigest()[:20]


def _extract_pdf(path: Path, input_root: Path, ocr: bool) -> tuple[PdfSource, list[dict[str, Any]]]:
    relative = path.relative_to(input_root).as_posix()
    digest = _sha256(path)
    candidates: list[dict[str, Any]] = []

    with fitz.open(path) as document:
        metadata = document.metadata or {}
        source = PdfSource(
            path=path,
            relative_path=relative,
            sha256=digest,
            title=_normalise_text(metadata.get("title")) or path.stem,
            author=_normalise_text(metadata.get("author")),
            page_count=len(document),
        )
        sid = _source_id(relative, digest)

        for page_index, page in enumerate(document):
            text = page.get_text("text") or ""
            extraction_method = "pymupdf_text"
            if not text.strip() and ocr:
                try:
                    import pytesseract
                    from PIL import Image

                    pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                    image = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                    text = pytesseract.image_to_string(image)
                    extraction_method = "tesseract_ocr"
                except Exception as exc:
                    text = ""
                    extraction_method = f"ocr_unavailable:{type(exc).__name__}"

            tables = _table_rows(page)
            page_evidence = text.strip()
            combined = page_evidence + " " + " ".join(
                cell for table in tables for row in table for cell in row
            )
            categories = _classify(combined)
            if not categories:
                continue

            for catalog_path in categories:
                common = {
                    "candidate_id": _candidate_id(sid, page_index + 1, "page", 0, catalog_path),
                    "source_id": sid,
                    "source_file": relative,
                    "source_sha256": digest,
                    "document_title": source.title,
                    "pdf_page": page_index + 1,
                    "printed_page_hint": _printed_page_hint(page_evidence),
                    "catalog": catalog_path,
                    "review_status": "NEEDS_ENGINEERING_REVIEW",
                    "extraction_method": extraction_method,
                    "evidence_text": page_evidence[:16000],
                }
                if tables:
                    for table_index, rows in enumerate(tables, start=1):
                        candidates.append({
                            **common,
                            "candidate_id": _candidate_id(
                                sid, page_index + 1, "table", table_index, catalog_path
                            ),
                            "candidate_kind": "table",
                            "table_index": table_index,
                            "table_title_hint": _table_title_hint(page_evidence),
                            "rows": rows,
                        })
                elif page_evidence:
                    candidates.append({**common, "candidate_kind": "page_text"})
    return source, candidates


def _table_title_hint(text: str) -> str | None:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    # Keep a short nearby heading; it is a hint for the reviewer, not a parsed title.
    for line in reversed(lines[-12:]):
        if len(line) >= 5 and len(line) <= 180 and not re.fullmatch(r"[\d\W]+", line):
            return line
    return None


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def extract_reference_library(
    input_dir: str | Path,
    output_dir: str | Path,
    *,
    enable_ocr: bool = False,
) -> dict[str, int]:
    """Extract review candidates from every PDF below input_dir."""
    root = Path(input_dir).expanduser().resolve()
    destination = Path(output_dir).expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"PDF input directory does not exist: {root}")

    pdfs = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() == ".pdf")
    if not pdfs:
        raise FileNotFoundError(f"No PDF files found under: {root}")

    source_registry: list[dict[str, Any]] = []
    catalog_candidates: dict[str, list[dict[str, Any]]] = {
        key: [] for key in CATALOGS
    }
    errors: list[dict[str, str]] = []

    for pdf_path in pdfs:
        try:
            source, candidates = _extract_pdf(pdf_path, root, enable_ocr)
            sid = _source_id(source.relative_path, source.sha256)
            source_registry.append({
                "source_id": sid,
                "file": source.relative_path,
                "title": source.title,
                "author": source.author or None,
                "sha256": source.sha256,
                "page_count": source.page_count,
                "edition": None,
                "publication_year": None,
                "status": "INGESTED_NOT_ENGINEERING_VERIFIED",
            })
            for candidate in candidates:
                catalog_candidates[candidate["catalog"]].append(candidate)
        except Exception as exc:
            errors.append({
                "file": pdf_path.relative_to(root).as_posix(),
                "error_type": type(exc).__name__,
                "message": str(exc),
            })

    for relative_json, candidates in catalog_candidates.items():
        _write_json(destination / relative_json, {
            "schema_version": SCHEMA_VERSION,
            "catalog": relative_json,
            "records": [],
            "candidates": sorted(candidates, key=lambda item: (
                item["source_file"], item["pdf_page"], item["candidate_id"]
            )),
            "notes": [
                "Candidates are raw source evidence, not approved engineering values.",
                "Move only reviewed, normalized, traceable values into records.",
                "Do not use candidates directly in sizing or pressure-loss calculations.",
            ],
        })

    _write_json(destination / "sources/source_registry.json", {
        "schema_version": SCHEMA_VERSION,
        "sources": sorted(source_registry, key=lambda item: item["file"]),
        "errors": errors,
    })

    return {
        "pdf_files_found": len(pdfs),
        "pdf_files_ingested": len(source_registry),
        "pdf_files_failed": len(errors),
        "catalogs_written": len(CATALOGS),
        "candidates_written": sum(map(len, catalog_candidates.values())),
    }


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Extract traceable PDF evidence into HVAC engineering JSON review catalogs."
    )
    parser.add_argument("--input", required=True, help="Root directory containing SMACNA/Carrier PDFs")
    parser.add_argument(
        "--output",
        default="duct_design/data/engineering",
        help="Engineering JSON output directory",
    )
    parser.add_argument(
        "--ocr",
        action="store_true",
        help="Use Tesseract OCR for pages with no extractable text (requires Tesseract)",
    )
    args = parser.parse_args(argv)
    try:
        result = extract_reference_library(args.input, args.output, enable_ocr=args.ocr)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
