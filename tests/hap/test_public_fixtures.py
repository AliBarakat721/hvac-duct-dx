import json
import re
from pathlib import Path

from hap_parser import parse_hap_detailed


ROOT = Path(__file__).parents[2]
FIXTURES = ROOT / "tests" / "hap" / "fixtures" / "public_sources"
EXPECTED = json.loads(
    (ROOT / "tests" / "hap" / "expected" / "public_sources.json").read_text()
)


def _text(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_public_hap_41_air_system_fixture_matches_golden_values():
    name = "hap_v4_1_air_system_sizing.txt"
    result = parse_hap_detailed(_text(name))
    expected = EXPECTED[name]

    assert "Hourly Analysis Program v.4.1" in _text(name)
    assert result["total_btu"] == expected["total_btu"]
    assert result["sensible_btu"] == expected["sensible_btu"]
    assert result["cfm"] == expected["cfm"]
    assert result["heating_btu"] == expected["heating_btu"]
    assert result["esp"] == expected["esp"]
    assert result["candidates"]["esp"]["value"] == expected["raw_esp_in_wg"]
    assert "Fan static" in result["candidates"]["esp"]["source"]
    assert result["validation_status"] == expected["status"]


def test_public_hap_50_fixture_records_zone_and_space_layout_without_overclaiming_parser_support():
    name = "hap_v5_0_zone_sizing.txt"
    text = _text(name)
    expected = EXPECTED[name]

    assert "Project Name: HAP50-Example" in text
    assert text.count("Zone Sizing Summary for") >= 2
    assert text.count("Space Loads and Airflows") == 2
    assert "D101 - Classroom" in text
    assert re.search(r"449\s+449\s+0\.49\s+15\.6", text)
    assert expected["parser_support"] == "source_layout_fixture_only"
    assert expected["sample_zone"]["floor_area_ft2"] == 907.5


def test_public_hap_60_air_system_fixture_matches_golden_values():
    name = "hap_v6_0_air_system_sizing.txt"
    result = parse_hap_detailed(_text(name))
    expected = EXPECTED[name]

    assert "Hourly Analysis Program 6.0 (build 864)" in _text(name)
    assert result["total_btu"] == expected["total_btu"]
    assert result["sensible_btu"] == expected["sensible_btu"]
    assert result["cfm"] == expected["cfm"]
    assert result["heating_btu"] == expected["heating_btu"]
    assert result["esp"] == expected["esp"]
    assert "Coil CFM at peak load" in result["candidates"]["cfm"]["source"]
    assert "Fan total static" in result["candidates"]["esp"]["source"]
    assert result["validation_status"] == expected["status"]
