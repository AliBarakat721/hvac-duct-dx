import json
from pathlib import Path

import pytest

from hap import StructuredHAPParser

ROOT = Path(__file__).parents[2]


def test_g01_matches_expected_structured_values():
    expected = json.loads((ROOT / "tests/hap/expected/G01.json").read_text())
    result = StructuredHAPParser().parse(ROOT / "tests/hap/fixtures/G01.RTF")
    system = result.project.systems[0]
    assert system.system_name == expected["system_name"]
    assert system.system_type == expected["system_type"]
    assert system.location == expected["location"]
    assert system.cooling.total_load.normalized_value == expected["cooling"]["total_load"]["normalized_value"]
    assert system.cooling.sensible_load.normalized_value == expected["cooling"]["sensible_load"]["normalized_value"]
    assert system.cooling.airflow.normalized_value == expected["cooling"]["airflow"]["normalized_value"]
    assert system.heating.load.normalized_value == expected["heating"]["load"]["normalized_value"]
    assert system.heating.airflow.normalized_value == expected["heating"]["airflow"]["normalized_value"]
    assert system.fan.airflow.normalized_value == expected["fan"]["airflow"]["normalized_value"]
    assert system.fan.esp.normalized_value == expected["fan"]["esp"]["normalized_value"]
    assert system.ventilation.outdoor_airflow.normalized_value == expected["ventilation"]["outdoor_airflow"]["normalized_value"]
    assert system.cooling.total_load.source_line == 48
    assert result.validation.status == "passed"


def test_g01_space_and_zone_sensible_loads_are_extracted_from_labeled_columns():
    result = StructuredHAPParser().parse(ROOT / "tests/hap/fixtures/G01.RTF")
    assert len(result.project.zones) == 1
    assert len(result.project.spaces) == 1
    zone = result.project.zones[0]
    space = result.project.spaces[0]
    assert zone.cooling_load.total is None
    assert zone.cooling_load.sensible.normalized_value == 21_300
    assert space.cooling_load.total is None
    assert space.cooling_load.sensible.normalized_value == 21_300
    assert space.cooling_load.airflow.normalized_value == 995
    assert space.heating_load.total.normalized_value == 6_300
    assert space.area.normalized_value == 693.1


def test_row_number_parser_respects_thousands_and_decimal_separators():
    assert StructuredHAPParser._row_numbers("1,234 25.3 1,25") == [1234, 25.3, 1.25]
    assert StructuredHAPParser._row_numbers("1\n21.3\nSep\n1400\n995\n6.3\n693.1\n1.44", skip_time=True) == [1, 21.3, 995, 6.3, 693.1, 1.44]


def test_measurement_parser_uses_shared_number_normalizer():
    from hap.models import HAPSection
    section = HAPSection("cooling_sizing", "Cooling", 1, 1, "Total coil load 1,234.5 Btu/hr")
    value = StructuredHAPParser._measurement(section, r"Total\s+coil\s+load", r"Btu\s*/?\s*h(?:r)?", "load")
    assert value.value == 1234.5
    assert value.normalized_value == 1234.5
    watts = HAPSection("cooling_sizing", "Cooling", 1, 1, "Total coil load 1000 W")
    watt_value = StructuredHAPParser._measurement(watts, r"Total\\s+coil\\s+load", r"MBH|kW|W|Btu\\s*/?\\s*h(?:r)?", "load")
    assert watt_value.normalized_value == pytest.approx(3412.142)
