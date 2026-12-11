"""Characterization tests for ranking with strict operating-point validation.

The expected row ordering and source values remain independent of the extracted
engine; suitability now requires supported operating-point evidence.
"""
import os
import sqlite3
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import main  # noqa: E402
from equipment_selection import EquipmentRepository, EquipmentSelectionEngine  # noqa: E402


class _Widget:
    def __init__(self, value):
        self.value = value

    def text(self):
        return str(self.value)

    def isChecked(self):
        return bool(self.value)


def _legacy_app():
    app = main.App.__new__(main.App)
    app.conn = sqlite3.connect(main.DB)
    app._speed_cache = {}
    app.selection_engine = EquipmentSelectionEngine(EquipmentRepository(app.conn))
    app.capm = SimpleNamespace(value=lambda: 0)
    app.indoor_db_temp = _Widget(27)
    app.indoor_wb_temp = _Widget(19)
    app.heating_outdoor_condition = _Widget("2/1°C")
    app.ceiling_void = _Widget(0)
    app.ceiling_clear = _Widget(0)
    app.drain_run = _Widget(0)
    app.ceiling_enforce = _Widget(False)
    return app


def _search(app, prefix, label, *, btu, sensible, cfm, esp, heat,
            fan="High", phase="Any", outdoor=43, sound=0):
    return app._search_family(
        prefix, label, btu, sensible, cfm, esp, heat, fan, phase, outdoor, sound,
        esp_source_reference="characterization fixture / system schedule",
        esp_source_kind="USER_ENTERED",
    )


def _summary(row):
    return {
        "ok": row[0],
        "score": row[1],
        "model": row[2],
        "class_kbtu": row[3],
        "capacity": row[4],
        "sensible": row[5],
        "airflow": row[6],
        "power": row[7],
        "sound": row[12],
        "fan": row[13],
        "heating": row[14],
        "reason": row[15],
        "catalog": row[16],
        "airflow_metadata": row[18],
    }


def test_qdmt_characterization_captures_ranking_and_model_information():
    app = _legacy_app()
    rows = _search(
        app, "", "QDMT", btu=25000, sensible=18000, cfm=800,
        esp=0.16, heat=20000,
    )

    assert len(rows) == 9
    assert sum(row[0] for row in rows) == 4
    assert [row[2] for row in rows[:4]] == [
        "53QDMT12-718", "53QDMT18-718", "53QDMT24-718", "53QDMT30-718",
    ]
    assert _summary(rows[3]) == {
        "ok": False,
        "score": 12.435,
        "model": "53QDMT30-718",
        "class_kbtu": 30.0,
        "capacity": 26540,
        "sensible": 21765,
        "airflow": 790.0,
        "power": "220-240/1/50",
        "sound": 48.2,
        "fan": "High",
        "heating": 26210,
        "reason": "airflow short 10",
        "catalog": "QDMT",
        "airflow_metadata": {
            "equipment_model_id": 4,
            "model": "53QDMT30-718",
            "catalog": "QDMT",
            "catalog_prefix": "",
            "fan_speed_requested": "High",
            "fan_speed_resolved": "High",
            "airflow_cfm": 790.0,
            "airflow_esp_inwg": 0.16,
            "cooling_esp_inwg": 0.16,
            "requested_esp_inwg": 0.16,
            "airflow_source": "QDMT airflow-point table",
            "airflow_provenance": "unverified_catalog_point",
        },
    }


def test_miraco_characterization_captures_fan_fallback_and_heating():
    app = _legacy_app()
    rows = _search(
        app, "miraco_", "Miraco", btu=50000, sensible=30000, cfm=1800,
        esp=0.4, heat=0, fan="High", phase="3-Phase",
    )

    assert len(rows) == 14
    assert sum(row[0] for row in rows) == 0
    assert [row[2] for row in rows[:3]] == [
        "38BB-55-E", "38BB-55-K", "38BB-90-E",
    ]
    assert rows[0][13] == "High"
    assert "fan fallback" not in rows[0][15]
    assert rows[0][18]["airflow_cfm"] == 2005.0
    assert rows[2][0] is False
    assert "cooling operating point unavailable at required ESP" in rows[2][15]
    assert rows[2][14] == 51182.1
    assert rows[2][7] == "380-400/3/50"


def test_rooftop_characterization_captures_catalog_records_and_ranking():
    app = _legacy_app()
    rows = _search(
        app, "rooftop_", "Rooftop", btu=60000, sensible=40000, cfm=2000,
        esp=1.0, heat=0, fan="Any", phase="Any",
    )

    assert len(rows) == 14
    assert sum(row[0] for row in rows) == 0
    assert [row[2] for row in rows[:3]] == ["50TFF007", "50LJS007", "50TFF008"]
    assert rows[0][0] is False
    assert rows[1][0] is False
    assert rows[1][18]["performance_data_status"] == "generated_unverified"
    assert rows[1][6] == 2112.0
    assert rows[1][7] == "400-3-50"
    assert rows[1][16] == "Rooftop"


def test_characterization_covers_phase_filter_and_empty_suitable_set():
    app = _legacy_app()
    three_phase = _search(
        app, "rooftop_", "Rooftop", btu=60000, sensible=40000, cfm=2000,
        esp=0.3, heat=0, fan="High", phase="3-Phase",
    )
    assert three_phase == []

    impossible = _search(
        app, "", "QDMT", btu=999999, sensible=999999, cfm=999999,
        esp=9.0, heat=999999,
    )
    assert len(impossible) == 9
    assert not any(row[0] for row in impossible)


def test_characterization_handles_zero_and_missing_optional_requirements():
    app = _legacy_app()
    with pytest.raises(ValueError, match="positive required ESP"):
        _search(
            app, "", "QDMT", btu=0, sensible=0, cfm=0,
            esp=0, heat=0, fan="Any", phase="Any",
        )
