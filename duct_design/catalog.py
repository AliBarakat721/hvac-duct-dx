"""Database-backed Duct reference data sourced from the McQuay workbook.

Only the Duct_Air, Equations, and Conversions worksheets are represented here.
Pipe-only worksheets are deliberately excluded from the Duct Design catalog.
"""
from __future__ import annotations

import math
import sqlite3
from functools import lru_cache
from pathlib import Path
from typing import Any

from app_meta import database_path

SOURCE_WORKBOOK = "mcquay_data(1).xlsx"
SOURCE_SHA256 = "9c79142b569dc2c8ab47072115e3257f570777f23c9672f4691c6a64d2d4a770"

# Values are transcribed verbatim from Duct_Air; conversions are applied when
# seeding the internal database. RH=None denotes the workbook's STP row.
AIR_ROWS = (
    ("68°F Air STP", 20.0, None, 0.0432, 0.075, 0.24, 2),
    ("55°F 97% RH", 13.0, 97.0, 0.0428, 0.0759, 0.24, 3),
    ("75°F 50% RH", 25.0, 50.0, 0.0441, 0.0731, 0.24, 4),
    ("100°F 23% RH", 37.0, 23.0, 0.04572, 0.06982, 0.24, 5),
    ("125°F 11% RH", 52.0, 11.0, 0.04734, 0.06685, 0.24, 6),
)

EQUATION_ROWS = (
    ("Pipe/Duct", "Re < 2000: f = 64 / Re", "Laminar", 4),
    ("Pipe/Duct", "1/√f = −2·log10( ε/(3.7·D) + 2.51/(Re·√f) )", "Colebrook، بالتكرار", 5),
    ("Duct", "De = 1.3 · (H·W)^0.625 / (H+W)^0.25", "القطر المكافئ", 8),
    ("Duct", "Pv (in.WC) = ρ · (V/1097)²", "V fpm", 9),
)

CONVERSION_ROWS = (
    ("L/s per cfm", 0.47195, 2),
    ("m/s per fpm", 0.00508, 3),
    ("mm per in", 25.4, 4),
    ("kg/m³ per lb/ft³", 16.01859, 5),
    ("kg/m·h per lb/ft·h", 1.48818, 6),
    ("kJ/kg·°C per Btu/lb·°F", 4.18654, 7),
    ("Pa/m per in.WC/100ft (كما بالبرنامج)", 8.16273, 8),
    ("Pa per in.WC", 248.8, 10),
)


def seed_duct_reference_tables(connection: sqlite3.Connection) -> None:
    """Create and populate the Duct reference tables in a staging database."""
    connection.executescript(
        """
        CREATE TABLE duct_air_property (
            id INTEGER PRIMARY KEY,
            condition TEXT NOT NULL UNIQUE,
            temperature_c REAL NOT NULL,
            relative_humidity_pct REAL,
            viscosity_pa_s REAL NOT NULL CHECK (viscosity_pa_s > 0),
            density_kg_m3 REAL NOT NULL CHECK (density_kg_m3 > 0),
            specific_heat_j_kg_k REAL NOT NULL CHECK (specific_heat_j_kg_k > 0),
            source_sheet TEXT NOT NULL,
            source_row INTEGER NOT NULL,
            source_workbook TEXT NOT NULL,
            source_sha256 TEXT NOT NULL
        );
        CREATE INDEX idx_duct_air_property_state
            ON duct_air_property(temperature_c, relative_humidity_pct);

        CREATE TABLE duct_equation_reference (
            id INTEGER PRIMARY KEY,
            module TEXT NOT NULL,
            equation TEXT NOT NULL,
            note TEXT NOT NULL,
            source_sheet TEXT NOT NULL,
            source_row INTEGER NOT NULL,
            source_workbook TEXT NOT NULL,
            source_sha256 TEXT NOT NULL
        );

        CREATE TABLE duct_unit_conversion (
            id INTEGER PRIMARY KEY,
            conversion TEXT NOT NULL UNIQUE,
            factor REAL NOT NULL CHECK (factor > 0),
            source_sheet TEXT NOT NULL,
            source_row INTEGER NOT NULL,
            source_workbook TEXT NOT NULL,
            source_sha256 TEXT NOT NULL
        );

        CREATE TABLE duct_catalog_metadata (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )

    air_values = []
    for condition, temp_c, rh, viscosity, density, cp, source_row in AIR_ROWS:
        air_values.append((
            condition,
            temp_c,
            rh,
            viscosity * 1.48818 / 3600.0,
            density * 16.01859,
            cp * 4.18654 * 1000.0,
            "Duct_Air",
            source_row,
            SOURCE_WORKBOOK,
            SOURCE_SHA256,
        ))
    connection.executemany(
        """
        INSERT INTO duct_air_property (
            condition, temperature_c, relative_humidity_pct,
            viscosity_pa_s, density_kg_m3, specific_heat_j_kg_k,
            source_sheet, source_row, source_workbook, source_sha256
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        air_values,
    )

    connection.executemany(
        """
        INSERT INTO duct_equation_reference (
            module, equation, note, source_sheet, source_row,
            source_workbook, source_sha256
        ) VALUES (?, ?, ?, 'Equations', ?, ?, ?)
        """,
        [
            (module, equation, note, source_row, SOURCE_WORKBOOK, SOURCE_SHA256)
            for module, equation, note, source_row in EQUATION_ROWS
        ],
    )
    connection.executemany(
        """
        INSERT INTO duct_unit_conversion (
            conversion, factor, source_sheet, source_row,
            source_workbook, source_sha256
        ) VALUES (?, ?, 'Conversions', ?, ?, ?)
        """,
        [
            (name, factor, source_row, SOURCE_WORKBOOK, SOURCE_SHA256)
            for name, factor, source_row in CONVERSION_ROWS
        ],
    )
    connection.executemany(
        "INSERT INTO duct_catalog_metadata (key, value) VALUES (?, ?)",
        (
            ("source_workbook", SOURCE_WORKBOOK),
            ("source_sha256", SOURCE_SHA256),
            ("import_scope", "Duct_Air, shared Pipe/Duct and Duct equations, Duct-relevant conversions; pipe-only data excluded"),
            ("pressure_basis_note", "Workbook does not explicitly state absolute pressure; tabulated density is served only at 101.325 kPa, while viscosity is pressure-independent."),
            ("design_status", "REFERENCE_DATA_NOT_A_COMPLETE_DUCT_CATALOG"),
        ),
    )


def validate_duct_reference_tables(connection: sqlite3.Connection) -> None:
    """Fail a database build if the expected Duct reference data is incomplete."""
    expected = {
        "duct_air_property": len(AIR_ROWS),
        "duct_equation_reference": len(EQUATION_ROWS),
        "duct_unit_conversion": len(CONVERSION_ROWS),
    }
    for table, count in expected.items():
        actual = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        if actual != count:
            raise ValueError(f"{table}: expected {count} records, found {actual}")
    missing_metadata = connection.execute(
        "SELECT COUNT(*) FROM duct_catalog_metadata "
        "WHERE key IN ('source_workbook', 'source_sha256', 'design_status')"
    ).fetchone()[0]
    if missing_metadata != 3:
        raise ValueError("Duct catalog provenance metadata is incomplete")
    integrity = connection.execute("PRAGMA foreign_key_check").fetchall()
    if integrity:
        raise ValueError(f"Duct catalog foreign-key validation failed: {integrity!r}")


class DuctCatalogRepository:
    """Read-only access to Duct reference data in the application's SQLite DB."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else database_path()

    def _connect(self) -> sqlite3.Connection | None:
        if not self.db_path.is_file():
            return None
        uri = f"file:{self.db_path.resolve().as_posix()}?mode=ro"
        try:
            return sqlite3.connect(uri, uri=True, timeout=2.0)
        except sqlite3.Error:
            return None

    @lru_cache(maxsize=64)
    def get_air_properties(
        self,
        temperature_c: float,
        *,
        absolute_pressure_kpa: float = 101.325,
        relative_humidity_pct: float | None = None,
    ) -> tuple[float, float] | None:
        """Return (density kg/m³, viscosity Pa·s) for an exact catalog state.

        The workbook does not explicitly state a pressure basis. Therefore
        tabulated values are served only at 101.325 kPa; other pressures use
        the engine's established formula fallback. Humidity is never guessed.
        """
        if not math.isfinite(temperature_c) or not math.isfinite(absolute_pressure_kpa):
            return None
        if absolute_pressure_kpa <= 0 or not math.isclose(absolute_pressure_kpa, 101.325, abs_tol=0.01):
            return None
        connection = self._connect()
        if connection is None:
            return None
        try:
            if relative_humidity_pct is None:
                row = connection.execute(
                    """
                    SELECT density_kg_m3, viscosity_pa_s
                    FROM duct_air_property
                    WHERE ABS(temperature_c - ?) < 0.011
                      AND relative_humidity_pct IS NULL
                    ORDER BY id LIMIT 1
                    """,
                    (temperature_c,),
                ).fetchone()
            else:
                row = connection.execute(
                    """
                    SELECT density_kg_m3, viscosity_pa_s
                    FROM duct_air_property
                    WHERE ABS(temperature_c - ?) < 0.011
                      AND ABS(relative_humidity_pct - ?) < 0.011
                    ORDER BY id LIMIT 1
                    """,
                    (temperature_c, relative_humidity_pct),
                ).fetchone()
            if row is None:
                return None
            return float(row[0]), float(row[1])
        except sqlite3.Error:
            return None
        finally:
            connection.close()

    @lru_cache(maxsize=64)
    def get_air_viscosity(
        self,
        temperature_c: float,
        relative_humidity_pct: float | None = None,
    ) -> float | None:
        """Return tabulated dynamic viscosity for an exact temperature/RH state.

        Dynamic viscosity is treated as pressure-independent. Density remains
        gated by the workbook's undocumented pressure basis.
        """
        if not math.isfinite(temperature_c):
            return None
        connection = self._connect()
        if connection is None:
            return None
        try:
            if relative_humidity_pct is None:
                row = connection.execute(
                    """
                    SELECT viscosity_pa_s FROM duct_air_property
                    WHERE ABS(temperature_c - ?) < 0.011
                      AND relative_humidity_pct IS NULL
                    ORDER BY id LIMIT 1
                    """,
                    (temperature_c,),
                ).fetchone()
            else:
                row = connection.execute(
                    """
                    SELECT viscosity_pa_s FROM duct_air_property
                    WHERE ABS(temperature_c - ?) < 0.011
                      AND ABS(relative_humidity_pct - ?) < 0.011
                    ORDER BY id LIMIT 1
                    """,
                    (temperature_c, relative_humidity_pct),
                ).fetchone()
            return float(row[0]) if row is not None else None
        except sqlite3.Error:
            return None
        finally:
            connection.close()

    @lru_cache(maxsize=64)
    def get_conversion_factor(self, conversion: str) -> float | None:
        """Return a named conversion factor, or None when it is not in the DB."""
        connection = self._connect()
        if connection is None:
            return None
        try:
            row = connection.execute(
                "SELECT factor FROM duct_unit_conversion WHERE conversion = ?",
                (conversion,),
            ).fetchone()
            return float(row[0]) if row is not None else None
        except sqlite3.Error:
            return None
        finally:
            connection.close()


    def list_duct_roughness(self) -> tuple[dict[str, Any], ...]:
        """Return all material/condition roughness options with provenance."""
        from .extended_catalog import list_duct_roughness
        return list_duct_roughness(self.db_path)

    def get_duct_roughness(self, material: str, condition: str) -> dict[str, Any] | None:
        """Return an exact material/condition selection; never infer a condition."""
        from .extended_catalog import get_duct_roughness
        return get_duct_roughness(self.db_path, material, condition)

    def list_fitting_coefficients(self) -> tuple[dict[str, Any], ...]:
        """Return imported coefficients, including unsupported source records."""
        from .extended_catalog import list_fitting_coefficients
        return list_fitting_coefficients(self.db_path)

    def get_fitting_coefficient(self, fitting_id: str):
        """Return a provisional engine coefficient only when its definition is usable."""
        from .extended_catalog import get_fitting_coefficient
        return get_fitting_coefficient(self.db_path, fitting_id)

    @lru_cache(maxsize=1)
    def list_air_conditions(self) -> tuple[dict[str, Any], ...]:
        """Return catalog air conditions with provenance for future UI selection."""
        connection = self._connect()
        if connection is None:
            return ()
        try:
            rows = connection.execute(
                """
                SELECT condition, temperature_c, relative_humidity_pct,
                       density_kg_m3, viscosity_pa_s, specific_heat_j_kg_k,
                       source_sheet, source_row
                FROM duct_air_property ORDER BY temperature_c
                """
            ).fetchall()
            return tuple(
                {
                    "condition": row[0],
                    "temperature_c": row[1],
                    "relative_humidity_pct": row[2],
                    "density_kg_m3": row[3],
                    "viscosity_pa_s": row[4],
                    "specific_heat_j_kg_k": row[5],
                    "source_sheet": row[6],
                    "source_row": row[7],
                }
                for row in rows
            )
        except sqlite3.Error:
            return ()
        finally:
            connection.close()
