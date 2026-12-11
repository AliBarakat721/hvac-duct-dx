import sqlite3

from report_builder import (
    _finite_number,
    _format_indoor_conditions,
    _format_outdoor_condition,
    _get_heating,
    _get_performance,
    _get_sound,
    _resolve_fan,
)


def _connection():
    connection = sqlite3.connect(":memory:")
    connection.execute("""
        CREATE TABLE cooling_performance (
            equipment_model_id INTEGER, fan_speed TEXT, esp_inwg REAL,
            airflow_cfm REAL, indoor_db_c REAL, indoor_wb_c REAL,
            outdoor_db_c REAL, total_capacity_btuh REAL,
            sensible_capacity_btuh REAL, input_w REAL
        )
    """)
    connection.execute("""
        CREATE TABLE sound_level (
            equipment_model_id INTEGER, fan_speed TEXT,
            esp_inwg REAL, sound_dba REAL
        )
    """)
    connection.execute("""
        CREATE TABLE heating_performance (
            equipment_model_id INTEGER, fan_speed TEXT,
            esp_inwg REAL, airflow_cfm REAL, outdoor_condition TEXT,
            total_capacity_btuh REAL, input_w REAL
        )
    """)
    return connection


def test_report_fan_lookup_does_not_silently_substitute_high_speed():
    connection = _connection()
    connection.execute(
        "INSERT INTO sound_level VALUES (1, 'Low', 0.2, 45)"
    )

    assert _resolve_fan(connection, "sound_level", 1, "Medium") is None
    assert _resolve_fan(connection, "sound_level", 1, "Low") == "Low"


def test_report_cooling_lookup_rejects_point_below_required_esp():
    connection = _connection()
    connection.execute(
        "INSERT INTO cooling_performance VALUES "
        "(1, 'High', 0.10, 900, 27, 19, 43, 24000, 18000, 1800)"
    )

    assert _get_performance(
        connection, 1, 0.20, "High", 43,
        indoor_db=27, indoor_wb=19,
    ) is None


def test_report_cooling_lookup_uses_only_point_meeting_both_conditions():
    connection = _connection()
    connection.executemany(
        "INSERT INTO cooling_performance VALUES "
        "(1, 'High', ?, 900, 27, 19, ?, 24000, 18000, 1800)",
        [(0.10, 43), (0.25, 42), (0.25, 45)],
    )

    result = _get_performance(
        connection, 1, 0.20, "High", 43,
        indoor_db=27, indoor_wb=19,
    )

    assert result is not None
    assert result["esp_inwg"] == 0.25
    assert result["outdoor_db_c"] == 45


def test_report_sound_lookup_rejects_point_below_required_esp():
    connection = _connection()
    connection.execute(
        "INSERT INTO sound_level VALUES (1, 'High', 0.10, 45)"
    )

    assert _get_sound(connection, 1, "High", 0.20) is None


def test_report_heating_lookup_does_not_substitute_other_outdoor_condition():
    connection = _connection()
    connection.execute(
        "INSERT INTO heating_performance VALUES "
        "(1, 'High', 0.25, 900, '7/6°C', 24000, 1800)"
    )

    assert _get_heating(connection, 1, "High", 0.20) is None


def test_report_design_inputs_reject_missing_non_finite_and_non_positive_esp():
    assert _finite_number(None, positive=True) is None
    assert _finite_number("not-a-number", positive=True) is None
    assert _finite_number(float("nan"), positive=True) is None
    assert _finite_number(float("inf"), positive=True) is None
    assert _finite_number(0.0, positive=True) is None
    assert _finite_number(-0.1, positive=True) is None
    assert _finite_number("0.25", positive=True) == 0.25


def test_report_condition_labels_do_not_invent_default_temperatures():
    assert _format_indoor_conditions({}) == "Not provided"
    assert _format_outdoor_condition({}) == "Not provided"
    assert _format_indoor_conditions({"indoor_db": 27, "indoor_wb": 19}) == "27 °C DB / 19 °C WB"
    assert _format_outdoor_condition({"outdoor_db": 43}) == "43 °C DB"


def test_report_heating_lookup_requires_exact_explicit_outdoor_condition():
    connection = _connection()
    connection.executemany(
        "INSERT INTO heating_performance VALUES "
        "(1, 'High', 0.25, 900, ?, 24000, 1800)",
        [("2/1°C",), ("7/6°C",)],
    )

    assert _get_heating(connection, 1, "High", 0.20) is None
    result = _get_heating(
        connection, 1, "High", 0.20, outdoor_condition="7/6°C"
    )
    assert result is not None
    assert result["outdoor_condition"] == "7/6°C"