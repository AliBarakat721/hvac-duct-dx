"""SQLite access for the equipment selection engine."""
from __future__ import annotations

import sqlite3


class EquipmentRepository:
    """Read-only repository over the existing equipment database connection."""

    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection
        self._speed_cache: dict[tuple[str, int | str], set[str]] = {}

    def table(self, prefix: str, name: str) -> str:
        return f"{prefix}{name}"

    def execute(self, sql: str, parameters=()):
        return self.connection.execute(sql, parameters)

    def available_speeds(self, table_name: str, equipment_model_id) -> set[str]:
        cache_key = (table_name, equipment_model_id)
        if cache_key not in self._speed_cache:
            self._speed_cache[cache_key] = {
                row[0]
                for row in self.execute(
                    f"""SELECT DISTINCT fan_speed FROM {table_name}
                        WHERE equipment_model_id=? AND fan_speed IS NOT NULL""",
                    (equipment_model_id,),
                )
                if row[0]
            }
        return self._speed_cache[cache_key]

    def anomaly_filter(self, table_name: str) -> tuple[str, bool]:
        try:
            columns = {
                row[1]
                for row in self.execute(f"PRAGMA table_info({table_name})").fetchall()
            }
        except sqlite3.OperationalError:
            return "", False
        if "is_anomaly" in columns:
            return " AND COALESCE(is_anomaly, 0)=0", True
        return "", False
