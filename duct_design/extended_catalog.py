"""Extended Duct Design reference data imported from the supplied workbook.

Only Duct_Roughness and Fitting_K_Coefficients are in the current import
scope. Other workbook worksheets remain intentionally excluded.
"""
from __future__ import annotations

import math
import sqlite3
from pathlib import Path
from typing import Any

SOURCE_WORKBOOK = "Duct_Design_Database_Additions_Final.xlsx"
SOURCE_SHA256 = "c5bc75c7646c97653059cf9b39bedcfa3fab70369dd2da9ab0fadaaa6bc92601"

ROUGHNESS_ROWS = (
    ("Galvanized steel", "Smooth, new", 0.0005, 0.15, "ASHRAE", 2),
    ("Galvanized steel", "Average construction", 0.0003, 0.09, "SMACNA", 3),
    ("Galvanized steel", "Poor / aged", 0.001, 0.3, "SMACNA", 4),
    ("Black carbon steel", "Smooth", 0.00015, 0.045, "ASHRAE", 5),
    ("Stainless steel", "Smooth", 0.00015, 0.045, "ASHRAE", 6),
    ("Aluminum", "Smooth", 0.00015, 0.045, "ASHRAE", 7),
    ("PVC-coated steel", "Smooth", 0.0005, 0.15, "ASHRAE", 8),
    ("Fibrous glass duct (rigid)", "-", 0.003, 0.9, "ASHRAE", 9),
    ("Fibrous glass duct liner", "-", 0.003, 0.9, "ASHRAE", 10),
    ("Flexible duct", "Fully extended", 0.003, 0.9, "ASHRAE", 11),
    ("Flexible duct", "Compressed (typical)", 0.01, 3.0, "ASHRAE", 12),
    ("Concrete", "Smooth", 0.001, 0.3, "ASHRAE", 13),
    ("Concrete", "Rough", 0.01, 3.0, "ASHRAE", 14),
    ("Galvanized spiral (round)", "-", 0.0003, 0.09, "SMACNA", 15),
)

# K values and reference-velocity labels are preserved as supplied. Numeric
# strings are parsed into k_value; formula strings remain k_expression only.
FITTING_ROWS = (
    ("CD3-0a", "90 deg radius elbow round", "R/D=0.5", 0.71, "Upstream (V1)", "AMCA / ASHRAE reference"),
    ("CD3-0b", "90 deg radius elbow round", "R/D=0.75", 0.33, "Upstream (V1)", "AMCA / ASHRAE reference"),
    ("CD3-1", "90 deg radius elbow round", "R/D=1.0", 0.22, "Upstream (V1)", "Die stamped / AMCA-ASHRAE (corrected from 0.45)"),
    ("CD3-2", "90 deg radius elbow round", "R/D=1.5", 0.15, "Upstream (V1)", "Preferred minimum; AMCA-ASHRAE (corrected from 0.22)"),
    ("CD3-3", "90 deg radius elbow round", "R/D=2.0", 0.13, "Upstream (V1)", "AMCA-ASHRAE (corrected from 0.15)"),
    ("CD3-4", "90 deg radius elbow round", "R/D=2.5", 0.12, "Upstream (V1)", "AMCA / ASHRAE"),
    ("CR3-1", "90 deg radius elbow rect", "R/W=1.0", "0.45", "Upstream (V1)", "-"),
    ("CR3-2", "90 deg radius elbow rect", "R/W=1.5", "0.25", "Upstream (V1)", "-"),
    ("CR3-3", "90 deg square-throat elbow", "R/W=0.5", "0.65", "Upstream (V1)", "V <= 1000 fpm"),
    ("CR3-4", "90 deg mitered elbow no vanes", "-", "1.25", "Upstream (V1)", "Avoid; use vanes"),
    ("CR3-5", "90 deg with turning vanes", "R=2 in S=1.5 in", "0.22", "Upstream (V1)", "-"),
    ("CR3-6", "90 deg with turning vanes", "R=4.5 in S=3.25 in", "0.18", "Upstream (V1)", "Large vanes"),
    ("CD4-1", "45 deg elbow round", "-", "0.18", "Upstream (V1)", "-"),
    ("CR4-1", "45 deg elbow rect", "-", "0.25", "Upstream (V1)", "-"),
    ("CR4-2", "45 deg square-throat (RE7-9)", "throat >= 4 in", "0.30", "Upstream (V1)", "-"),
    ("CR5-1", "45 deg lateral branch round", "-", "0.45", "Branch (Vb) or Combined (Vc) per ASHRAE", " | Varies with Q_b/Q_c & A_b/A_c"),
    ("CR5-2", "45 deg lateral branch rect", "Y=3 in", "0.60", "Branch (Vb) or Combined (Vc) per ASHRAE", " | Varies with Q_b/Q_c & A_b/A_c"),
    ("CR6-1", "Tee straight flow", "-", "0.20", "Upstream (V1)", "-"),
    ("CR6-2", "Tee branch flow", "-", "1.00", "Branch (Vb) or Combined (Vc) per ASHRAE", " | Varies with Q_b/Q_c & A_b/A_c"),
    ("ER1-1", "Sudden expansion", "-", "(1-A1/A2)^2", "Upstream (V1)", "Formula"),
    ("ER2-1", "Gradual expansion 15 deg", "-", "0.12", "Upstream (V1)", "-"),
    ("ER2-2", "Gradual expansion 30 deg", "-", "0.25", "Upstream (V1)", "-"),
    ("ER3-1", "Sudden contraction", "-", "0.5*(1-A2/A1)", "Downstream (V2)", "Formula"),
    ("ER4-1", "Gradual contraction 15 deg", "-", "0.08", "Downstream (V2)", "-"),
    ("ER5-1", "Offset type 1 (angled)", "theta <= 15 deg", "0.12", "Upstream (V1)", "-"),
    ("ER5-2", "Offset type 2 (mitered)", "theta <= 60 deg", "0.40", "Upstream (V1)", "-"),
    ("ER5-3", "Offset type 3 (ogee)", "throat R >= 6 in", "0.20", "Upstream (V1)", "-"),
    ("IN1-1", "Entry sharp edge", "-", "0.50", "Upstream (V1)", "-"),
    ("IN1-2", "Entry bellmouth", "R=A/5", "0.05", "Upstream (V1)", "-"),
    ("IN1-3", "Entry rounded", "-", "0.15", "Upstream (V1)", "-"),
    ("EX1-1", "Exit to atmosphere", "-", "1.00", "Upstream (V1)", "Always"),
    ("OB1-1", "Obstruction transition", "A+B >= 1.25C", "0.20", "Upstream (V1)", "per SMACNA"),
    ("ST1-1", "Streamliner", "L/H = 0.5-2", "0.10", "Upstream (V1)", "-"),
)

_FITTING_TYPE_BY_ID = {
    **{key: "ELBOW_ROUND" for key in ("CD3-0a", "CD3-0b", "CD3-1", "CD3-2", "CD3-3", "CD3-4", "CD3-4")},
    "CD4-1": "ELBOW_45_ROUND",
    "CR3-1": "ELBOW_90_RECTANGULAR",
    "CR3-2": "ELBOW_90_RECTANGULAR",
    "CR3-3": "ELBOW_RECTANGULAR_NO_TURNING_VANES",
    "CR3-4": "ELBOW_RECTANGULAR_NO_TURNING_VANES",
    "CR3-5": "ELBOW_RECTANGULAR_TURNING_VANES",
    "CR3-6": "ELBOW_RECTANGULAR_TURNING_VANES",
    "CR4-1": "ELBOW_45_RECTANGULAR",
    "CR4-2": "ELBOW_45_RECTANGULAR",
    "CR5-1": "LATERAL",
    "CR5-2": "LATERAL",
    "CR6-1": "TEE_STRAIGHT_THROUGH",
    "CR6-2": "TEE_BRANCH",
    "ER1-1": "SUDDEN_EXPANSION",
    "ER2-1": "TRANSITION_DIVERGING",
    "ER2-2": "TRANSITION_DIVERGING",
    "ER3-1": "SUDDEN_CONTRACTION",
    "ER4-1": "TRANSITION_CONVERGING",
    "ER5-1": "OTHER",
    "ER5-2": "OTHER",
    "ER5-3": "OTHER",
    "IN1-1": "ENTRANCE",
    "IN1-2": "ENTRANCE",
    "IN1-3": "ENTRANCE",
    "EX1-1": "EXIT",
    "OB1-1": "OTHER",
    "ST1-1": "OTHER",
}


def _parse_k(raw: Any) -> tuple[float | None, str | None]:
    if isinstance(raw, bool) or raw is None:
        return None, str(raw) if raw is not None else None
    if isinstance(raw, (int, float)):
        value = float(raw)
        return (value, None) if math.isfinite(value) and value >= 0 else (None, str(raw))
    text = str(raw).strip()
    try:
        value = float(text)
    except ValueError:
        return None, text
    return (value, None) if math.isfinite(value) and value >= 0 else (None, text)


def _reference_velocity(raw: str) -> str | None:
    if raw.startswith("Upstream"):
        return "INLET"
    if raw.startswith("Downstream"):
        return "OUTLET"
    return None


def _record_status(fitting_id: str, k_value: float | None, reference: str | None) -> str:
    fitting_type = _FITTING_TYPE_BY_ID.get(fitting_id)
    # Tee rows require a velocity definition that matches the engine's tee
    # contract. The workbook's V1 or "Vb or Vc" labels do not establish it.
    if fitting_id in {"CR6-1", "CR6-2"}:
        return "UNSUPPORTED"
    return "PROVISIONAL" if k_value is not None and reference is not None and fitting_type else "UNSUPPORTED"


def seed_extended_duct_reference_tables(connection: sqlite3.Connection) -> None:
    """Create and populate the two in-scope tables in the staging database."""
    connection.executescript(
        """
        CREATE TABLE duct_roughness (
            id INTEGER PRIMARY KEY,
            material TEXT NOT NULL,
            condition TEXT NOT NULL,
            roughness_ft REAL NOT NULL CHECK (roughness_ft >= 0),
            roughness_mm REAL NOT NULL CHECK (roughness_mm >= 0),
            source TEXT NOT NULL,
            source_sheet TEXT NOT NULL,
            source_row INTEGER NOT NULL,
            source_workbook TEXT NOT NULL,
            source_sha256 TEXT NOT NULL,
            UNIQUE(material, condition)
        );
        CREATE INDEX idx_duct_roughness_material
            ON duct_roughness(material, condition);

        CREATE TABLE duct_fitting_coefficient (
            fitting_id TEXT PRIMARY KEY,
            fitting_type_raw TEXT NOT NULL,
            subtype TEXT NOT NULL,
            k_raw TEXT NOT NULL,
            k_value REAL,
            k_expression TEXT,
            fitting_type TEXT,
            reference_velocity_raw TEXT NOT NULL,
            reference_velocity TEXT,
            notes TEXT NOT NULL,
            validity TEXT NOT NULL CHECK (validity IN ('PROVISIONAL', 'UNSUPPORTED')),
            source_sheet TEXT NOT NULL,
            source_row INTEGER NOT NULL,
            source_workbook TEXT NOT NULL,
            source_sha256 TEXT NOT NULL,
            CHECK ((k_value IS NULL) OR (k_expression IS NULL))
        );
        CREATE INDEX idx_duct_fitting_type
            ON duct_fitting_coefficient(fitting_type, validity);
        """
    )
    connection.executemany(
        """
        INSERT INTO duct_roughness (
            material, condition, roughness_ft, roughness_mm, source,
            source_sheet, source_row, source_workbook, source_sha256
        ) VALUES (?, ?, ?, ?, ?, 'Duct_Roughness', ?, ?, ?)
        """,
        [
            (material, condition, roughness_ft, roughness_mm, source, row, SOURCE_WORKBOOK, SOURCE_SHA256)
            for material, condition, roughness_ft, roughness_mm, source, row in ROUGHNESS_ROWS
        ],
    )
    fitting_values = []
    for index, row in enumerate(FITTING_ROWS, start=2):
        fitting_id, fitting_type_raw, subtype, raw_k, raw_velocity, notes = row
        k_value, k_expression = _parse_k(raw_k)
        normalized_type = _FITTING_TYPE_BY_ID.get(fitting_id)
        normalized_velocity = _reference_velocity(raw_velocity)
        validity = _record_status(fitting_id, k_value, normalized_velocity)
        fitting_values.append((
            fitting_id, fitting_type_raw, subtype, str(raw_k), k_value,
            k_expression, normalized_type, raw_velocity, normalized_velocity,
            notes, validity, "Fitting_K_Coefficients", index, SOURCE_WORKBOOK, SOURCE_SHA256,
        ))
    connection.executemany(
        """
        INSERT INTO duct_fitting_coefficient (
            fitting_id, fitting_type_raw, subtype, k_raw, k_value, k_expression,
            fitting_type, reference_velocity_raw, reference_velocity, notes,
            validity, source_sheet, source_row, source_workbook, source_sha256
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        fitting_values,
    )
    connection.executemany(
        "INSERT OR REPLACE INTO duct_catalog_metadata (key, value) VALUES (?, ?)",
        (
            ("extended_source_workbook", SOURCE_WORKBOOK),
            ("extended_source_sha256", SOURCE_SHA256),
            ("extended_import_scope", "Duct_Roughness and Fitting_K_Coefficients only; all other worksheets excluded"),
            ("fitting_coefficient_policy", "Imported coefficients remain PROVISIONAL; formula-based, ambiguous-reference, and unsupported fitting rows are not exposed as engine-ready coefficients."),
        ),
    )


def validate_extended_duct_reference_tables(connection: sqlite3.Connection) -> None:
    """Validate row counts, source provenance, and safe coefficient typing."""
    expected = {
        "duct_roughness": len(ROUGHNESS_ROWS),
        "duct_fitting_coefficient": len(FITTING_ROWS),
    }
    for table, count in expected.items():
        actual = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        if actual != count:
            raise ValueError(f"{table}: expected {count} records, found {actual}")
    invalid_roughness = connection.execute(
        """
        SELECT COUNT(*) FROM duct_roughness
        WHERE ABS(roughness_mm - roughness_ft * 304.8) > 0.051
           OR roughness_mm < 0 OR roughness_ft < 0
        """
    ).fetchone()[0]
    if invalid_roughness:
        raise ValueError("duct_roughness contains inconsistent ft/mm values")
    duplicate_keys = connection.execute(
        """
        SELECT COUNT(*) FROM (
            SELECT material, condition FROM duct_roughness
            GROUP BY material, condition HAVING COUNT(*) > 1
        )
        """
    ).fetchone()[0]
    if duplicate_keys:
        raise ValueError("duct_roughness contains duplicate material/condition keys")
    formula_count = connection.execute(
        "SELECT COUNT(*) FROM duct_fitting_coefficient WHERE k_expression IS NOT NULL"
    ).fetchone()[0]
    if formula_count != 2:
        raise ValueError(f"duct_fitting_coefficient: expected 2 formula records, found {formula_count}")
    invalid_numeric = connection.execute(
        "SELECT COUNT(*) FROM duct_fitting_coefficient WHERE k_value < 0 OR k_value != k_value"
    ).fetchone()[0]
    if invalid_numeric:
        raise ValueError("duct_fitting_coefficient contains invalid numeric K values")
    provenance_count = connection.execute(
        "SELECT COUNT(*) FROM duct_catalog_metadata WHERE key IN "
        "('extended_source_workbook', 'extended_source_sha256', 'extended_import_scope')"
    ).fetchone()[0]
    if provenance_count != 3:
        raise ValueError("Extended Duct catalog provenance metadata is incomplete")


def list_duct_roughness(db_path: str | Path) -> tuple[dict[str, Any], ...]:
    """Return roughness records with source provenance."""
    path = Path(db_path)
    if not path.is_file():
        return ()
    try:
        with sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True) as connection:
            rows = connection.execute(
                """
                SELECT material, condition, roughness_ft, roughness_mm, source,
                       source_sheet, source_row, source_workbook, source_sha256
                FROM duct_roughness ORDER BY material, condition
                """
            ).fetchall()
    except sqlite3.Error:
        return ()
    return tuple({
        "material": row[0], "condition": row[1], "roughness_ft": row[2],
        "roughness_mm": row[3], "source": row[4], "source_sheet": row[5],
        "source_row": row[6], "source_workbook": row[7], "source_sha256": row[8],
    } for row in rows)


def get_duct_roughness(db_path: str | Path, material: str, condition: str) -> dict[str, Any] | None:
    """Return an exact material/condition roughness selection; never guess."""
    if not isinstance(material, str) or not material.strip() or not isinstance(condition, str) or not condition.strip():
        return None
    path = Path(db_path)
    if not path.is_file():
        return None
    try:
        with sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True) as connection:
            row = connection.execute(
                """
                SELECT material, condition, roughness_ft, roughness_mm, source,
                       source_sheet, source_row, source_workbook, source_sha256
                FROM duct_roughness WHERE material=? AND condition=?
                """,
                (material, condition),
            ).fetchone()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    return {
        "material": row[0], "condition": row[1], "roughness_ft": row[2],
        "roughness_mm": row[3], "source": row[4], "source_sheet": row[5],
        "source_row": row[6], "source_workbook": row[7], "source_sha256": row[8],
    }


def list_fitting_coefficients(db_path: str | Path) -> tuple[dict[str, Any], ...]:
    """Return all imported fitting records, including unsupported raw formulas."""
    path = Path(db_path)
    if not path.is_file():
        return ()
    try:
        with sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True) as connection:
            rows = connection.execute(
                """
                SELECT fitting_id, fitting_type_raw, subtype, k_raw, k_value,
                       k_expression, fitting_type, reference_velocity_raw,
                       reference_velocity, notes, validity, source_sheet,
                       source_row, source_workbook, source_sha256
                FROM duct_fitting_coefficient ORDER BY fitting_id
                """
            ).fetchall()
    except sqlite3.Error:
        return ()
    names = (
        "fitting_id", "fitting_type_raw", "subtype", "k_raw", "k_value",
        "k_expression", "fitting_type", "reference_velocity_raw",
        "reference_velocity", "notes", "validity", "source_sheet",
        "source_row", "source_workbook", "source_sha256",
    )
    return tuple(dict(zip(names, row)) for row in rows)


def get_fitting_coefficient(db_path: str | Path, fitting_id: str):
    """Return an engine coefficient only when its K/type/reference are usable.

    All imported coefficients are PROVISIONAL. Formula-based, ambiguous
    reference-velocity, and unsupported fitting rows remain catalog-only.
    """
    if not isinstance(fitting_id, str) or not fitting_id.strip():
        return None
    path = Path(db_path)
    if not path.is_file():
        return None
    try:
        with sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True) as connection:
            row = connection.execute(
                """
                SELECT fitting_id, fitting_type, k_value, reference_velocity,
                       notes, source_sheet, source_row, source_workbook, validity
                FROM duct_fitting_coefficient
                WHERE fitting_id=? AND validity='PROVISIONAL'
                """,
                (fitting_id,),
            ).fetchone()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    from .fitting.models import (
        CoefficientSource, CoefficientValidity, FittingCoefficient,
        FittingType, ReferenceVelocity,
    )
    try:
        fitting_type = FittingType(row[1])
        reference_velocity = ReferenceVelocity(row[3])
    except (TypeError, ValueError):
        return None
    return FittingCoefficient(
        coefficient_id=row[0],
        fitting_type=fitting_type,
        k=float(row[2]),
        reference_velocity=reference_velocity,
        source=CoefficientSource.CATALOG_REFERENCE,
        source_reference=f"{row[7]}:{row[5]} row {row[6]}",
        validity=CoefficientValidity.PROVISIONAL,
        restrictions=row[4] if row[4] and row[4] != "-" else None,
        source_document=row[7],
    )


__all__ = [
    "FITTING_ROWS", "ROUGHNESS_ROWS", "SOURCE_SHA256", "SOURCE_WORKBOOK",
    "get_fitting_coefficient", "get_duct_roughness", "list_fitting_coefficients",
    "list_duct_roughness", "seed_extended_duct_reference_tables",
    "validate_extended_duct_reference_tables",
]
