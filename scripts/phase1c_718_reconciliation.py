"""Phase 1c - Carrier 718 catalog reconciliation.

Source of truth
---------------
``data/Ceiling Concealed Ducted Split Systems.xlsx`` is the workbook the
database is built from.  Its 718 rows were verified cell-by-cell against the
original Carrier PDF ``Ceiling_Concealed_Ducted_Split_Systems.pdf``:

* PDF page 10 - technical specifications for 53QDMT12/18/24/30-718
* PDF page 11 - technical specifications for 53QDMT36/42-718
* PDF page 20/21 - 53QDMT30-718 cooling performance data
* PDF page 36/37 - 53QDMT30-718 heating performance data

What this tool does
-------------------
The shipped SQLite artifact is *stale*: it was built from an earlier workbook
(``_metadata.qdmt_sha256 = f82b45c...``) than the one currently in the tree
(``44ecb64...``).  As a result four ``equipment_model`` rows disagree with the
source and the ``heating_performance.source_page`` provenance is incomplete for
three 718 models.

This tool reconciles *only* those records:

* 53QDMT12-718, 53QDMT18-718, 53QDMT24-718 - 14 NULL catalog fields each
* 53QDMT30-718 - 5 malformed catalog fields (including sound 48.2 -> 46.8)
* ``heating_performance.source_page`` for 30/36/42-718 (provenance only)
* ``_metadata.qdmt_sha256`` / ``build_timestamp_utc`` (provenance)

It never touches 53QDMT30-708 (a user-provided manual override), 48/60-518,
Miraco, Rooftop, airflow, cooling or sound tables.

Every operation is idempotent and reversible.  ``--apply`` writes a timestamped
backup first and records before/after evidence; ``--rollback`` restores it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import openpyxl

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKBOOK = REPO_ROOT / "data" / "Ceiling Concealed Ducted Split Systems.xlsx"
DEFAULT_DB = REPO_ROOT / "hvac_equipment.sqlite"
MIRROR_DB = REPO_ROOT / "hap" / "resources" / "hvac_equipment.sqlite"

# Workbook column -> database column.  Everything else is identically named.
COLUMN_MAP = {
    "nominal_kbtu": "nominal_class_kbtu",
    "cooling_btuh": "rated_cooling_btuh",
    "cooling_input_w": "rated_cooling_input_w",
    "heating_btuh": "rated_heating_btuh",
    "indoor_dims_mm": "indoor_dimensions_mm",
    "outdoor_dims_mm": "outdoor_dimensions_mm",
}

# Values transcribed from the Carrier PDF.  Used to prove the workbook still
# matches the original document before any database write is allowed.
PDF_PAGE = {
    "53QDMT12-718": 10,
    "53QDMT18-718": 10,
    "53QDMT24-718": 10,
    "53QDMT30-718": 10,
    "53QDMT36-718": 11,
    "53QDMT42-718": 11,
}
PDF_SPECS = {
    "53QDMT12-718": {
        "cooling_btuh": 13000, "heating_btuh": 12700, "max_esp_inwg": 0.16,
        "indoor_dims_mm": "700 x 210 x 635 mm", "outdoor_dims_mm": "780 x 540 x 250 mm",
        "power_supply": "220-240/1/50", "compressor_type": "Rotary",
        "refrigerant_type": "R22 / Flare", "outdoor_sound_dba": 56,
        "outdoor_weight_kg": 34, "pipe_liquid_inch": "1/4\u201d",
        "pipe_gas_inch": "1/2\u201d", "max_pipe_length_m": 10, "max_height_diff_m": 4,
        "drain_hose_mm": 25, "nominal_airflow_cfm": "440 / 290 / 250",
        "nominal_airflow_m3h": "678 / 492 / 424", "indoor_sound_dba": "38.1 / 29.4 / 25.6",
        "heating_input_w": 1045, "heating_current_a": 5.1,
    },
    "53QDMT18-718": {
        "cooling_btuh": 20500, "heating_btuh": 19000, "max_esp_inwg": 0.24,
        "indoor_dims_mm": "920 x 210 x 635 mm", "outdoor_dims_mm": "760 x 590 x 285 mm",
        "power_supply": "220-240/1/50", "compressor_type": "Rotary",
        "refrigerant_type": "R22 / Flare", "outdoor_sound_dba": 57,
        "outdoor_weight_kg": 42, "pipe_liquid_inch": "1/4\u201d",
        "pipe_gas_inch": "1/2\u201d", "max_pipe_length_m": 20, "max_height_diff_m": 10,
        "drain_hose_mm": 25, "nominal_airflow_cfm": "530 / 350 / 295",
        "nominal_airflow_m3h": "898 / 593 / 500", "indoor_sound_dba": "42.4 / 33.0 / 29.2",
        "heating_input_w": 1695, "heating_current_a": 7.8,
    },
    "53QDMT24-718": {
        "cooling_btuh": 25700, "heating_btuh": 23500, "max_esp_inwg": 0.24,
        "indoor_dims_mm": "920 x 270 x 635 mm", "outdoor_dims_mm": "860 x 570 x 350 mm",
        "power_supply": "220-240/1/50", "compressor_type": "Rotary",
        "refrigerant_type": "R22 / Flare", "outdoor_sound_dba": 62,
        "outdoor_weight_kg": 57.8, "pipe_liquid_inch": "3/8\u201d",
        "pipe_gas_inch": "5/8\u201d", "max_pipe_length_m": 20, "max_height_diff_m": 10,
        "drain_hose_mm": 25, "nominal_airflow_cfm": "755 / 495 / 430",
        "nominal_airflow_m3h": "1298 / 839 / 729", "indoor_sound_dba": "44.9 / 39.0 / 38.0",
        "heating_input_w": 2125, "heating_current_a": 10.2,
    },
    "53QDMT30-718": {
        "cooling_btuh": 30000, "heating_btuh": 31000, "max_esp_inwg": 0.32,
        "indoor_dims_mm": "1140 x 270 x 775 mm", "outdoor_dims_mm": "860 x 570 x 350 mm",
        "power_supply": "220-240/1/50", "compressor_type": "Rotary",
        "refrigerant_type": "R22 / Flare", "outdoor_sound_dba": 62,
        "outdoor_weight_kg": 62.4, "pipe_liquid_inch": "3/8\u201d",
        "pipe_gas_inch": "3/4\u201d", "max_pipe_length_m": 25, "max_height_diff_m": 10,
        "drain_hose_mm": 25, "nominal_airflow_cfm": "910 / 730 / 645",
        "nominal_airflow_m3h": "1542 / 1237 / 1093", "indoor_sound_dba": "46.8 / 42.4 / 40.8",
        "heating_input_w": 2755, "heating_current_a": 12.3,
    },
    "53QDMT36-718": {
        "cooling_btuh": 37600, "heating_btuh": 37500, "max_esp_inwg": 0.32,
        "indoor_dims_mm": "1140 x 270 x 775 mm", "outdoor_dims_mm": "860 x 720 x 350 mm",
        "power_supply": "220-240/1/50", "compressor_type": "Reciprocating",
        "refrigerant_type": "R22 / Flare", "outdoor_sound_dba": 65,
        "outdoor_weight_kg": 81, "pipe_liquid_inch": "3/8\u201d",
        "pipe_gas_inch": "3/4\u201d", "max_pipe_length_m": 25, "max_height_diff_m": 10,
        "drain_hose_mm": 25, "nominal_airflow_cfm": "1080 / 730 / 645",
        "nominal_airflow_m3h": "1831 / 1237 / 1093", "indoor_sound_dba": "48.6 / 42.4 / 40.8",
        "heating_input_w": 3220, "heating_current_a": 16.8,
    },
    "53QDMT42-718": {
        "cooling_btuh": 40000, "heating_btuh": 37500, "max_esp_inwg": 0.40,
        "indoor_dims_mm": "1200 x 300 x 865 mm", "outdoor_dims_mm": "860 x 720 x 350 mm",
        "power_supply": "220-240/1/50", "compressor_type": "Reciprocating",
        "refrigerant_type": "R22 / Flare", "outdoor_sound_dba": 65,
        "outdoor_weight_kg": 81, "pipe_liquid_inch": "3/8\u201d",
        "pipe_gas_inch": "3/4\u201d", "max_pipe_length_m": 25, "max_height_diff_m": 10,
        "drain_hose_mm": 25, "nominal_airflow_cfm": "1370 / 880 / 715",
        "nominal_airflow_m3h": "2322 / 1492 / 1212", "indoor_sound_dba": "48.2 / 40.6 / 38.4",
        "heating_input_w": 3200, "heating_current_a": 16.9,
    },
}

# The four rows this migration is allowed to touch.
TARGET_MODELS = ("53QDMT12-718", "53QDMT18-718", "53QDMT24-718", "53QDMT30-718")
# 718 models whose heating source_page provenance may be backfilled.
SOURCE_PAGE_MODELS = ("53QDMT30-718", "53QDMT36-718", "53QDMT42-718")

CATALOG_TABLES = (
    "equipment_model", "airflow_point", "cooling_performance",
    "heating_performance", "sound_level",
)


@dataclass(frozen=True)
class Change:
    table: str
    key: str
    field: str
    current: object
    proposed: object


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _norm(value):
    """Normalise a scalar for comparison (numbers as float, text as str)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    try:
        return float(text)
    except ValueError:
        return text


def workbook_specs(path: Path = WORKBOOK) -> dict[str, dict]:
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    sheet = workbook["Equipment_Models"]
    rows = list(sheet.iter_rows(values_only=True))
    headers = list(rows[0])
    specs: dict[str, dict] = {}
    for raw in rows[1:]:
        record = dict(zip(headers, raw))
        model = record.get("system_model")
        if model in PDF_PAGE:
            specs[model] = record
    return specs


def assert_workbook_matches_pdf(specs: dict[str, dict]) -> None:
    """Refuse to proceed unless the workbook still equals the Carrier PDF."""
    problems = []
    for model, expected in PDF_SPECS.items():
        record = specs.get(model)
        if record is None:
            problems.append(f"{model}: missing from workbook")
            continue
        for field, value in expected.items():
            if _norm(record.get(field)) != _norm(value):
                problems.append(
                    f"{model}.{field}: workbook={record.get(field)!r} pdf={value!r}"
                )
    if problems:
        raise SystemExit(
            "Workbook no longer matches the Carrier PDF; refusing to migrate:\n  "
            + "\n  ".join(problems)
        )


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def _equipment_rows(connection) -> dict[str, dict]:
    rows = connection.execute(
        "SELECT * FROM equipment_model WHERE system_model IN (%s)"
        % ",".join("?" * len(PDF_PAGE)),
        tuple(PDF_PAGE),
    ).fetchall()
    return {row["system_model"]: dict(row) for row in rows}


def plan_equipment_changes(connection, specs: dict[str, dict]) -> list[Change]:
    changes: list[Change] = []
    current = _equipment_rows(connection)
    for model in TARGET_MODELS:
        row = current.get(model)
        if row is None:
            raise SystemExit(f"Target model {model} is missing from equipment_model")
        record = specs[model]
        for wb_field, value in record.items():
            if wb_field == "system_model":
                continue
            db_field = COLUMN_MAP.get(wb_field, wb_field)
            if db_field not in row:
                continue
            if _norm(row[db_field]) != _norm(value):
                changes.append(Change("equipment_model", model, db_field, row[db_field], value))
    return changes


def _heating_key(row: dict) -> tuple:
    return (
        row["system_model"],
        round(float(row["esp_inwg"]), 3),
        str(row["fan_speed"]),
        round(float(row["airflow_cfm"]), 1),
        int(row["indoor_db_c"]),
        str(row["outdoor_condition"]),
    )


def plan_source_page_changes(connection) -> list[Change]:
    workbook = openpyxl.load_workbook(WORKBOOK, read_only=True, data_only=True)
    sheet = workbook["Heating_Performance"]
    rows = list(sheet.iter_rows(values_only=True))
    headers = list(rows[0])
    lookup: dict[tuple, object] = {}
    for raw in rows[1:]:
        record = dict(zip(headers, raw))
        if record.get("system_model") not in SOURCE_PAGE_MODELS:
            continue
        key = _heating_key(record)
        if key in lookup:
            raise SystemExit(f"Duplicate heating key in workbook: {key}")
        lookup[key] = record.get("source_page")

    query = """
        SELECT h.id, h.esp_inwg, h.fan_speed, h.airflow_cfm, h.indoor_db_c,
               h.outdoor_condition, h.source_page, e.system_model
        FROM heating_performance h
        JOIN equipment_model e ON e.id = h.equipment_model_id
        WHERE e.system_model IN (%s)
    """ % ",".join("?" * len(SOURCE_PAGE_MODELS))
    changes: list[Change] = []
    for row in connection.execute(query, SOURCE_PAGE_MODELS):
        record = dict(row)
        if record["source_page"] is not None:
            continue
        page = lookup.get(_heating_key(record))
        if page is None:
            raise SystemExit(f"No workbook heating row for {_heating_key(record)}")
        changes.append(Change("heating_performance", str(record["id"]), "source_page",
                              record["source_page"], page))
    return changes


def plan_metadata_changes(connection, workbook_path: Path = WORKBOOK) -> list[Change]:
    row = connection.execute(
        "SELECT value FROM _metadata WHERE key = 'qdmt_sha256'"
    ).fetchone()
    current = row["value"] if row else None
    proposed = sha256_file(workbook_path)
    if current == proposed:
        return []
    return [Change("_metadata", "qdmt_sha256", "value", current, proposed)]


def build_plan(connection, specs: dict[str, dict], workbook_path: Path = WORKBOOK) -> list[Change]:
    return (
        plan_equipment_changes(connection, specs)
        + plan_source_page_changes(connection)
        + plan_metadata_changes(connection, workbook_path)
    )


def snapshot(path: Path) -> dict:
    connection = _connect(path)
    try:
        counts = {table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                  for table in CATALOG_TABLES}
        equipment = _equipment_rows(connection)
        return {
            "sha256": sha256_file(path),
            "user_version": connection.execute("PRAGMA user_version").fetchone()[0],
            "application_id": hex(connection.execute("PRAGMA application_id").fetchone()[0]),
            "row_counts": counts,
            "equipment_718": {model: dict(row) for model, row in equipment.items()},
        }
    finally:
        connection.close()


def _apply_change(connection, change: Change) -> None:
    if change.table == "equipment_model":
        connection.execute(
            f"UPDATE equipment_model SET {change.field} = ? WHERE system_model = ?",
            (change.proposed, change.key),
        )
    elif change.table == "heating_performance":
        connection.execute(
            "UPDATE heating_performance SET source_page = ? WHERE id = ?",
            (change.proposed, int(change.key)),
        )
    elif change.table == "_metadata":
        connection.execute(
            "UPDATE _metadata SET value = ? WHERE key = ?",
            (change.proposed, change.key),
        )
    else:  # pragma: no cover - defensive
        raise SystemExit(f"Unsupported table {change.table}")


def apply(path: Path, backup_dir: Path) -> dict:
    specs = workbook_specs()
    assert_workbook_matches_pdf(specs)

    connection = _connect(path)
    try:
        changes = build_plan(connection, specs)
        before = snapshot(path)
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup = backup_dir / f"{path.name}.{stamp}.bak"
        shutil.copy2(path, backup)

        if not changes:
            return {"applied": 0, "backup": str(backup), "before": before, "changes": []}

        connection.execute("BEGIN IMMEDIATE")
        for change in changes:
            _apply_change(connection, change)
        connection.execute(
            "UPDATE _metadata SET value = ? WHERE key = 'build_timestamp_utc'",
            (datetime.now(timezone.utc).isoformat(),),
        )
        connection.commit()

        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            connection.rollback()
            raise SystemExit(f"Integrity check failed after migration: {integrity}")

        return {
            "applied": len(changes),
            "backup": str(backup),
            "before": before,
            "changes": [change.__dict__ for change in changes],
        }
    finally:
        connection.close()


def verify(path: Path, specs: dict[str, dict]) -> list[str]:
    """Return a list of problems; empty means the database matches the source."""
    problems: list[str] = []
    connection = _connect(path)
    try:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            problems.append(f"integrity_check={integrity}")
        current = _equipment_rows(connection)
        for model in TARGET_MODELS:
            row = current.get(model)
            if row is None:
                problems.append(f"{model} missing")
                continue
            for wb_field, value in specs[model].items():
                if wb_field == "system_model":
                    continue
                db_field = COLUMN_MAP.get(wb_field, wb_field)
                if db_field in row and _norm(row[db_field]) != _norm(value):
                    problems.append(f"{model}.{db_field}: {row[db_field]!r} != {value!r}")
        remaining = plan_source_page_changes(connection)
        if remaining:
            problems.append(f"{len(remaining)} heating source_page rows still NULL")
    finally:
        connection.close()
    return problems


def rollback(path: Path, backup: Path) -> None:
    if not backup.exists():
        raise SystemExit(f"Backup not found: {backup}")
    shutil.copy2(backup, path)


def _format_plan(changes: list[Change]) -> str:
    lines = [f"{'table':22s} {'key':18s} {'field':24s} current -> proposed"]
    for change in changes:
        lines.append(
            f"{change.table:22s} {change.key:18s} {change.field:24s} "
            f"{change.current!r} -> {change.proposed!r}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--report", action="store_true", help="print the plan only")
    parser.add_argument("--apply", action="store_true", help="apply the migration")
    parser.add_argument("--verify", action="store_true", help="verify against source")
    parser.add_argument("--rollback", type=Path, help="restore a backup file")
    parser.add_argument("--backup-dir", type=Path, default=REPO_ROOT / "outputs" / "phase1c")
    parser.add_argument("--json", type=Path, help="write before/after evidence here")
    args = parser.parse_args(argv)

    if args.rollback:
        rollback(args.db, args.rollback)
        print(f"Restored {args.db} from {args.rollback}")
        return 0

    specs = workbook_specs()
    assert_workbook_matches_pdf(specs)
    print(f"Workbook verified against Carrier PDF pages {sorted(set(PDF_PAGE.values()))}")

    if args.verify:
        problems = verify(args.db, specs)
        if problems:
            print("VERIFY FAILED:")
            for problem in problems:
                print("  -", problem)
            return 1
        print(f"VERIFY OK: {args.db} matches the Carrier source for 718 models")
        return 0

    connection = _connect(args.db)
    try:
        plan = build_plan(connection, specs)
    finally:
        connection.close()

    print(_format_plan(plan))
    print(f"\n{len(plan)} change(s) planned for {args.db}")

    if args.report:
        return 0

    if args.apply:
        evidence = apply(args.db, args.backup_dir)
        print(f"Applied {evidence['applied']} change(s); backup at {evidence['backup']}")
        if args.json:
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
            print(f"Evidence written to {args.json}")
        problems = verify(args.db, specs)
        if problems:
            print("POST-APPLY VERIFY FAILED:")
            for problem in problems:
                print("  -", problem)
            return 1
        print("POST-APPLY VERIFY OK")
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
