from pathlib import Path

from extractors import RTFNativeText
from hap import StructuredHAPParser, to_legacy_system
from hap_parser import parse_hap, parse_hap_detailed

ROOT = Path(__file__).parents[2]


def test_legacy_parser_contract_remains_usable():
    text = RTFNativeText().extract(ROOT / "tests" / "hap" / "fixtures" / "G01.RTF")
    total, sensible, cfm, heating, esp = parse_hap(text)
    detailed = parse_hap_detailed(text)
    assert total == 25300.0
    assert sensible == 22800.0
    assert (total, sensible, cfm, heating, esp) == (
        detailed["total_btu"], detailed["sensible_btu"], detailed["cfm"],
        detailed["heating_btu"], detailed["esp"],
    )


def test_structured_result_matches_legacy_parser_on_shared_golden_fixture():
    text = RTFNativeText().extract(ROOT / "tests" / "hap" / "fixtures" / "G01.RTF")
    structured = StructuredHAPParser().parse_text(text).project.systems[0]
    structured_legacy = to_legacy_system(structured)
    legacy_parser = parse_hap_detailed(text)

    # A regression sentinel for the shared fixture, not a broad parser-equivalence claim.
    for field in ("total_btu", "sensible_btu", "cfm", "heating_btu", "esp"):
        assert structured_legacy[field] == legacy_parser[field]

    assert structured_legacy["name"] == "G01"
    legacy = structured_legacy
    assert legacy["total_btu"] == 25300.0
    assert legacy["sensible_btu"] == 22800.0
    assert legacy["cfm"] == 995
    assert legacy["heating_btu"] == 9300.0
    assert legacy["esp"] == 0.0


def test_legacy_parser_preserves_invalid_sensible_value_and_marks_import_invalid():
    result = parse_hap_detailed(
        "Total coil load 10 MBH\n"
        "Sensible coil load 12 MBH\n"
        "Coil CFM at Aug 1600 400 CFM\n"
    )

    assert result["sensible_btu"] == 12_000.0
    assert result["validation_status"] == "INVALID"
    assert result["critical_errors"]
    assert "set to zero" not in result["critical_errors"][0]
    assert result["validation_override_reason"] is None


def test_legacy_parser_marks_warning_only_imports_without_invalidating_them():
    result = parse_hap_detailed(
        "Total coil load 10 MBH\n"
        "Sensible coil load 8 MBH\n"
        "Coil CFM at Aug 1600 400 CFM\n"
        "Sensible heat ratio 0.5\n"
    )

    assert result["validation_status"] == "VALID_WITH_WARNINGS"
    assert not result["critical_errors"]


def test_legacy_adapter_keeps_missing_measurements_as_none():
    from hap.models import AirSystem

    system = AirSystem(system_id="MISSING", system_name="MISSING")
    legacy = to_legacy_system(system)
    assert legacy["total_btu"] is None
    assert legacy["sensible_btu"] is None
    assert legacy["cfm"] is None
    assert legacy["heating_btu"] is None
    assert legacy["floor_area_ft2"] is None
