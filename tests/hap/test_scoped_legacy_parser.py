import json
from pathlib import Path

from hap_parser import parse_all_systems, parse_hap_detailed


ROOT = Path(__file__).parents[2]


def _fixture(name):
    return (ROOT / "tests" / "hap" / "fixtures" / name).read_text(encoding="utf-8")


def _expected(name):
    return json.loads((ROOT / "tests" / "hap" / "expected" / name).read_text(encoding="utf-8"))


def test_multi_system_report_keeps_system_values_isolated():
    systems = parse_all_systems(_fixture("MULTI_SYSTEM_SCOPED.txt"))
    expected = _expected("MULTI_SYSTEM_SCOPED.json")["systems"]

    assert [
        {key: system[key] for key in expected[0]}
        for system in systems
    ] == expected


def test_native_sections_do_not_promote_ventilation_or_zone_airflow():
    result = parse_hap_detailed(_fixture("MULTI_SYSTEM_SCOPED.txt"))

    # The first system's 800 CFM supply value must win over 120 CFM outdoor
    # air and the 450 CFM zone value, even though all are near CFM labels.
    assert result["cfm"] == 800
    assert result["candidates"]["cfm"]["source"] == "Coil CFM at Aug 1600 800 CFM"
    assert result["esp"] == 0.65


def test_ocr_corrections_are_applied_inside_the_correct_engineering_sections():
    result = parse_hap_detailed(_fixture("OCR_SCOPED.txt"))
    expected = _expected("OCR_SCOPED.json")

    assert {key: result[key] for key in expected} == expected
    assert any("OCR digit correction applied to total_mbh" in warning for warning in result["warnings"])
    assert any("OCR digit correction applied to cfm" in warning for warning in result["warnings"])


def test_missing_fan_heading_keeps_supply_airflow_and_ignores_zone_and_ventilation():
    text = """Air System Information
Air System Name OCR-FAN
Central Cooling Coil Sizing Data
Total coil load 30 MBH
Sensible coil load 27 MBH
Coil CFM at Aug 1600 850 CFM
Max block CFM 850 CFM
Max coil load 12 MBH
Actual max CFM 850 CFM
Outdoor Ventilation Air Data
Design airflow CFM 145 CFM
Zone Sizing Data
Zone 1 cooling airflow 300 CFM
"""

    result = parse_hap_detailed(text)

    assert result["cfm"] == 850
    assert result["candidates"]["cfm"]["source"] in {
        "Coil CFM at Aug 1600 850 CFM",
        "Actual max CFM 850 CFM",
    }


def test_missing_cooling_heading_keeps_coil_airflow_from_full_text_fallback():
    text = """Air System Information
Air System Name OCR-COOL
Total coil load 30 MBH
Sensible coil load 27 MBH
Coil CFM at Aug 1600 850 CFM
Supply Fan Sizing Data
Actual max CFM 850 CFM
Fan static 0.75 in wg
Outdoor Ventilation Air Data
Design airflow CFM 145 CFM
Zone Sizing Data
Zone 1 cooling airflow 300 CFM
"""

    result = parse_hap_detailed(text)

    assert result["cfm"] == 850
    assert result["candidates"]["cfm"]["source"] in {
        "Coil CFM at Aug 1600 850 CFM",
        "Actual max CFM 850 CFM",
    }
