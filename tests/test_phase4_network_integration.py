"""Phase 4 integration tests: Phase 3.1 contracts -> existing duct network engines."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from duct_design.contracts import (
    DiagnosticSeverity,
    DuctDesignValue,
    DuctTerminalInput,
    ValueSource,
    adapt_room_engineering_result,
)
from duct_design.integration import (
    NetworkKind,
    NetworkSpec,
    NodeRole,
    NodeSpec,
    SegmentSpec,
    TerminalSpec,
    build_duct_network,
    cfm_to_m3s,
    design_network,
    inwg_to_pa,
    m3s_to_cfm,
    m_to_ft,
    pa_per_m_to_inwg_per_100ft,
    pa_to_inwg,
    summarize,
)
from room_engineering import (
    EngineeringValue,
    RoomAirflow,
    RoomEngineering,
    RoomEngineeringResult,
    RoomLoads,
)

ROOT = Path(__file__).parents[1]


def _ev(value, unit, source="hap_report", **kwargs):
    return EngineeringValue(value, unit, source, **kwargs)


def _room(room_id, airflow, name=None):
    return RoomEngineering(
        room_id, name or f"Room {room_id}", system_id="SYS-1",
        area_m2=_ev(20.0, "m²"),
        loads=RoomLoads(total_cooling_w=_ev(3000.0, "W"), heating_w=_ev(1500.0, "W")),
        airflow=RoomAirflow(supply_m3_s=_ev(airflow, "m³/s", raw_value=airflow, raw_unit="m³/s")),
        source_report="report#hash",
    )


def _project(*rooms):
    result = RoomEngineeringResult(tuple(rooms), "report#hash", "passed")
    return adapt_room_engineering_result(result).project


def _spec(*, terminal_airflow=None, source_airflow=0.5, kind=NetworkKind.SUPPLY):
    return NetworkSpec(
        network_id="N1",
        kind=kind,
        source_node_id="S",
        source_airflow_m3_s=source_airflow,
        nodes=(
            NodeSpec("S", NodeRole.SOURCE),
            NodeSpec("J", NodeRole.JUNCTION),
            NodeSpec("T1", NodeRole.TERMINAL),
            NodeSpec("T2", NodeRole.TERMINAL),
        ),
        segments=(
            SegmentSpec("SEG1", "S", "J", 5.0),
            SegmentSpec("SEG2", "J", "T1", 3.0),
            SegmentSpec("SEG3", "J", "T2", 4.0),
        ),
        terminals=(
            TerminalSpec("T1", "T1", room_id="R1", airflow_m3_s=terminal_airflow),
            TerminalSpec("T2", "T2", room_id="R2", airflow_m3_s=terminal_airflow),
        ),
    )


# --- units ---------------------------------------------------------------

def test_unit_factors_are_exact_and_invertible():
    assert m3s_to_cfm(1.0) == pytest.approx(1.0 / 0.00047194745, rel=1e-15)
    assert cfm_to_m3s(m3s_to_cfm(0.37)) == pytest.approx(0.37, rel=1e-12)
    assert m_to_ft(1.0) == pytest.approx(3.280839895013123, rel=1e-12)
    assert inwg_to_pa(pa_to_inwg(250.0)) == pytest.approx(250.0, rel=1e-12)
    assert pa_per_m_to_inwg_per_100ft(1.0) == pytest.approx(0.122365, rel=1e-5)


def test_unit_conversion_rejects_non_finite():
    with pytest.raises(ValueError):
        m3s_to_cfm(float("nan"))
    with pytest.raises(TypeError):
        m_to_ft("1.0")


# --- builder -------------------------------------------------------------

def test_builder_converts_si_to_imperial_without_mutation():
    project = _project(_room("R1", 0.25), _room("R2", 0.25))
    spec = _spec(terminal_airflow=0.25)
    build = build_duct_network(project, spec)
    assert build.is_valid
    network = build.network
    assert network is not None
    assert network.source_airflow_cfm == pytest.approx(m3s_to_cfm(0.5))
    segment = next(item for item in network.segments if item.segment_id == "SEG1")
    assert segment.length_ft == pytest.approx(m_to_ft(5.0))
    terminal = next(item for item in network.terminals if item.terminal_id == "T1")
    assert terminal.required_airflow_cfm == pytest.approx(m3s_to_cfm(0.25))
    # Phase 3.1 project is untouched.
    assert project.rooms[0].supply_airflow_m3_s.value == pytest.approx(0.25)


def test_missing_terminal_airflow_is_an_error_and_no_network_is_built():
    project = _project(_room("R1", 0.25), _room("R2", 0.25))
    build = build_duct_network(project, _spec(terminal_airflow=None))
    assert build.network is None
    errors = [item for item in build.diagnostics if item.code == "missing_terminal_airflow"]
    assert len(errors) == 2
    assert all(item.severity is DiagnosticSeverity.ERROR for item in errors)


def test_terminal_airflow_can_come_from_an_explicit_contract_terminal():
    project = _project(_room("R1", 0.25), _room("R2", 0.25))
    contract_terminals = (
        DuctTerminalInput("T1", room_id="R1",
                          design_airflow_m3_s=DuctDesignValue(0.25, "m³/s", ValueSource.USER_INPUT)),
        DuctTerminalInput("T2", room_id="R2",
                          design_airflow_m3_s=DuctDesignValue(0.25, "m³/s", ValueSource.USER_INPUT)),
    )
    from dataclasses import replace

    project = replace(project, terminals=contract_terminals)
    build = build_duct_network(project, _spec(terminal_airflow=None))
    assert build.is_valid
    assert build.terminal_airflow_m3_s == {"T1": 0.25, "T2": 0.25}


def test_unknown_terminal_room_and_duplicate_ids_are_errors():
    project = _project(_room("R1", 0.25))
    spec = NetworkSpec(
        network_id="N1", kind=NetworkKind.SUPPLY, source_node_id="S",
        nodes=(NodeSpec("S", NodeRole.SOURCE), NodeSpec("T1", NodeRole.TERMINAL),
               NodeSpec("T1", NodeRole.TERMINAL)),
        segments=(SegmentSpec("SEG1", "S", "T1", 4.0),),
        terminals=(TerminalSpec("T1", "T1", room_id="R9", airflow_m3_s=0.25),),
    )
    build = build_duct_network(project, spec)
    codes = {item.code for item in build.diagnostics}
    assert "duplicate_node_id" in codes
    assert "unknown_terminal_room" in codes
    assert build.network is None


def test_room_terminal_mismatch_is_reported_not_corrected():
    project = _project(_room("R1", 0.25), _room("R2", 0.25))
    spec = _spec(terminal_airflow=0.10)  # 0.20 total vs 0.50 room supply
    build = build_duct_network(project, spec)
    assert build.is_valid
    warnings = [item for item in build.diagnostics
                if item.code == "room_terminal_airflow_mismatch"]
    assert len(warnings) == 2
    assert all(item.severity is DiagnosticSeverity.WARNING for item in warnings)
    # Terminal airflow was not silently raised to the room value.
    assert build.terminal_airflow_m3_s["T1"] == pytest.approx(0.10)


def test_spec_round_trips():
    spec = _spec(terminal_airflow=0.25)
    assert NetworkSpec.from_dict(spec.to_dict()) == spec


# --- pipeline ------------------------------------------------------------

def test_design_network_runs_existing_engines_end_to_end():
    project = _project(_room("R1", 0.25), _room("R2", 0.25))
    result = design_network(project, _spec(terminal_airflow=0.25))
    assert result.network_result is not None
    assert result.validation_status == "passed"
    assert result.calculation_status == "complete"
    assert len(result.network_result.segments) == 3
    assert all(segment.sizing_result is not None for segment in result.network_result.segments)
    assert result.critical_path is not None
    assert result.critical_path.critical_terminal_id in {"T1", "T2"}
    summary = summarize(result)
    assert summary["segment_count"] == 3
    assert summary["error_count"] == 0


def test_design_network_reports_validation_failure_without_crashing():
    project = _project(_room("R1", 0.25), _room("R2", 0.25))
    result = design_network(project, _spec(terminal_airflow=None))
    assert result.network_result is None
    assert result.calculation_status == "not_run"
    assert result.validation_status == "error"


def test_return_network_skips_supply_only_pressure_analysis():
    project = _project(_room("R1", 0.25), _room("R2", 0.25))
    result = design_network(project, _spec(terminal_airflow=0.25, kind=NetworkKind.RETURN))
    assert result.network_result is not None
    assert result.critical_path is None


def test_integration_package_is_qt_free():
    code = (
        "import sys; import duct_design.integration; "
        "assert 'PySide6' not in sys.modules, sorted(m for m in sys.modules if 'PySide' in m); "
        "print('ok')"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    assert completed.returncode == 0, completed.stderr
    assert "ok" in completed.stdout
