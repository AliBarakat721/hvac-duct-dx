"""Format-agnostic source inspection and reading.

The import engine must not care whether a catalog arrives as CSV, XLSX, SQLite,
or JSON. This module turns any of them into a list of string-keyed row
mappings plus a description of the columns it found, so the rest of the
pipeline is format-blind.

Inspection is read-only and never writes to the source.
"""
from __future__ import annotations

import csv
import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from .errors import SourceFormatError

SUPPORTED_FORMATS = ("csv", "xlsx", "sqlite", "json")

_EXTENSION_MAP = {
    ".csv": "csv",
    ".tsv": "csv",
    ".txt": "csv",
    ".xlsx": "xlsx",
    ".xlsm": "xlsx",
    ".sqlite": "sqlite",
    ".sqlite3": "sqlite",
    ".db": "sqlite",
    ".json": "json",
}


@dataclass(frozen=True)
class SourceInspection:
    """Read-only description of a catalog source file."""

    path: str
    format: str
    size_bytes: int
    sha256: str
    columns: tuple[str, ...] = ()
    sheets: tuple[str, ...] = ()
    row_count: int = 0
    sample_rows: tuple[Mapping[str, Any], ...] = ()
    encoding: str | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def column_count(self) -> int:
        return len(self.columns)

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "format": self.format,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "columns": list(self.columns),
            "sheets": list(self.sheets),
            "row_count": self.row_count,
            "sample_rows": [dict(row) for row in self.sample_rows],
            "encoding": self.encoding,
            "warnings": list(self.warnings),
        }


def sha256_file(path: str | Path, *, chunk_size: int = 1024 * 1024) -> str:
    """Stream a file through SHA-256 without loading it into memory."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def detect_format(path: str | Path) -> str:
    """Return the source format from the file extension."""
    suffix = Path(path).suffix.lower()
    fmt = _EXTENSION_MAP.get(suffix)
    if fmt is None:
        raise SourceFormatError(
            f"unsupported source extension {suffix!r}; expected one of "
            f"{sorted(_EXTENSION_MAP)}"
        )
    return fmt


def _normalize_headers(headers: Iterable[Any]) -> tuple[str, ...]:
    """Turn a header row into unique, non-empty column names."""
    columns: list[str] = []
    seen: dict[str, int] = {}
    for index, raw in enumerate(headers):
        name = "" if raw is None else str(raw).strip()
        if not name:
            name = f"column_{index + 1}"
        if name in seen:
            seen[name] += 1
            name = f"{name}_{seen[name]}"
        else:
            seen[name] = 0
        columns.append(name)
    return tuple(columns)


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------
def _read_csv(path: Path, *, header_row: int = 0) -> tuple[tuple[str, ...], list[dict[str, Any]], str]:
    raw = path.read_bytes()
    encoding = "utf-8-sig"
    try:
        text = raw.decode(encoding)
    except UnicodeDecodeError:
        encoding = "latin-1"
        text = raw.decode(encoding)
    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    if path.suffix.lower() in {".csv", ".txt"}:
        sample = text[:4096]
        if sample.count("\t") > sample.count(","):
            delimiter = "\t"
        elif sample.count(";") > sample.count(","):
            delimiter = ";"
    rows = list(csv.reader(text.splitlines(), delimiter=delimiter))
    if not rows:
        raise SourceFormatError(f"CSV source {path} is empty")
    if header_row >= len(rows):
        raise SourceFormatError(
            f"header_row {header_row} is beyond the {len(rows)} rows in {path}"
        )
    columns = _normalize_headers(rows[header_row])
    records = []
    for offset, row in enumerate(rows[header_row + 1:], start=header_row + 1):
        if not any(str(cell).strip() for cell in row):
            continue
        padded = list(row) + [""] * (len(columns) - len(row))
        records.append({columns[i]: padded[i] for i in range(len(columns))})
    return columns, records, encoding


# ---------------------------------------------------------------------------
# XLSX
# ---------------------------------------------------------------------------
def _read_xlsx(path: Path, *, sheet: str | None = None,
               header_row: int = 0) -> tuple[tuple[str, ...], list[dict[str, Any]], tuple[str, ...]]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover - openpyxl is a project dependency
        raise SourceFormatError("openpyxl is required to read XLSX sources") from exc
    workbook = load_workbook(filename=str(path), read_only=True, data_only=True)
    try:
        sheet_names = tuple(workbook.sheetnames)
        if not sheet_names:
            raise SourceFormatError(f"workbook {path} contains no sheets")
        target = sheet or sheet_names[0]
        if target not in sheet_names:
            raise SourceFormatError(
                f"sheet {target!r} not found in {path}; available: {list(sheet_names)}"
            )
        worksheet = workbook[target]
        rows = list(worksheet.iter_rows(values_only=True))
        if not rows:
            raise SourceFormatError(f"sheet {target!r} in {path} is empty")
        if header_row >= len(rows):
            raise SourceFormatError(
                f"header_row {header_row} is beyond the {len(rows)} rows in sheet {target!r}"
            )
        columns = _normalize_headers(rows[header_row])
        records = []
        for row in rows[header_row + 1:]:
            if row is None or not any(cell is not None and str(cell).strip() for cell in row):
                continue
            padded = list(row) + [None] * (len(columns) - len(row))
            records.append({columns[i]: padded[i] for i in range(len(columns))})
        return columns, records, sheet_names
    finally:
        workbook.close()


# ---------------------------------------------------------------------------
# SQLite
# ---------------------------------------------------------------------------
def _read_sqlite(path: Path, *, table: str | None = None,
                 header_row: int = 0) -> tuple[tuple[str, ...], list[dict[str, Any]], tuple[str, ...]]:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        tables = tuple(
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table','view') "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        )
        if not tables:
            raise SourceFormatError(f"SQLite source {path} contains no tables")
        target = table or tables[0]
        if target not in tables:
            raise SourceFormatError(
                f"table {target!r} not found in {path}; available: {list(tables)}"
            )
        cursor = connection.execute(f'SELECT * FROM "{target}"')
        columns = tuple(description[0] for description in cursor.description)
        records = [dict(zip(columns, row)) for row in cursor.fetchall()]
        return columns, records, tables
    finally:
        connection.close()


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------
def _read_json(path: Path, *, key: str | None = None,
               header_row: int = 0) -> tuple[tuple[str, ...], list[dict[str, Any]], tuple[str, ...]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        if key is not None:
            payload = payload.get(key)
        else:
            # Accept {"rows": [...]} / {"records": [...]} / {"data": [...]}.
            for candidate in ("rows", "records", "data", "items", "catalogs"):
                if isinstance(payload.get(candidate), list):
                    payload = payload[candidate]
                    break
    if not isinstance(payload, list):
        raise SourceFormatError(
            f"JSON source {path} must contain a list of objects (or a wrapper key)"
        )
    records: list[dict[str, Any]] = []
    columns: list[str] = []
    for item in payload:
        if not isinstance(item, Mapping):
            raise SourceFormatError(
                f"JSON source {path} contains a non-object row: {type(item).__name__}"
            )
        record = {str(k): v for k, v in item.items()}
        for name in record:
            if name not in columns:
                columns.append(name)
        records.append(record)
    return tuple(columns), records, ()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def read_rows(
    path: str | Path,
    *,
    sheet: str | None = None,
    table: str | None = None,
    json_key: str | None = None,
    header_row: int = 0,
) -> tuple[tuple[str, ...], list[dict[str, Any]]]:
    """Read every row from a source file as string-keyed mappings."""
    path = Path(path)
    if not path.exists():
        raise SourceFormatError(f"source file does not exist: {path}")
    fmt = detect_format(path)
    if fmt == "csv":
        columns, records, _ = _read_csv(path, header_row=header_row)
    elif fmt == "xlsx":
        columns, records, _ = _read_xlsx(path, sheet=sheet, header_row=header_row)
    elif fmt == "sqlite":
        columns, records, _ = _read_sqlite(path, table=table, header_row=header_row)
    elif fmt == "json":
        columns, records, _ = _read_json(path, key=json_key, header_row=header_row)
    else:  # pragma: no cover - detect_format already guards this
        raise SourceFormatError(f"unsupported format {fmt!r}")
    return columns, records


def inspect_source(
    path: str | Path,
    *,
    sheet: str | None = None,
    table: str | None = None,
    json_key: str | None = None,
    header_row: int = 0,
    sample_size: int = 5,
) -> SourceInspection:
    """Describe a source file without modifying it."""
    path = Path(path)
    if not path.exists():
        raise SourceFormatError(f"source file does not exist: {path}")
    fmt = detect_format(path)
    warnings: list[str] = []
    encoding: str | None = None
    sheets: tuple[str, ...] = ()

    if fmt == "csv":
        columns, records, encoding = _read_csv(path, header_row=header_row)
    elif fmt == "xlsx":
        columns, records, sheets = _read_xlsx(path, sheet=sheet, header_row=header_row)
        if len(sheets) > 1:
            warnings.append(
                f"workbook has {len(sheets)} sheets; read {sheet or sheets[0]!r}"
            )
    elif fmt == "sqlite":
        columns, records, sheets = _read_sqlite(path, table=table, header_row=header_row)
    else:
        columns, records, sheets = _read_json(path, key=json_key, header_row=header_row)

    if not records:
        warnings.append("source contains a header but no data rows")
    return SourceInspection(
        path=str(path),
        format=fmt,
        size_bytes=path.stat().st_size,
        sha256=sha256_file(path),
        columns=columns,
        sheets=sheets,
        row_count=len(records),
        sample_rows=tuple(records[:sample_size]),
        encoding=encoding,
        warnings=tuple(warnings),
    )
