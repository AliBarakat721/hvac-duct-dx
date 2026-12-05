from pathlib import Path

import pytest

from extractors import RTFNativeText
from project_persistence import (
    create_project_document,
    load_project,
    restore_duct_design,
    restore_room_engineering,
    save_project,
)
from room_engineering import EngineeringValue, RoomEngineering, RoomEngineeringResult, RoomLoads, RoomAirflow, import_hap_text
from duct_design.contracts import (
    DiagnosticSeverity,
    DuctDesignProject,
    DuctDesignResult,
    DuctDesignRoomInput,
    DuctDesignValue,
    DuctTerminalInput,
    ValueSource,
    adapt_room_engineering_result,
    validate_project,
)

ROOT = Path(__file__).parents[1]


def _value(value, unit, source="hap_report", **kwargs):
    return EngineeringValue(value, unit, source, **kwargs)


def _result(*, airflow=0.5):
    room = RoomEngineering(
        "R1", "Office", system_id="SYS-1", zone_id="Z1",
        area_m2=_value(20.0, "m²"),
        loads=RoomLoads(total_cooling_w=_value(3000.0, "W"), heating_w=_value(1500.0, "W")),
        airflow=RoomAirflow(supply_m3_s=(
            _value(airflow, "m³/s", raw_value=airflow, raw_unit="m³/s")
            if airflow is not None else None
        )),
        source_report="report#hash",
    )
    return RoomEngineeringResult((room,), "report#hash", "passed")


def test_adapter_maps_real_phase2_fields_and_preserves_provenance():
    result = adapt_room_engineering_result(_result())
    room = result.project.rooms[0]
    assert room.room_id == "R1"
    assert room.system_id == "SYS-1"
    assert room.supply_airflow_m3_s.value == pytest.approx(0.5)
    assert room.supply_airflow_m3_s.source is ValueSource.HAP_IMPORT
    assert room.imported_supply_airflow_m3_s.value == pytest.approx(0.5)
    assert room.provenance["phase2_room"]["room_id"] == "R1"
    assert result.calculation_status == "not_run"


def test_airflow_override_is_explicit_non_destructive_and_unit_safe():
    original = _result(airflow=0.5)
    adapted = adapt_room_engineering_result(original, {
        "R1": {"supply_airflow_m3_s": {"value": 1059.4, "unit": "CFM", "reason": "terminal schedule"}}
    })
    room = adapted.project.rooms[0]
    assert room.imported_supply_airflow_m3_s.value == pytest.approx(0.5)
    assert room.supply_airflow_m3_s.value == pytest.approx(0.5, abs=0.002)
    assert room.supply_airflow_m3_s.source is ValueSource.USER_OVERRIDE
    assert room.supply_airflow_m3_s.override_reason == "terminal schedule"
    assert original.rooms[0].airflow.supply_m3_s.value == pytest.approx(0.5)


def test_invalid_override_becomes_structured_error_and_original_remains_available():
    adapted = adapt_room_engineering_result(_result(), {
        "R1": {"supply_airflow_m3_s": {"value": 1, "unit": "unsupported", "reason": "bad"}}
    })
    assert any(item.code == "invalid_override" and item.severity is DiagnosticSeverity.ERROR
               for item in adapted.diagnostics)
    assert adapted.project.rooms[0].imported_supply_airflow_m3_s.value == pytest.approx(0.5)


def test_missing_airflow_is_not_replaced_with_zero():
    result = adapt_room_engineering_result(_result(airflow=None))
    room = result.project.rooms[0]
    assert room.supply_airflow_m3_s is None
    diagnostic = next(item for item in result.diagnostics if item.code == "missing_supply_airflow")
    assert diagnostic.severity is DiagnosticSeverity.ERROR


def test_terminal_does_not_inherit_or_split_room_airflow():
    project = DuctDesignProject(
        "P1", "report#hash", (DuctDesignRoomInput("R1", "Office"),),
        terminals=(DuctTerminalInput("T1", room_id="R1"),),
    )
    diagnostics = validate_project(project)
    assert any(item.code == "missing_terminal_airflow" for item in diagnostics)
    assert project.terminals[0].assignment_status == "unassigned"


def test_duplicate_identity_and_invalid_load_are_diagnostics():
    room = DuctDesignRoomInput(
        "R1", "Office",
        sensible_cooling_w=DuctDesignValue(3000, "W", ValueSource.HAP_IMPORT),
        total_cooling_w=DuctDesignValue(2000, "W", ValueSource.HAP_IMPORT),
    )
    project = DuctDesignProject("P1", None, (room, room))
    diagnostics = validate_project(project)
    assert any(item.code == "duplicate_room_id" for item in diagnostics)
    assert any(item.code == "cooling_total_below_sensible" for item in diagnostics)


def test_contract_result_round_trip_and_future_version_rejection():
    result = adapt_room_engineering_result(_result())
    restored = DuctDesignResult.from_dict(result.to_dict())
    assert restored.project.rooms[0].room_id == "R1"
    assert restored.project.rooms[0].supply_airflow_m3_s.source is ValueSource.HAP_IMPORT
    future = dict(result.to_dict())
    future["contract"] = "duct-design/v99"
    with pytest.raises(ValueError):
        DuctDesignResult.from_dict(future)


def test_real_hap_to_adapter_to_persistence_round_trip(tmp_path):
    text = RTFNativeText().extract(ROOT / "tests/hap/fixtures/G01.RTF")
    _parsed, room_result = import_hap_text(text, report_id="G01.RTF#fixture")
    duct_result = adapt_room_engineering_result(room_result)
    document = create_project_document(
        {}, {
            "diffuser_application": "office_priv", "diffuser_type": "Circular (CCD)",
            "diffuser_max_nc": 35.0, "diffuser_max_dp_inwg": 0.20,
            "energy_hours_per_year": 2000, "energy_tariff": "0.20", "energy_currency": "USD",
            "diffuser_room_width_ft": 20.0, "diffuser_room_length_ft": 20.0,
            "diffuser_ceiling_height_ft": 10.0,
        }, engineering_data={
            "room_engineering": room_result.to_dict(),
            "duct_design": duct_result.to_dict(),
        })
    path = tmp_path / "phase31.ductdx"
    save_project(path, document)
    loaded = load_project(path)
    assert restore_room_engineering(loaded)["contract"] == "room-engineering/v1"
    restored = DuctDesignResult.from_dict(restore_duct_design(loaded))
    assert restored.project.source_room_result_reference == "G01.RTF#fixture"
    assert restored.project.rooms[0].provenance["phase2_room"]["room_id"] == room_result.rooms[0].room_id


def test_legacy_project_without_duct_design_remains_valid():
    document = create_project_document({}, {
        "diffuser_application": "office_priv", "diffuser_type": "Circular (CCD)",
        "diffuser_max_nc": 35.0, "diffuser_max_dp_inwg": 0.20,
        "energy_hours_per_year": 2000, "energy_tariff": "0.20", "energy_currency": "USD",
        "diffuser_room_width_ft": 20.0, "diffuser_room_length_ft": 20.0,
        "diffuser_ceiling_height_ft": 10.0,
    })
    assert restore_duct_design(document) == {}


def test_unknown_value_source_is_reported_not_relabelled():
    from room_engineering import RoomAirflow

    room = RoomEngineering(
        "R1", "Office",
        loads=RoomLoads(total_cooling_w=_value(3000.0, "W", source="mystery_source")),
        airflow=RoomAirflow(supply_m3_s=_value(0.5, "m³/s")),
        source_report="report#hash",
    )
    result = adapt_room_engineering_result(RoomEngineeringResult((room,), "report#hash", "passed"))
    adapted = result.project.rooms[0]
    assert adapted.total_cooling_w is None
    assert adapted.supply_airflow_m3_s is not None
    diagnostic = next(item for item in result.diagnostics if item.code == "unknown_value_source")
    assert diagnostic.severity is DiagnosticSeverity.ERROR
    assert diagnostic.room_id == "R1"


def test_invalid_override_is_reported_exactly_once():
    adapted = adapt_room_engineering_result(_result(), {
        "R1": {"supply_airflow_m3_s": {"value": 1, "unit": "unsupported", "reason": "bad"}}
    })
    matches = [item for item in adapted.diagnostics if item.code == "invalid_override"]
    assert len(matches) == 1
    assert sum(1 for item in adapted.project.diagnostics if item.code == "invalid_override") == 1


def test_override_without_unit_is_rejected_and_imported_value_kept():
    adapted = adapt_room_engineering_result(_result(), {
        "R1": {"supply_airflow_m3_s": {"value": 0.9}}
    })
    room = adapted.project.rooms[0]
    assert room.supply_airflow_m3_s.source is ValueSource.HAP_IMPORT
    assert room.supply_airflow_m3_s.value == pytest.approx(0.5)
    assert any(item.code == "invalid_override" for item in adapted.diagnostics)


def test_unsupported_override_field_is_rejected():
    adapted = adapt_room_engineering_result(_result(), {
        "R1": {"area_m2": {"value": 30, "unit": "m²"}}
    })
    assert any(item.code == "invalid_override" and "Unsupported override field" in item.message
               for item in adapted.diagnostics)
    assert adapted.project.rooms[0].area_m2.value == pytest.approx(20.0)


def test_adapter_rejects_non_phase2_objects():
    with pytest.raises(TypeError):
        adapt_room_engineering_result({"rooms": [], "source_report": "x"})


def test_options_carry_explicit_units_and_round_trip():
    from duct_design.contracts import DuctDesignOptions

    options = DuctDesignOptions(
        default_friction_rate_pa_per_m=1.2,
        default_max_velocity_m_s=6.0,
        terminal_airflow_tolerance_ratio=0.1,
    )
    restored = DuctDesignOptions.from_dict(options.to_dict())
    assert restored == options
    with pytest.raises(ValueError):
        DuctDesignOptions(default_max_velocity_m_s=-1.0)


def test_zero_terminal_airflow_is_identified_by_terminal_id():
    project = DuctDesignProject(
        "P1", "report#hash", (DuctDesignRoomInput("R1", "Office"),),
        terminals=(DuctTerminalInput(
            "T1", room_id="R1",
            design_airflow_m3_s=DuctDesignValue(0.0, "m³/s", ValueSource.USER_INPUT)),),
    )
    diagnostic = next(item for item in validate_project(project) if item.code == "zero_terminal_airflow")
    assert diagnostic.terminal_id == "T1"
    assert diagnostic.room_id == "R1"
