"""Phase 1c - Carrier 718 catalog reconciliation tests.

Every expectation below is transcribed from the original Carrier PDF
``Ceiling_Concealed_Ducted_Split_Systems.pdf``:

* page 10 - 53QDMT12/18/24/30-718 technical specifications
* page 11 - 53QDMT36/42-718 technical specifications
* page 20 - 53QDMT30-718 cooling performance data (0.16 in.wg / High / 790 cfm)

The tests assert both the workbook (source of truth) and the shipped SQLite
artifact, and they explicitly guard the boundary between nominal rated catalog
values and individual performance-test points.
"""

from __future__ import annotations

import shutil
import sqlite3
import sys
from pathlib import Path

import openpyxl
import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKBOOK = ROOT / "data" / "Ceiling Concealed Ducted Split Systems.xlsx"
DB = ROOT / "hvac_equipment.sqlite"
MODEL = "53QDMT30-718"

sys.path.insert(0, str(ROOT / "scripts"))
import phase1c_718_reconciliation as reconciliation  # noqa: E402

# PDF page 10 / 11 nominal specifications for the four audited 718 models.
PDF_NOMINAL = {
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
}

# 1 m3/h = 0.5886 cfm, i.e. 1 cfm = 1.699 m3/h.  One source value deviates from
# this ratio; it is printed that way in the Carrier PDF and is therefore
# preserved verbatim rather than "corrected".
AIRFLOW_RATIO = 1.699
SOURCE_AIRFLOW_ANOMALIES = {("53QDMT12-718", 0): 678.0}


def _workbook_rows(sheet_name):
    workbook = openpyxl.load_workbook(WORKBOOK, read_only=True, data_only=True)
    sheet = workbook[sheet_name]
    headers = [cell.value for cell in sheet[1]]
    return [dict(zip(headers, row)) for row in sheet.iter_rows(min_row=2, values_only=True)]


def _db_rows(sql, params=()):
    with sqlite3.connect(DB) as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute(sql, params)]


def _db_model(model):
    rows = _db_rows("SELECT * FROM equipment_model WHERE system_model = ?", (model,))
    assert rows, f"{model} missing from equipment_model"
    return rows[0]


def _split(value):
    return [part.strip() for part in str(value).split("/")]


def _db_expected(model):
    """Translate PDF/workbook field names to the database column names."""
    return {
        reconciliation.COLUMN_MAP.get(field, field): value
        for field, value in PDF_NOMINAL[model].items()
    }


# ---------------------------------------------------------------------------
# Workbook (source of truth) == Carrier PDF
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("model", sorted(PDF_NOMINAL))
def test_workbook_718_nominal_specs_match_pdf(model):
    row = next(r for r in _workbook_rows("Equipment_Models") if r["system_model"] == model)
    for field, value in PDF_NOMINAL[model].items():
        assert row[field] == value, f"{model}.{field}"


@pytest.mark.parametrize("model", sorted(PDF_NOMINAL))
def test_database_718_nominal_specs_match_pdf(model):
    row = _db_model(model)
    for field, value in _db_expected(model).items():
        assert row[field] == value, f"{model}.{field}"


def test_database_718_rows_are_not_null_for_source_fields():
    for model in PDF_NOMINAL:
        row = _db_model(model)
        for field in _db_expected(model):
            assert row[field] is not None, f"{model}.{field} is NULL"


# ---------------------------------------------------------------------------
# Airflow units, ESP, sound, pipes
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("model", sorted(PDF_NOMINAL))
def test_airflow_cfm_and_m3h_are_unit_consistent(model):
    row = _db_model(model)
    cfm = [float(x) for x in _split(row["nominal_airflow_cfm"])]
    m3h = [float(x) for x in _split(row["nominal_airflow_m3h"])]
    assert len(cfm) == len(m3h) == 3, f"{model} must list high/medium/low airflow"
    for index, (a, b) in enumerate(zip(cfm, m3h)):
        anomaly = SOURCE_AIRFLOW_ANOMALIES.get((model, index))
        if anomaly is not None:
            # Printed verbatim in the Carrier PDF; documented source inconsistency.
            assert b == anomaly
            continue
        ratio = b / a
        assert AIRFLOW_RATIO - 0.05 <= ratio <= AIRFLOW_RATIO + 0.05, (
            f"{model} speed {index}: {a} cfm -> {b} m3/h ratio {ratio:.3f}"
        )


@pytest.mark.parametrize("model", sorted(PDF_NOMINAL))
def test_max_esp_matches_pdf(model):
    assert _db_model(model)["max_esp_inwg"] == PDF_NOMINAL[model]["max_esp_inwg"]


@pytest.mark.parametrize("model", sorted(PDF_NOMINAL))
def test_indoor_sound_levels_match_pdf(model):
    assert _db_model(model)["indoor_sound_dba"] == PDF_NOMINAL[model]["indoor_sound_dba"]


@pytest.mark.parametrize("model", sorted(PDF_NOMINAL))
def test_pipe_sizes_match_pdf(model):
    row = _db_model(model)
    assert row["pipe_liquid_inch"] == PDF_NOMINAL[model]["pipe_liquid_inch"]
    assert row["pipe_gas_inch"] == PDF_NOMINAL[model]["pipe_gas_inch"]


def test_30_718_sound_level_is_46_8_not_42_718_value():
    # The stale database carried 48.2 (the 42-718 high-speed value) here.
    assert _db_model("53QDMT30-718")["indoor_sound_dba"] == "46.8 / 42.4 / 40.8"
    assert _db_model("53QDMT42-718")["indoor_sound_dba"] == "48.2 / 40.6 / 38.4"


# ---------------------------------------------------------------------------
# Nominal rated values vs individual performance points
# ---------------------------------------------------------------------------

def test_30_718_nominal_capacity_is_not_the_43c_performance_point():
    nominal = _db_model("53QDMT30-718")["rated_cooling_btuh"]
    assert nominal == 30000
    assert nominal != 26540


def test_30_718_nominal_airflow_is_not_the_790_cfm_performance_point():
    nominal = _db_model("53QDMT30-718")["nominal_airflow_cfm"]
    assert nominal == "910 / 730 / 645"
    assert "790" not in nominal


def test_30_718_790_cfm_performance_includes_sensible_capacity_from_page_20():
    row = next(
        row for row in _db_rows(
            "SELECT p.* FROM cooling_performance p "
            "JOIN equipment_model e ON e.id = p.equipment_model_id "
            "WHERE e.system_model = ? AND p.esp_inwg = 0.16 AND p.fan_speed = 'High' "
            "AND p.airflow_cfm = 790 AND p.indoor_db_c = 27 AND p.indoor_wb_c = 19 "
            "AND p.outdoor_db_c = 43",
            (MODEL,),
        )
    )
    assert row["total_capacity_btuh"] == 26540
    assert row["sensible_capacity_btuh"] == 21765
    assert row["input_w"] == 3650
    assert row["source_page"] == 20


def test_30_718_nominal_performance_point_at_35c_is_30000():
    row = next(
        row for row in _db_rows(
            "SELECT p.* FROM cooling_performance p "
            "JOIN equipment_model e ON e.id = p.equipment_model_id "
            "WHERE e.system_model = ? AND p.esp_inwg = 0.0 AND p.fan_speed = 'High' "
            "AND p.airflow_cfm = 910 AND p.indoor_db_c = 27 AND p.indoor_wb_c = 19 "
            "AND p.outdoor_db_c = 35",
            (MODEL,),
        )
    )
    assert row["total_capacity_btuh"] == 30000
    assert row["sensible_capacity_btuh"] == 23400
    assert row["input_w"] == 3515


# ---------------------------------------------------------------------------
# The separate 53QDMT30-708 manual override is not interchangeable
# ---------------------------------------------------------------------------

def test_30_708_is_a_distinct_manual_override_record():
    manual = _db_model("53QDMT30-708")
    catalog = _db_model("53QDMT30-718")
    assert manual["id"] != catalog["id"]
    assert manual["indoor_model"] == "42QDMT30-708"
    assert catalog["indoor_model"] == "42QDMT30-718"
    # The override keeps only user-provided values; unprovided fields stay NULL.
    assert manual["outdoor_sound_dba"] is None
    assert manual["rated_heating_btuh"] == 31000


def test_30_708_has_no_catalog_performance_curves():
    counts = _db_rows(
        "SELECT "
        "(SELECT COUNT(*) FROM cooling_performance p JOIN equipment_model e "
        " ON e.id = p.equipment_model_id WHERE e.system_model = '53QDMT30-708') AS cooling,"
        "(SELECT COUNT(*) FROM heating_performance h JOIN equipment_model e "
        " ON e.id = h.equipment_model_id WHERE e.system_model = '53QDMT30-708') AS heating"
    )[0]
    assert counts["cooling"] == 0
    assert counts["heating"] == 0


def test_30_708_790_cfm_is_not_the_30_718_nominal_airflow():
    manual = _db_model("53QDMT30-708")
    catalog = _db_model("53QDMT30-718")
    assert manual["nominal_airflow_cfm"] == "790"
    assert catalog["nominal_airflow_cfm"] == "910 / 730 / 645"


# ---------------------------------------------------------------------------
# Unrelated records must be untouched
# ---------------------------------------------------------------------------

def test_unrelated_518_models_unchanged():
    assert _db_model("53QDMT48-518")["rated_cooling_btuh"] == 44500
    assert _db_model("53QDMT60-518")["rated_cooling_btuh"] == 52300


def test_catalog_row_counts_unchanged():
    counts = _db_rows(
        "SELECT "
        "(SELECT COUNT(*) FROM equipment_model) AS equipment,"
        "(SELECT COUNT(*) FROM airflow_point) AS airflow,"
        "(SELECT COUNT(*) FROM cooling_performance) AS cooling,"
        "(SELECT COUNT(*) FROM heating_performance) AS heating,"
        "(SELECT COUNT(*) FROM sound_level) AS sound,"
        "(SELECT COUNT(*) FROM miraco_equipment_model) AS miraco,"
        "(SELECT COUNT(*) FROM rooftop_equipment_model) AS rooftop"
    )[0]
    assert counts == {
        "equipment": 9, "airflow": 211, "cooling": 2976, "heating": 1674,
        "sound": 210, "miraco": 14, "rooftop": 14,
    }


def test_heating_source_page_backfilled_for_718_models():
    rows = _db_rows(
        "SELECT e.system_model, COUNT(*) AS missing FROM heating_performance h "
        "JOIN equipment_model e ON e.id = h.equipment_model_id "
        "WHERE e.system_model IN ('53QDMT30-718','53QDMT36-718','53QDMT42-718') "
        "AND h.source_page IS NULL GROUP BY e.system_model"
    )
    assert rows == []


# ---------------------------------------------------------------------------
# Migration idempotence and reversibility
# ---------------------------------------------------------------------------

def test_migration_plan_is_empty_on_reconciled_database():
    specs = reconciliation.workbook_specs()
    reconciliation.assert_workbook_matches_pdf(specs)
    with sqlite3.connect(DB) as connection:
        connection.row_factory = sqlite3.Row
        assert reconciliation.build_plan(connection, specs) == []


def test_migration_apply_and_rollback_round_trip(tmp_path):
    scratch = tmp_path / "scratch.sqlite"
    shutil.copy2(DB, scratch)

    # Introduce the exact stale value the migration is meant to repair.
    with sqlite3.connect(scratch) as connection:
        connection.execute(
            "UPDATE equipment_model SET indoor_sound_dba = ? WHERE system_model = ?",
            ("48.2 / 42.4 / 40.8 @ 0.16 in.wg (High/Medium/Low)", MODEL),
        )
        connection.commit()
    corrupted_hash = reconciliation.sha256_file(scratch)

    evidence = reconciliation.apply(scratch, tmp_path / "backups")
    assert evidence["applied"] >= 1
    assert reconciliation.verify(scratch, reconciliation.workbook_specs()) == []
    with sqlite3.connect(scratch) as connection:
        value = connection.execute(
            "SELECT indoor_sound_dba FROM equipment_model WHERE system_model = ?", (MODEL,)
        ).fetchone()[0]
    assert value == "46.8 / 42.4 / 40.8"

    reconciliation.rollback(scratch, Path(evidence["backup"]))
    assert reconciliation.sha256_file(scratch) == corrupted_hash


def test_update_718_script_matches_the_reconciled_workbook():
    """The legacy updater must not be able to revert Phase 1c again.

    ``update_718_catalog.py`` once carried the pre-reconciliation transcription
    of 53QDMT30-718 (``3/8``, ``910``, ``48.2 ... @ 0.16 in.wg``). Running it
    overwrote the reconciled row and broke workbook/database consistency, so the
    script's constants are pinned to the workbook here.
    """
    import update_718_catalog

    row = next(
        r for r in _workbook_rows("Equipment_Models")
        if r["system_model"] == update_718_catalog.MODEL
    )
    for field, value in update_718_catalog.MODEL_VALUES.items():
        assert row[field] == value, f"{update_718_catalog.MODEL}.{field}"
