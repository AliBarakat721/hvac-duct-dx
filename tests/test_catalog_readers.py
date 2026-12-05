"""Source reader tests: CSV, JSON, XLSX, SQLite, hashing and inspection."""
from __future__ import annotations

import json
import sqlite3

import pytest
from openpyxl import Workbook

from catalog.errors import SourceFormatError
from catalog.readers import (
    SUPPORTED_FORMATS,
    detect_format,
    inspect_source,
    read_rows,
    sha256_file,
)


def _write_csv(path, text):
    path.write_text(text, encoding="utf-8")
    return path


def test_detect_format_covers_every_supported_format(tmp_path):
    for suffix in (".csv", ".xlsx", ".sqlite", ".json"):
        path = tmp_path / f"source{suffix}"
        path.write_bytes(b"")
        assert detect_format(path) in SUPPORTED_FORMATS
    with pytest.raises(SourceFormatError):
        detect_format(tmp_path / "source.pdf")


def test_read_csv_returns_columns_and_rows(tmp_path):
    path = _write_csv(
        tmp_path / "a.csv",
        "Model,Airflow CFM\nAU-24K,800\nAU-36K,1200\n",
    )
    columns, rows = read_rows(path)
    assert columns == ("Model", "Airflow CFM")
    assert rows[0] == {"Model": "AU-24K", "Airflow CFM": "800"}
    assert len(rows) == 2


def test_read_csv_handles_utf8_bom_and_semicolon_delimiter(tmp_path):
    path = tmp_path / "b.csv"
    path.write_text("Model;Airflow CFM\nAU-24K;800\n", encoding="utf-8-sig")
    columns, rows = read_rows(path)
    assert columns == ("Model", "Airflow CFM")
    assert rows[0]["Model"] == "AU-24K"


def test_duplicate_and_blank_headers_are_made_unique(tmp_path):
    path = _write_csv(tmp_path / "c.csv", "Model,,Model\nA,b,C\n")
    columns, _ = read_rows(path)
    assert len(set(columns)) == len(columns)
    assert all(column for column in columns)


def test_read_json_accepts_a_bare_list_and_a_wrapped_payload(tmp_path):
    bare = tmp_path / "bare.json"
    bare.write_text(json.dumps([{"Model": "AU-24K"}]), encoding="utf-8")
    columns, rows = read_rows(bare)
    assert columns == ("Model",) and rows == [{"Model": "AU-24K"}]

    wrapped = tmp_path / "wrapped.json"
    wrapped.write_text(json.dumps({"rows": [{"Model": "AU-36K"}]}), encoding="utf-8")
    _, rows = read_rows(wrapped)
    assert rows == [{"Model": "AU-36K"}]


def test_read_xlsx_by_sheet_name(tmp_path):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Models"
    sheet.append(["Model", "Airflow CFM"])
    sheet.append(["AU-24K", 800])
    second = workbook.create_sheet("Notes")
    second.append(["ignore"])
    path = tmp_path / "book.xlsx"
    workbook.save(path)

    columns, rows = read_rows(path, sheet="Models")
    assert columns == ("Model", "Airflow CFM")
    assert rows[0]["Model"] == "AU-24K"


def test_read_sqlite_by_table_name(tmp_path):
    path = tmp_path / "catalog.sqlite"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE units (model TEXT, airflow INTEGER)")
        connection.execute("INSERT INTO units VALUES ('AU-24K', 800)")
    columns, rows = read_rows(path, table="units")
    assert columns == ("model", "airflow")
    assert rows[0]["model"] == "AU-24K"


def test_read_sqlite_opens_read_only(tmp_path):
    path = tmp_path / "catalog.sqlite"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE units (model TEXT)")
    before = path.stat().st_mtime_ns
    read_rows(path, table="units")
    assert path.stat().st_mtime_ns == before


def test_sha256_file_matches_hashlib(tmp_path):
    import hashlib

    path = tmp_path / "payload.bin"
    payload = b"catalog" * 1000
    path.write_bytes(payload)
    assert sha256_file(path) == hashlib.sha256(payload).hexdigest()


def test_inspect_source_reports_columns_rows_and_hash(tmp_path):
    path = _write_csv(tmp_path / "d.csv", "Model,Airflow CFM\nAU-24K,800\n")
    inspection = inspect_source(path)
    assert inspection.format == "csv"
    assert inspection.columns == ("Model", "Airflow CFM")
    assert inspection.row_count == 1
    assert len(inspection.sha256) == 64
    assert inspection.sample_rows
    assert inspection.size_bytes > 0


def test_missing_source_raises():
    with pytest.raises(SourceFormatError):
        read_rows("/nonexistent/catalog.csv")
