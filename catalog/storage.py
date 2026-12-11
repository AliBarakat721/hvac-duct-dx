"""Physical storage for canonical catalog records.

Each catalog owns a table prefix (``""`` for the original QDMT duct-split
catalog, ``"miraco_"``, ``"rooftop_"``, or a new prefix for a newly imported
catalog). Tables are created with the same shape the existing catalogs use, so
the equipment selection engine can read a brand-new catalog with no code
change, plus a few additive columns that carry the canonical identity and
provenance.

Two rules matter for data integrity:

* The physical column keeps the **original** printed value (``3/8\u201d``), which
  is what an engineer auditing against the PDF expects to see. The canonical
  value (``3/8``) is produced at the boundary by
  :func:`catalog.normalization.canonical_inch` when records are read back.
* A missing value is stored as ``NULL``, never as ``0``.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .errors import CatalogImportError
from .normalization import canonical_inch, parse_dimensions_mm, parse_power_supply
from .schema import INCH_FIELDS, CanonicalEquipment, CatalogProvenance
from .units import cfm_to_m3h, inwg_to_pa

#: Logical roles -> table suffix.
TABLE_SUFFIXES = {
    "equipment": "equipment_model",
    "cooling": "cooling_performance",
    "airflow": "airflow_point",
    "sound": "sound_level",
    "heating": "heating_performance",
}

EQUIPMENT_COLUMNS = (
    ("id", "INTEGER PRIMARY KEY AUTOINCREMENT"),
    ("equipment_id", "TEXT"),
    ("system_model", "TEXT"),
    ("manufacturer", "TEXT"),
    ("category", "TEXT"),
    ("nominal_class_kbtu", "REAL"),
    ("indoor_model", "TEXT"),
    ("outdoor_model", "TEXT"),
    ("rated_cooling_btuh", "REAL"),
    ("rated_cooling_input_w", "REAL"),
    ("cooling_current_a", "REAL"),
    ("rated_heating_btuh", "REAL"),
    ("eer_btu_wh", "REAL"),
    ("eer_ww", "REAL"),
    ("cop_ww", "REAL"),
    ("max_esp_inwg", "REAL"),
    ("indoor_weight_kg", "REAL"),
    ("indoor_dimensions_mm", "TEXT"),
    ("power_supply", "TEXT"),
    ("compressor_type", "TEXT"),
    ("refrigerant_type", "TEXT"),
    ("outdoor_sound_dba", "REAL"),
    ("outdoor_dimensions_mm", "TEXT"),
    ("outdoor_weight_kg", "REAL"),
    ("pipe_liquid_inch", "TEXT"),
    ("pipe_gas_inch", "TEXT"),
    ("max_pipe_length_m", "REAL"),
    ("max_height_diff_m", "REAL"),
    ("drain_hose_mm", "REAL"),
    ("nominal_airflow_cfm", "TEXT"),
    ("nominal_airflow_m3h", "TEXT"),
    ("indoor_sound_dba", "TEXT"),
    ("heating_input_w", "REAL"),
    ("heating_current_a", "REAL"),
    ("catalog_id", "TEXT"),
    ("catalog_version", "TEXT"),
    ("source_page", "INTEGER"),
    ("verification_status", "TEXT"),
    ("provenance_json", "TEXT"),
)

COOLING_COLUMNS = (
    ("id", "INTEGER PRIMARY KEY AUTOINCREMENT"),
    ("equipment_model_id", "INTEGER"),
    ("esp_inwg", "REAL"),
    ("fan_speed", "TEXT"),
    ("airflow_cfm", "INTEGER"),
    ("indoor_db_c", "INTEGER"),
    ("indoor_wb_c", "INTEGER"),
    ("outdoor_db_c", "INTEGER"),
    ("total_capacity_btuh", "INTEGER"),
    ("sensible_capacity_btuh", "INTEGER"),
    ("input_w", "INTEGER"),
    ("source_page", "INTEGER"),
    ("is_anomaly", "INTEGER"),
)

AIRFLOW_COLUMNS = (
    ("id", "INTEGER PRIMARY KEY AUTOINCREMENT"),
    ("equipment_model_id", "INTEGER"),
    ("fan_speed", "TEXT"),
    ("esp_inwg", "REAL"),
    ("esp_pa", "INTEGER"),
    ("airflow_cfm", "INTEGER"),
    ("airflow_m3h", "INTEGER"),
)

SOUND_COLUMNS = (
    ("id", "INTEGER PRIMARY KEY AUTOINCREMENT"),
    ("equipment_model_id", "INTEGER"),
    ("fan_speed", "TEXT"),
    ("esp_inwg", "REAL"),
    ("esp_pa", "INTEGER"),
    ("sound_dba", "REAL"),
)

HEATING_COLUMNS = (
    ("id", "INTEGER PRIMARY KEY AUTOINCREMENT"),
    ("equipment_model_id", "INTEGER"),
    ("esp_inwg", "REAL"),
    ("fan_speed", "TEXT"),
    ("airflow_cfm", "INTEGER"),
    ("indoor_db_c", "INTEGER"),
    ("outdoor_condition", "TEXT"),
    ("total_capacity_btuh", "INTEGER"),
    ("input_w", "INTEGER"),
    ("source_page", "REAL"),
)

LAYOUT = {
    "equipment": EQUIPMENT_COLUMNS,
    "cooling": COOLING_COLUMNS,
    "airflow": AIRFLOW_COLUMNS,
    "sound": SOUND_COLUMNS,
    "heating": HEATING_COLUMNS,
}

#: Canonical field -> physical equipment column.
EQUIPMENT_FIELD_MAP = {
    "equipment_id": "equipment_id",
    "model": "system_model",
    "manufacturer": "manufacturer",
    "category": "category",
    "nominal_capacity_kbtu": "nominal_class_kbtu",
    "indoor_model": "indoor_model",
    "outdoor_model": "outdoor_model",
    "total_capacity_btuh": "rated_cooling_btuh",
    "cooling_input_w": "rated_cooling_input_w",
    "rated_heating_btuh": "rated_heating_btuh",
    "eer_btu_wh": "eer_btu_wh",
    "cop_ww": "cop_ww",
    "max_esp_inwg": "max_esp_inwg",
    "weight_kg": "indoor_weight_kg",
    "dimensions_mm": "indoor_dimensions_mm",
    "power_supply": "power_supply",
    "refrigerant": "refrigerant_type",
    "sound_dba": "indoor_sound_dba",
    "liquid_line_in": "pipe_liquid_inch",
    "gas_line_in": "pipe_gas_inch",
    "max_pipe_length_m": "max_pipe_length_m",
    "max_height_diff_m": "max_height_diff_m",
    "heating_input_w": "heating_input_w",
    "airflow_cfm": "nominal_airflow_cfm",
    "airflow_m3h": "nominal_airflow_m3h",
}


@dataclass(frozen=True)
class WriteResult:
    """Outcome of writing one catalog's records."""

    equipment_rows: int
    cooling_rows: int
    airflow_rows: int
    sound_rows: int
    heating_rows: int

    @property
    def total_rows(self) -> int:
        return (
            self.equipment_rows + self.cooling_rows + self.airflow_rows
            + self.sound_rows + self.heating_rows
        )

    def as_dict(self) -> dict[str, int]:
        return {
            "equipment_rows": self.equipment_rows,
            "cooling_rows": self.cooling_rows,
            "airflow_rows": self.airflow_rows,
            "sound_rows": self.sound_rows,
            "heating_rows": self.heating_rows,
            "total_rows": self.total_rows,
        }


def table_name(prefix: str, role: str) -> str:
    return f"{prefix}{TABLE_SUFFIXES[role]}"


def table_exists(connection: sqlite3.Connection, name: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def ensure_tables(connection: sqlite3.Connection, prefix: str) -> tuple[str, ...]:
    """Create the five catalog tables for ``prefix`` if they do not exist.

    Tables created by an earlier version of this module are upgraded in place:
    additive canonical columns (``manufacturer``, ``category``) are added when
    missing. Legacy tables that were not created here are left untouched.
    """
    created = []
    for role, columns in LAYOUT.items():
        name = table_name(prefix, role)
        if table_exists(connection, name):
            if role == "equipment":
                _add_missing_equipment_columns(connection, name, columns)
            continue
        body = ", ".join(f'"{column}" {declaration}' for column, declaration in columns)
        connection.execute(f'CREATE TABLE "{name}" ({body})')
        created.append(name)
    connection.execute(
        f'CREATE INDEX IF NOT EXISTS "idx_{prefix}equipment_id" '
        f'ON "{table_name(prefix, "equipment")}" (equipment_id)'
    )
    connection.execute(
        f'CREATE INDEX IF NOT EXISTS "idx_{prefix}cooling_model" '
        f'ON "{table_name(prefix, "cooling")}" (equipment_model_id, fan_speed)'
    )
    return tuple(created)


def _add_missing_equipment_columns(
    connection: sqlite3.Connection, name: str, columns: tuple[tuple[str, str], ...],
) -> tuple[str, ...]:
    """Add canonical columns that an older table created here is missing.

    Only tables that already carry the canonical identity column are touched, so
    the legacy QDMT/Miraco/Rooftop tables are never altered.
    """
    existing = {row[1] for row in connection.execute(f'PRAGMA table_info("{name}")')}
    if "equipment_id" not in existing:
        return ()
    added = []
    for column, declaration in columns:
        if column in existing or "PRIMARY KEY" in declaration.upper():
            continue
        connection.execute(f'ALTER TABLE "{name}" ADD COLUMN "{column}" {declaration}')
        added.append(column)
    return tuple(added)


def supports_canonical_writes(connection: sqlite3.Connection, prefix: str) -> bool:
    """True when the equipment table has the additive canonical columns."""
    name = table_name(prefix, "equipment")
    if not table_exists(connection, name):
        return False
    columns = {row[1] for row in connection.execute(f'PRAGMA table_info("{name}")')}
    return {"equipment_id", "provenance_json"} <= columns


def clear_catalog_rows(connection: sqlite3.Connection, prefix: str) -> int:
    """Delete every row belonging to one catalog prefix. Returns rows removed."""
    removed = 0
    equipment_table = table_name(prefix, "equipment")
    ids = []
    if table_exists(connection, equipment_table):
        ids = [row[0] for row in connection.execute(
            f'SELECT id FROM "{equipment_table}"'
        )]
    for role in ("cooling", "airflow", "sound", "heating"):
        name = table_name(prefix, role)
        if not table_exists(connection, name):
            continue
        if ids:
            placeholders = ",".join("?" * len(ids))
            removed += connection.execute(
                f'DELETE FROM "{name}" WHERE equipment_model_id IN ({placeholders})',
                ids,
            ).rowcount
        else:
            removed += connection.execute(f'DELETE FROM "{name}"').rowcount
    if table_exists(connection, equipment_table):
        removed += connection.execute(f'DELETE FROM "{equipment_table}"').rowcount
    return removed


def _original_value(record: CanonicalEquipment, name: str) -> Any:
    if name in INCH_FIELDS:
        return record.original.get(name, record.values.get(name))
    return record.values.get(name)


def write_records(
    connection: sqlite3.Connection,
    prefix: str,
    records: Iterable[CanonicalEquipment],
) -> WriteResult:
    """Insert canonical records and their performance points.

    The caller owns the transaction. Raises :class:`CatalogImportError` when the
    target tables were not created by this module, because writing into a
    legacy table would either fail or silently drop provenance.
    """
    ensure_tables(connection, prefix)
    if not supports_canonical_writes(connection, prefix):
        raise CatalogImportError(
            f"table {table_name(prefix, 'equipment')!r} exists without canonical "
            "columns; choose a dedicated table_prefix for imported catalogs"
        )

    equipment_table = table_name(prefix, "equipment")
    cooling_table = table_name(prefix, "cooling")
    airflow_table = table_name(prefix, "airflow")
    sound_table = table_name(prefix, "sound")
    heating_table = table_name(prefix, "heating")

    counts = {"equipment": 0, "cooling": 0, "airflow": 0, "sound": 0, "heating": 0}

    for record in records:
        row: dict[str, Any] = {column: None for column, _ in EQUIPMENT_COLUMNS}
        row.pop("id", None)
        for canonical, column in EQUIPMENT_FIELD_MAP.items():
            row[column] = _original_value(record, canonical)
        row["catalog_id"] = record.provenance.catalog_id if record.provenance else None
        row["catalog_version"] = (
            record.provenance.catalog_version if record.provenance else None
        )
        row["source_page"] = record.values.get("source_page")
        row["verification_status"] = record.values.get("verification_status")
        row["provenance_json"] = (
            json.dumps(record.provenance.as_dict(), sort_keys=True)
            if record.provenance else None
        )
        # Dimensions: keep the printed string and, when parseable, the numeric
        # width/height/depth are available through read_records().
        if row["indoor_dimensions_mm"] is None and record.values.get("dimensions_mm"):
            row["indoor_dimensions_mm"] = record.values["dimensions_mm"]

        columns = list(row)
        placeholders = ",".join("?" * len(columns))
        cursor = connection.execute(
            f'INSERT INTO "{equipment_table}" ({",".join(columns)}) VALUES ({placeholders})',
            [row[column] for column in columns],
        )
        equipment_model_id = cursor.lastrowid
        counts["equipment"] += 1

        airflow = record.values.get("airflow_cfm")
        esp = record.values.get("esp_inwg")
        fan_speed = record.values.get("fan_speed")
        esp_value = float(esp) if isinstance(esp, (int, float)) else None
        has_operating_point = (
            isinstance(fan_speed, str) and bool(fan_speed.strip())
            and esp_value is not None
        )
        if has_operating_point and isinstance(airflow, (int, float)) and airflow > 0:
            connection.execute(
                f'INSERT INTO "{airflow_table}" '
                "(equipment_model_id, fan_speed, esp_inwg, esp_pa, airflow_cfm, airflow_m3h) "
                "VALUES (?,?,?,?,?,?)",
                (equipment_model_id, fan_speed.strip(), esp_value, int(round(inwg_to_pa(esp_value))),
                 int(round(airflow)), int(round(cfm_to_m3h(airflow)))),
            )
            counts["airflow"] += 1

        sound = record.values.get("sound_dba")
        if has_operating_point and isinstance(sound, (int, float)) and sound > 0:
            connection.execute(
                f'INSERT INTO "{sound_table}" '
                "(equipment_model_id, fan_speed, esp_inwg, esp_pa, sound_dba) "
                "VALUES (?,?,?,?,?)",
                (equipment_model_id, fan_speed.strip(), esp_value,
                 int(round(inwg_to_pa(esp_value))), float(sound)),
            )
            counts["sound"] += 1

        total = record.values.get("total_capacity_btuh")
        sensible = record.values.get("sensible_capacity_btuh")
        indoor_db = record.values.get("indoor_db_c")
        indoor_wb = record.values.get("indoor_wb_c")
        outdoor_db = record.values.get("outdoor_db_c")
        if (
            has_operating_point
            and isinstance(total, (int, float))
            and isinstance(sensible, (int, float))
            and all(isinstance(value, (int, float)) for value in (indoor_db, indoor_wb, outdoor_db))
        ):
            connection.execute(
                f'INSERT INTO "{cooling_table}" '
                "(equipment_model_id, esp_inwg, fan_speed, airflow_cfm, indoor_db_c, "
                "indoor_wb_c, outdoor_db_c, total_capacity_btuh, sensible_capacity_btuh, "
                "input_w, source_page, is_anomaly) VALUES (?,?,?,?,?,?,?,?,?,?,?,0)",
                (
                    equipment_model_id, esp_value, fan_speed.strip(),
                    int(round(airflow)) if isinstance(airflow, (int, float)) else None,
                    float(indoor_db), float(indoor_wb), float(outdoor_db),
                    int(round(total)), int(round(sensible)),
                    int(round(record.values["cooling_input_w"]))
                    if isinstance(record.values.get("cooling_input_w"), (int, float)) else None,
                    record.values.get("source_page"),
                ),
            )
            counts["cooling"] += 1

        heating = record.values.get("rated_heating_btuh")
        heating_condition = record.values.get("heating_outdoor_condition")
        if (
            has_operating_point
            and isinstance(heating, (int, float)) and heating > 0
            and isinstance(heating_condition, str) and heating_condition.strip()
        ):
            connection.execute(
                f'INSERT INTO "{heating_table}" '
                "(equipment_model_id, esp_inwg, fan_speed, airflow_cfm, indoor_db_c, "
                "outdoor_condition, total_capacity_btuh, input_w, source_page) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    equipment_model_id, esp_value, fan_speed.strip(),
                    int(round(airflow)) if isinstance(airflow, (int, float)) else None,
                    float(indoor_db) if isinstance(indoor_db, (int, float)) else None,
                    heating_condition.strip(), int(round(heating)),
                    int(round(record.values["heating_input_w"]))
                    if isinstance(record.values.get("heating_input_w"), (int, float)) else None,
                    record.values.get("source_page"),
                ),
            )
            counts["heating"] += 1

    return WriteResult(
        equipment_rows=counts["equipment"],
        cooling_rows=counts["cooling"],
        airflow_rows=counts["airflow"],
        sound_rows=counts["sound"],
        heating_rows=counts["heating"],
    )


def count_records(connection: sqlite3.Connection, prefix: str) -> int:
    name = table_name(prefix, "equipment")
    if not table_exists(connection, name):
        return 0
    return int(connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0])


def snapshot_rows(connection: sqlite3.Connection, prefix: str) -> dict[str, list[dict[str, Any]]]:
    """Capture every row of one catalog for rollback."""
    snapshot: dict[str, list[dict[str, Any]]] = {}
    for role in LAYOUT:
        name = table_name(prefix, role)
        if not table_exists(connection, name):
            snapshot[name] = []
            continue
        cursor = connection.execute(f'SELECT * FROM "{name}"')
        columns = [description[0] for description in cursor.description]
        snapshot[name] = [dict(zip(columns, row)) for row in cursor.fetchall()]
    return snapshot


def restore_rows(
    connection: sqlite3.Connection,
    prefix: str,
    snapshot: Mapping[str, list[Mapping[str, Any]]],
) -> None:
    """Replace one catalog's rows with a previously captured snapshot."""
    clear_catalog_rows(connection, prefix)
    for name, rows in snapshot.items():
        if not rows:
            continue
        columns = list(rows[0])
        placeholders = ",".join("?" * len(columns))
        connection.executemany(
            f'INSERT INTO "{name}" ({",".join(columns)}) VALUES ({placeholders})',
            [[row[column] for column in columns] for row in rows],
        )


def read_records(
    connection: sqlite3.Connection,
    prefix: str,
    *,
    catalog_id: str | None = None,
) -> list[CanonicalEquipment]:
    """Read one catalog back as canonical records.

    Inch fields are canonicalized here, so ``3/8\u201d`` in storage becomes
    ``3/8`` for engineering code while the printed value stays untouched in the
    database.
    """
    name = table_name(prefix, "equipment")
    if not table_exists(connection, name):
        return []
    cursor = connection.execute(f'SELECT * FROM "{name}" ORDER BY id')
    columns = [description[0] for description in cursor.description]
    records: list[CanonicalEquipment] = []
    for raw in cursor.fetchall():
        row = dict(zip(columns, raw))
        provenance = None
        if row.get("provenance_json"):
            payload = json.loads(row["provenance_json"])
            provenance = CatalogProvenance(**{
                key: payload.get(key) for key in CatalogProvenance.__dataclass_fields__
            })
        values: dict[str, Any] = {}
        original: dict[str, Any] = {}
        for canonical, column in EQUIPMENT_FIELD_MAP.items():
            value = row.get(column)
            if canonical in INCH_FIELDS:
                if value is not None:
                    original[canonical] = value
                    value = canonical_inch(value)
            values[canonical] = value
        values["manufacturer"] = (
            row.get("manufacturer")
            or (provenance.manufacturer if provenance else None)
        )
        values["category"] = row.get("category")
        values["source_document"] = provenance.source_document if provenance else None
        values["source_page"] = row.get("source_page")
        values["verification_status"] = row.get("verification_status")
        dims = parse_dimensions_mm(row.get("indoor_dimensions_mm"))
        if dims:
            values["width_mm"], values["height_mm"], values["depth_mm"] = dims
        supply = parse_power_supply(row.get("power_supply"))
        values.update(supply)
        if values.get("airflow_cfm") is not None:
            try:
                values["airflow_cfm"] = float(values["airflow_cfm"])
            except (TypeError, ValueError):
                pass
        records.append(CanonicalEquipment(
            values=values, extensions={}, provenance=provenance, original=original,
        ))
    return records
