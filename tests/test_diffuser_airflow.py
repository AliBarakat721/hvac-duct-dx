import pytest

from diffuser_airflow import airflow_total_messages, even_split, parse_cfm_text


def test_parse_accepts_numbers_blank_and_separators():
    assert parse_cfm_text("350") == 350.0
    assert parse_cfm_text(" 1,200.5 ") == 1200.5
    assert parse_cfm_text("") == 0.0
    assert parse_cfm_text(None) == 0.0


def test_parse_rejects_invalid_text():
    for bad in ("abc", "-5", "nan", "inf", "1e999"):
        assert parse_cfm_text(bad) is None


def test_even_split_sums_exactly_to_total():
    values = even_split(790.0, 3)
    assert len(values) == 3
    assert sum(values) == pytest.approx(790.0, abs=1e-9)
    assert even_split(0.0, 3) == [0.0, 0.0, 0.0]
    assert even_split(100.0, 0) == []


def test_no_message_when_nothing_entered():
    assert airflow_total_messages([0.0, 0.0, 0.0], 790.0) == ()


def test_partial_entry_reports_missing_diffusers():
    msgs = airflow_total_messages([300.0, 0.0, 250.0], 790.0)
    assert len(msgs) == 1 and "#2" in msgs[0]


def test_total_mismatch_reported_beyond_tolerance():
    msgs = airflow_total_messages([300.0, 300.0, 100.0], 790.0)
    assert len(msgs) == 1 and "700" in msgs[0] and "790" in msgs[0]
    assert airflow_total_messages([300.0, 300.0, 190.0], 790.0) == ()  # exact
    assert airflow_total_messages([300.0, 300.0, 188.0], 790.0) == ()  # within 2 %


def test_unknown_system_cfm_skips_total_check():
    assert airflow_total_messages([300.0, 300.0], 0.0) == ()
