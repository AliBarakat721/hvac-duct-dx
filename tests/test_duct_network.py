import math

import pytest

from duct_design import (
    AirflowSource,
    CalculationStatus,
    DiagnosticSeverity,
    DuctDesignOptions,
    DuctNetwork,
    DuctNetworkSegment,
    DuctShape,
    DuctNetworkValidationError,
    DuctNode,
    DuctTerminal,
    NetworkType,
    NetworkValidationPolicy,
    NodeType,
    ValidationStatus,
    calculate_duct_network,
    evaluate_rectangular_duct,
    solve_network_airflow,
    validate_network,
)
from duct_design.engine import DuctSegmentInput


def _options():
    return DuctDesignOptions(
        max_velocity_fpm=100_000,
        max_friction_inwg_100ft=10,
        min_width_in=8,
        max_width_in=8,
        min_height_in=8,
        max_height_in=8,
        size_step_in=1,
    )


def _simple_network(*, airflow=1000.0, source_airflow=None, segment_airflow=None):
    return DuctNetwork(
        network_id="N1",
        network_type=NetworkType.SUPPLY,
        nodes=(
            DuctNode("SRC", NodeType.SOURCE),
            DuctNode("T1_NODE", NodeType.TERMINAL),
        ),
        segments=(
            DuctNetworkSegment(
                "S1", "SRC", "T1_NODE", 30, airflow_cfm=segment_airflow, fitting_k=0.5
            ),
        ),
        terminals=(DuctTerminal("T1", "T1_NODE", airflow),),
        source_node_id="SRC",
        source_airflow_cfm=source_airflow,
    )


def _branch_network():
    return DuctNetwork(
        network_id="BRANCH",
        network_type=NetworkType.SUPPLY,
        nodes=(
            DuctNode("SRC", NodeType.SOURCE),
            DuctNode("J1", NodeType.JUNCTION),
            DuctNode("T1_NODE", NodeType.TERMINAL),
            DuctNode("T2_NODE", NodeType.TERMINAL),
        ),
        segments=(
            DuctNetworkSegment("S1", "SRC", "J1", 30),
            DuctNetworkSegment("S2", "J1", "T1_NODE", 20),
            DuctNetworkSegment("S3", "J1", "T2_NODE", 25),
        ),
        terminals=(
            DuctTerminal("T1", "T1_NODE", 1000),
            DuctTerminal("T2", "T2_NODE", 1500),
        ),
        source_node_id="SRC",
    )


def _nested_network():
    return DuctNetwork(
        network_id="NESTED",
        network_type=NetworkType.RETURN,
        nodes=(
            DuctNode("SRC", NodeType.SOURCE),
            DuctNode("J1", NodeType.JUNCTION),
            DuctNode("J2", NodeType.JUNCTION),
            DuctNode("T1_NODE", NodeType.TERMINAL),
            DuctNode("T2_NODE", NodeType.TERMINAL),
            DuctNode("T3_NODE", NodeType.TERMINAL),
        ),
        segments=(
            DuctNetworkSegment("S1", "SRC", "J1", 30),
            DuctNetworkSegment("S2", "J1", "T1_NODE", 20),
            DuctNetworkSegment("S3", "J1", "J2", 25),
            DuctNetworkSegment("S4", "J2", "T2_NODE", 20),
            DuctNetworkSegment("S5", "J2", "T3_NODE", 20),
        ),
        terminals=(
            DuctTerminal("T1", "T1_NODE", 500),
            DuctTerminal("T2", "T2_NODE", 700),
            DuctTerminal("T3", "T3_NODE", 800),
        ),
        source_node_id="SRC",
    )


def _three_level_network():
    return DuctNetwork(
        network_id="THREE_LEVEL",
        network_type=NetworkType.SUPPLY,
        nodes=(
            DuctNode("SRC", NodeType.SOURCE),
            DuctNode("J1", NodeType.JUNCTION),
            DuctNode("J2", NodeType.JUNCTION),
            DuctNode("J3", NodeType.JUNCTION),
            DuctNode("T1_NODE", NodeType.TERMINAL),
            DuctNode("T2_NODE", NodeType.TERMINAL),
            DuctNode("T3_NODE", NodeType.TERMINAL),
            DuctNode("T4_NODE", NodeType.TERMINAL),
        ),
        segments=(
            DuctNetworkSegment("S1", "SRC", "J1", 40),
            DuctNetworkSegment("S2", "J1", "T1_NODE", 20),
            DuctNetworkSegment("S3", "J1", "J2", 30),
            DuctNetworkSegment("S4", "J2", "T2_NODE", 20),
            DuctNetworkSegment("S5", "J2", "J3", 25),
            DuctNetworkSegment("S6", "J3", "T3_NODE", 20),
            DuctNetworkSegment("S7", "J3", "T4_NODE", 20),
        ),
        terminals=(
            DuctTerminal("T1", "T1_NODE", 100),
            DuctTerminal("T2", "T2_NODE", 200),
            DuctTerminal("T3", "T3_NODE", 300),
            DuctTerminal("T4", "T4_NODE", 400),
        ),
        source_node_id="SRC",
    )


def _codes(network):
    return {item.code for item in validate_network(network).diagnostics}


def test_single_path_calculates_source_and_segment_demand():
    result = calculate_duct_network(_simple_network(), _options())

    assert result.calculated_airflow_cfm == pytest.approx(1000)
    assert result.segments[0].calculated_airflow_cfm == pytest.approx(1000)
    assert result.segments[0].sizing_result.airflow_cfm == pytest.approx(1000)
    assert result.validation.is_valid


def test_two_branches_conserve_flow_and_size_each_segment_independently():
    result = calculate_duct_network(_branch_network(), _options())
    flows = {segment.segment_id: segment.calculated_airflow_cfm for segment in result.segments}

    assert flows == {"S1": 2500, "S2": 1000, "S3": 1500}
    assert result.calculated_airflow_cfm == pytest.approx(2500)
    assert flows["S1"] == pytest.approx(flows["S2"] + flows["S3"])
    assert result.network_total_pressure_inwg is None
    assert result.network_pressure_status.value == "NOT_CALCULATED"


def test_three_outlets_and_nested_branches_are_supported():
    network = _nested_network()
    result = calculate_duct_network(network, _options())
    flows = {segment.segment_id: segment.calculated_airflow_cfm for segment in result.segments}

    assert flows == {"S1": 2000, "S2": 500, "S3": 1500, "S4": 700, "S5": 800}
    assert result.calculated_airflow_cfm == pytest.approx(2000)
    assert result.segments[0].segment_id == "S1"
    assert {item.terminal_id: item.upstream_path_segment_ids for item in result.terminals} == {
        "T1": ("S1", "S2"),
        "T2": ("S1", "S3", "S4"),
        "T3": ("S1", "S3", "S5"),
    }


def test_three_levels_of_branching_aggregate_multiple_terminal_demands():
    result = calculate_duct_network(_three_level_network(), _options())
    flows = {segment.segment_id: segment.calculated_airflow_cfm for segment in result.segments}

    assert flows == {
        "S1": 1000,
        "S2": 100,
        "S3": 900,
        "S4": 200,
        "S5": 700,
        "S6": 300,
        "S7": 400,
    }
    assert result.calculated_airflow_cfm == pytest.approx(1000)
    assert flows["S1"] == pytest.approx(flows["S2"] + flows["S3"])
    assert flows["S3"] == pytest.approx(flows["S4"] + flows["S5"])
    assert flows["S5"] == pytest.approx(flows["S6"] + flows["S7"])
    assert {terminal.terminal_id: terminal.upstream_path_segment_ids for terminal in result.terminals} == {
        "T1": ("S1", "S2"),
        "T2": ("S1", "S3", "S4"),
        "T3": ("S1", "S3", "S5", "S6"),
        "T4": ("S1", "S3", "S5", "S7"),
    }


def test_airflow_and_results_are_independent_of_input_order():
    original = _branch_network()
    reversed_input = DuctNetwork(
        network_id=original.network_id,
        network_type=original.network_type,
        nodes=tuple(reversed(original.nodes)),
        segments=tuple(reversed(original.segments)),
        terminals=tuple(reversed(original.terminals)),
        source_node_id=original.source_node_id,
    )

    first = calculate_duct_network(original, _options())
    second = calculate_duct_network(reversed_input, _options())
    assert first.segments == second.segments
    assert first.terminals == second.terminals
    assert first.validation == second.validation


@pytest.mark.parametrize(
    ("node_order", "segment_order", "terminal_order"),
    [
        (("T2_NODE", "J1", "SRC", "T1_NODE"), ("S3", "S1", "S2"), ("T2", "T1")),
        (("SRC", "T1_NODE", "T2_NODE", "J1"), ("S2", "S3", "S1"), ("T1", "T2")),
        (("J1", "T2_NODE", "T1_NODE", "SRC"), ("S1", "S3", "S2"), ("T2", "T1")),
    ],
)
def test_multiple_input_permutations_preserve_flow_and_paths(
    node_order, segment_order, terminal_order
):
    source = _branch_network()
    node_by_id = {node.node_id: node for node in source.nodes}
    segment_by_id = {segment.segment_id: segment for segment in source.segments}
    terminal_by_id = {terminal.terminal_id: terminal for terminal in source.terminals}
    reordered = DuctNetwork(
        source.network_id,
        source.network_type,
        tuple(node_by_id[node_id] for node_id in node_order),
        tuple(segment_by_id[segment_id] for segment_id in segment_order),
        tuple(terminal_by_id[terminal_id] for terminal_id in terminal_order),
        source.source_node_id,
    )

    result = calculate_duct_network(reordered, _options())
    assert {item.segment_id: item.calculated_airflow_cfm for item in result.segments} == {
        "S1": 2500,
        "S2": 1000,
        "S3": 1500,
    }
    assert {item.terminal_id: item.upstream_path_segment_ids for item in result.terminals} == {
        "T1": ("S1", "S2"),
        "T2": ("S1", "S3"),
    }


def test_terminal_demands_resolve_to_segment_inputs_and_existing_loss_calculations():
    result = calculate_duct_network(_simple_network(), _options())
    segment = result.segments[0]
    sized = segment.sizing_result

    assert segment.segment_id == sized.tag == "S1"
    assert sized.length_ft == pytest.approx(30)
    assert sized.fitting_loss_inwg == pytest.approx(
        0.5 * sized.velocity_pressure_inwg
    )
    assert sized.total_modeled_loss_inwg == pytest.approx(
        sized.straight_friction_loss_inwg + sized.fitting_loss_inwg
    )


def test_network_sizing_preserves_every_existing_engine_output():
    network = _simple_network()
    network_segment = DuctNetworkSegment(
        "S1", "SRC", "T1_NODE", 30, width_in=16, height_in=12, fitting_k=0.5
    )
    fixed_network = DuctNetwork(
        network.network_id,
        network.network_type,
        network.nodes,
        (network_segment,),
        network.terminals,
        network.source_node_id,
    )
    options = DuctDesignOptions(
        max_velocity_fpm=100_000,
        max_friction_inwg_100ft=10,
        min_width_in=8,
        max_width_in=16,
        min_height_in=8,
        max_height_in=12,
    )
    actual = calculate_duct_network(fixed_network, options).segments[0].sizing_result
    expected = evaluate_rectangular_duct(
        DuctSegmentInput("S1", 1000, 30, 0.5), 16, 12, options
    )

    assert actual == expected


def test_sizing_engine_receives_calculated_flow_and_original_segment_identity(monkeypatch):
    import duct_design.network.network_engine as network_engine

    original_run_design = network_engine.run_design
    observed_inputs = []

    def observe_run_design(segments, options):
        rows = tuple(segments)
        observed_inputs.extend(rows)
        return original_run_design(rows, options)

    monkeypatch.setattr(network_engine, "run_design", observe_run_design)
    result = calculate_duct_network(_simple_network(), _options())

    assert len(observed_inputs) == 1
    assert observed_inputs[0].tag == "S1"
    assert observed_inputs[0].airflow_cfm == pytest.approx(1000)
    assert result.segments[0].sizing_result.tag == "S1"


def test_sizing_failure_is_reported_with_segment_identity():
    restrictive = DuctDesignOptions(
        max_velocity_fpm=1,
        max_friction_inwg_100ft=0.001,
        min_width_in=8,
        max_width_in=8,
        min_height_in=8,
        max_height_in=8,
        size_step_in=1,
    )
    result = calculate_duct_network(_simple_network(), restrictive)

    assert result.segments[0].sizing_result is None
    assert result.segments[0].validation_status is ValidationStatus.ERROR
    assert any(item.code == "segment_sizing_failed" for item in result.validation.diagnostics)


def test_manual_airflow_is_retained_and_mismatch_is_not_a_pass():
    network = _simple_network(airflow=1000, segment_airflow=900)
    result = calculate_duct_network(network, _options())
    segment = result.segments[0]

    assert segment.calculated_airflow_cfm == pytest.approx(1000)
    assert segment.specified_airflow_cfm == pytest.approx(900)
    assert segment.sizing_result.airflow_cfm == pytest.approx(1000)
    assert segment.airflow_source is AirflowSource.EXPLICIT_MISMATCH
    assert segment.validation_status is ValidationStatus.ERROR
    assert result.calculation_status is CalculationStatus.VALIDATION_FAILED
    assert any("900 CFM" in item.message and "1000 CFM" in item.message for item in result.validation.diagnostics)


def test_airflow_mismatch_policy_can_report_warning_without_a_false_pass():
    policy = NetworkValidationPolicy(mismatch_severity=DiagnosticSeverity.WARNING)
    result = calculate_duct_network(
        _simple_network(source_airflow=1200), _options(), policy
    )

    assert result.calculated_airflow_cfm == pytest.approx(1000)
    assert result.validation.is_valid
    assert result.calculation_status is CalculationStatus.COMPLETE_WITH_WARNINGS
    assert result.terminals[0].validation_status is ValidationStatus.WARNING


def test_source_flow_mismatch_reports_delta_and_relative_error():
    result = calculate_duct_network(_simple_network(source_airflow=1200), _options())
    diagnostic = next(
        item for item in result.validation.diagnostics
        if item.code == "source_airflow_mismatch"
    )

    assert "source minus calculated = 200 CFM" in diagnostic.message
    assert "relative error 20%" in diagnostic.message
    assert not result.validation.is_valid


@pytest.mark.parametrize(
    ("network", "expected_code"),
    [
        (
            DuctNetwork(
                "DUP_NODE", NetworkType.SUPPLY,
                (DuctNode("SRC", NodeType.SOURCE), DuctNode("SRC", NodeType.SOURCE)),
                (), (), "SRC",
            ),
            "duplicate_node_id",
        ),
        (
            DuctNetwork(
                "DUP_SEG", NetworkType.SUPPLY,
                (DuctNode("SRC", NodeType.SOURCE), DuctNode("END", NodeType.END)),
                (
                    DuctNetworkSegment("S", "SRC", "END", 10),
                    DuctNetworkSegment("S", "SRC", "END", 10),
                ),
                (DuctTerminal("T", "END", 100),), "SRC",
            ),
            "duplicate_segment_id",
        ),
        (
            DuctNetwork(
                "DUP_TERM", NetworkType.SUPPLY,
                (DuctNode("SRC", NodeType.SOURCE), DuctNode("T_NODE", NodeType.TERMINAL)),
                (DuctNetworkSegment("S", "SRC", "T_NODE", 10),),
                (DuctTerminal("T", "T_NODE", 100), DuctTerminal("T", "T_NODE", 100)),
                "SRC",
            ),
            "duplicate_terminal_id",
        ),
    ],
)
def test_duplicate_ids_are_rejected(network, expected_code):
    assert expected_code in _codes(network)
    with pytest.raises(DuctNetworkValidationError):
        solve_network_airflow(network)


def test_unknown_node_references_and_disconnected_elements_are_rejected():
    missing = DuctNetwork(
        "MISSING", NetworkType.SUPPLY,
        (DuctNode("SRC", NodeType.SOURCE), DuctNode("T", NodeType.TERMINAL)),
        (DuctNetworkSegment("S", "SRC", "UNKNOWN", 10),),
        (DuctTerminal("T1", "T", 100),), "SRC",
    )
    assert "unknown_node_reference" in _codes(missing)

    disconnected = DuctNetwork(
        "DISCONNECTED", NetworkType.SUPPLY,
        (
            DuctNode("SRC", NodeType.SOURCE),
            DuctNode("T", NodeType.TERMINAL),
            DuctNode("ORPHAN_A", NodeType.JUNCTION),
            DuctNode("ORPHAN_B", NodeType.END),
        ),
        (
            DuctNetworkSegment("S1", "SRC", "T", 10),
            DuctNetworkSegment("S2", "ORPHAN_A", "ORPHAN_B", 10),
        ),
        (DuctTerminal("T1", "T", 100),), "SRC",
    )
    assert {"disconnected_segment", "unreachable_node"} <= _codes(disconnected)


def test_terminal_connected_to_wrong_node_role_is_rejected():
    network = DuctNetwork(
        "WRONG_TERMINAL_NODE",
        NetworkType.SUPPLY,
        (
            DuctNode("SRC", NodeType.SOURCE),
            DuctNode("J1", NodeType.JUNCTION),
        ),
        (DuctNetworkSegment("S1", "SRC", "J1", 10),),
        (DuctTerminal("T1", "J1", 100),),
        "SRC",
    )

    assert "terminal_node_type" in _codes(network)
    with pytest.raises(DuctNetworkValidationError, match="must attach"):
        solve_network_airflow(network)


def test_cycle_and_unconnected_terminal_are_rejected_with_diagnostics():
    cycle = DuctNetwork(
        "CYCLE", NetworkType.SUPPLY,
        (
            DuctNode("SRC", NodeType.SOURCE),
            DuctNode("J1", NodeType.JUNCTION),
            DuctNode("J2", NodeType.JUNCTION),
            DuctNode("T", NodeType.TERMINAL),
        ),
        (
            DuctNetworkSegment("S1", "SRC", "J1", 10),
            DuctNetworkSegment("S2", "J1", "J2", 10),
            DuctNetworkSegment("S3", "J2", "J1", 10),
            DuctNetworkSegment("S4", "J2", "T", 10),
        ),
        (DuctTerminal("T1", "T", 100),), "SRC",
    )
    assert "cycle_detected" in _codes(cycle)
    with pytest.raises(DuctNetworkValidationError, match="cycle"):
        calculate_duct_network(cycle, _options())

    unconnected = DuctNetwork(
        "NO_LINK", NetworkType.SUPPLY,
        (
            DuctNode("SRC", NodeType.SOURCE),
            DuctNode("END", NodeType.END),
            DuctNode("T", NodeType.TERMINAL),
        ),
        (DuctNetworkSegment("S1", "SRC", "END", 10),),
        (DuctTerminal("T1", "T", 100),), "SRC",
    )
    assert "unreachable_terminal" in _codes(unconnected)
    with pytest.raises(DuctNetworkValidationError):
        solve_network_airflow(unconnected)


def test_invalid_node_types_self_loops_and_additional_sources_are_rejected():
    base = _simple_network()
    invalid_type = DuctNetwork(
        base.network_id,
        base.network_type,
        (DuctNode("SRC", "UNKNOWN"), base.nodes[1]),
        base.segments,
        base.terminals,
        base.source_node_id,
    )
    assert "invalid_node_type" in _codes(invalid_type)

    self_loop = DuctNetwork(
        base.network_id,
        base.network_type,
        base.nodes,
        (DuctNetworkSegment("S1", "SRC", "SRC", 10),),
        base.terminals,
        base.source_node_id,
    )
    assert "self_loop" in _codes(self_loop)

    additional_source = DuctNetwork(
        "MULTI_SOURCE",
        NetworkType.SUPPLY,
        base.nodes + (DuctNode("SRC2", NodeType.SOURCE),),
        base.segments,
        base.terminals,
        base.source_node_id,
    )
    assert {"source_count", "unexpected_source"} <= _codes(additional_source)


@pytest.mark.parametrize("bad_flow", [-1, math.nan, math.inf, -math.inf])
def test_invalid_terminal_and_source_airflow_are_rejected(bad_flow):
    terminal_network = _simple_network(airflow=bad_flow)
    assert "invalid_terminal_airflow" in _codes(terminal_network)

    source_network = _simple_network(source_airflow=bad_flow)
    assert "invalid_source_airflow" in _codes(source_network)


def test_integer_airflows_and_lengths_outside_float_range_are_diagnostics():
    network = DuctNetwork(
        "UNREPRESENTABLE",
        NetworkType.SUPPLY,
        (
            DuctNode("SRC", NodeType.SOURCE),
            DuctNode("T", NodeType.TERMINAL),
        ),
        (DuctNetworkSegment("S1", "SRC", "T", 10**1000),),
        (DuctTerminal("T1", "T", 100),),
        "SRC",
    )

    assert "invalid_segment_length" in _codes(network)
    with pytest.raises(DuctNetworkValidationError):
        calculate_duct_network(network, _options())


@pytest.mark.parametrize(
    ("segment_updates", "expected_code"),
    [
        ({"length_ft": math.nan}, "invalid_segment_length"),
        ({"length_ft": math.inf}, "invalid_segment_length"),
        ({"length_ft": 0}, "invalid_segment_length"),
        ({"airflow_cfm": -1}, "invalid_segment_airflow"),
        ({"airflow_cfm": math.inf}, "invalid_segment_airflow"),
        ({"fitting_k": -0.1}, "invalid_fitting_k"),
        ({"fitting_k": math.nan}, "invalid_fitting_k"),
        ({"width_in": 10}, "incomplete_dimensions"),
    ],
)
def test_invalid_segment_inputs_are_rejected(segment_updates, expected_code):
    segment_values = {"length_ft": 30, **segment_updates}
    segment = DuctNetworkSegment("S1", "SRC", "T1_NODE", **segment_values)
    network = _simple_network()
    invalid = DuctNetwork(
        network.network_id,
        network.network_type,
        network.nodes,
        (segment,),
        network.terminals,
        network.source_node_id,
    )
    assert expected_code in _codes(invalid)


def test_zero_demand_is_valid_but_does_not_run_invalid_zero_flow_sizing():
    result = calculate_duct_network(_simple_network(airflow=0), _options())
    segment = result.segments[0]

    assert result.calculated_airflow_cfm == 0
    assert segment.calculated_airflow_cfm == 0
    assert segment.sizing_result is None
    assert segment.airflow_source is AirflowSource.ZERO_DEMAND
    assert segment.validation_status is ValidationStatus.PASS


def test_zero_demand_still_rejects_invalid_design_options():
    with pytest.raises(ValueError, match="maximum velocity must be finite and positive"):
        calculate_duct_network(
            _simple_network(airflow=0),
            DuctDesignOptions(max_velocity_fpm=-1),
        )


def test_zero_flow_branch_is_not_sized_when_other_branch_has_demand():
    network = DuctNetwork(
        "ZERO_BRANCH",
        NetworkType.SUPPLY,
        (
            DuctNode("SRC", NodeType.SOURCE),
            DuctNode("J1", NodeType.JUNCTION),
            DuctNode("T1_NODE", NodeType.TERMINAL),
            DuctNode("ZERO_END", NodeType.END),
        ),
        (
            DuctNetworkSegment("MAIN", "SRC", "J1", 20),
            DuctNetworkSegment("ACTIVE", "J1", "T1_NODE", 10),
            DuctNetworkSegment("ZERO", "J1", "ZERO_END", 5),
        ),
        (DuctTerminal("T1", "T1_NODE", 500),),
        "SRC",
    )

    result = calculate_duct_network(network, _options())
    segments = {segment.segment_id: segment for segment in result.segments}
    assert segments["MAIN"].calculated_airflow_cfm == pytest.approx(500)
    assert segments["ACTIVE"].calculated_airflow_cfm == pytest.approx(500)
    assert segments["ZERO"].calculated_airflow_cfm == 0
    assert segments["ZERO"].sizing_result is None
    assert segments["ZERO"].airflow_source is AirflowSource.ZERO_DEMAND


def test_overflowed_aggregate_terminal_demand_is_rejected():
    network = DuctNetwork(
        "OVERFLOW",
        NetworkType.SUPPLY,
        (
            DuctNode("SRC", NodeType.SOURCE),
            DuctNode("J", NodeType.JUNCTION),
            DuctNode("T1", NodeType.TERMINAL),
            DuctNode("T2", NodeType.TERMINAL),
        ),
        (
            DuctNetworkSegment("S1", "SRC", "J", 10),
            DuctNetworkSegment("S2", "J", "T1", 10),
            DuctNetworkSegment("S3", "J", "T2", 10),
        ),
        (
            DuctTerminal("D1", "T1", 1e308),
            DuctTerminal("D2", "T2", 1e308),
        ),
        "SRC",
    )
    with pytest.raises(ValueError, match="Aggregated airflow"):
        solve_network_airflow(network)


def test_fixed_dimensions_use_existing_duct_evaluation():
    network = _simple_network()
    fixed_segment = DuctNetworkSegment(
        "S1", "SRC", "T1_NODE", 30, width_in=16, height_in=12, fitting_k=0.5
    )
    fixed = DuctNetwork(
        network.network_id, network.network_type, network.nodes,
        (fixed_segment,), network.terminals, network.source_node_id,
    )
    fixed_options = DuctDesignOptions(
        max_velocity_fpm=100_000,
        max_friction_inwg_100ft=10,
        min_width_in=8,
        max_width_in=16,
        min_height_in=8,
        max_height_in=12,
    )
    result = calculate_duct_network(fixed, fixed_options)
    assert result.segments[0].sizing_result.width_in == 16
    assert result.segments[0].sizing_result.height_in == 12


def test_fixed_dimensions_that_exceed_criteria_are_reported_as_errors():
    network = _simple_network()
    segment = DuctNetworkSegment(
        "S1", "SRC", "T1_NODE", 30, width_in=4, height_in=4
    )
    fixed = DuctNetwork(
        network.network_id, network.network_type, network.nodes,
        (segment,), network.terminals, network.source_node_id,
    )
    result = calculate_duct_network(fixed, _options())

    assert result.segments[0].sizing_result is None
    assert result.segments[0].validation_status is ValidationStatus.ERROR
    assert any(
        item.code == "specified_size_exceeds_criteria"
        for item in result.validation.diagnostics
    )


def test_fixed_dimensions_must_match_configured_size_grid():
    network = _simple_network()
    segment = DuctNetwork(
        network.network_id,
        network.network_type,
        network.nodes,
        (
            DuctNetworkSegment(
                "S1", "SRC", "T1_NODE", 30, width_in=9.5, height_in=8
            ),
        ),
        network.terminals,
        network.source_node_id,
    )
    result = calculate_duct_network(
        segment,
        DuctDesignOptions(
            max_velocity_fpm=100_000,
            max_friction_inwg_100ft=10,
            min_width_in=8,
            max_width_in=10,
            min_height_in=8,
            max_height_in=8,
            size_step_in=1,
        ),
    )

    assert result.segments[0].sizing_result is not None
    assert result.segments[0].validation_status is ValidationStatus.ERROR
    assert any(
        item.code == "specified_size_off_grid"
        for item in result.validation.diagnostics
    )


def test_tiny_fixed_dimensions_are_rejected_before_numeric_sizing():
    network = _simple_network()
    segment = DuctNetworkSegment(
        "S1", "SRC", "T1_NODE", 30, width_in=1e-300, height_in=1e-300
    )
    fixed = DuctNetwork(
        network.network_id,
        network.network_type,
        network.nodes,
        (segment,),
        network.terminals,
        network.source_node_id,
    )

    result = calculate_duct_network(fixed, _options())
    assert result.segments[0].sizing_result is None
    assert result.segments[0].validation_status is ValidationStatus.ERROR
    assert any(
        item.code == "specified_size_exceeds_criteria"
        for item in result.validation.diagnostics
    )


def test_unrepresentable_sizing_result_is_reported_without_nonfinite_losses():
    network = _simple_network(airflow=1e200)
    segment = DuctNetworkSegment(
        "S1", "SRC", "T1_NODE", 30, width_in=8, height_in=8
    )
    fixed = DuctNetwork(
        network.network_id,
        network.network_type,
        network.nodes,
        (segment,),
        network.terminals,
        network.source_node_id,
    )

    result = calculate_duct_network(fixed, _options())
    assert result.segments[0].sizing_result is None
    assert result.segments[0].validation_status is ValidationStatus.ERROR
    assert any(
        item.code == "segment_sizing_failed"
        for item in result.validation.diagnostics
    )


def test_separate_supply_and_return_network_calculations_do_not_share_airflow():
    supply = calculate_duct_network(_simple_network(airflow=1200), _options())
    return_network = DuctNetwork(
        "RETURN1",
        NetworkType.RETURN,
        _simple_network(airflow=450).nodes,
        _simple_network(airflow=450).segments,
        _simple_network(airflow=450).terminals,
        "SRC",
    )
    ret = calculate_duct_network(return_network, _options())

    assert supply.calculated_airflow_cfm == pytest.approx(1200)
    assert ret.calculated_airflow_cfm == pytest.approx(450)
    assert supply.network_type is NetworkType.SUPPLY
    assert ret.network_type is NetworkType.RETURN



def test_round_network_segment_uses_downstream_terminal_airflow_and_circular_area():
    network = DuctNetwork(
        network_id="ROUND-NET",
        network_type=NetworkType.SUPPLY,
        nodes=(
            DuctNode("SRC", NodeType.SOURCE),
            DuctNode("T1_NODE", NodeType.TERMINAL),
        ),
        segments=(
            DuctNetworkSegment(
                "R1", "SRC", "T1_NODE", 30,
                duct_shape=DuctShape.ROUND,
            ),
        ),
        terminals=(DuctTerminal("T1", "T1_NODE", 1000),),
        source_node_id="SRC",
    )
    options = DuctDesignOptions(
        max_velocity_fpm=1500,
        max_friction_inwg_100ft=10,
        min_width_in=8,
        max_width_in=48,
        min_height_in=8,
        max_height_in=24,
        size_step_in=1,
    )

    result = calculate_duct_network(network, options)
    segment = result.segments[0].sizing_result

    assert result.validation.is_valid
    assert result.segments[0].calculated_airflow_cfm == pytest.approx(1000)
    assert segment.diameter_in == pytest.approx(12)
    assert segment.area_sq_in == pytest.approx(math.pi * 12**2 / 4)
    # The shared catalog conversion is 0.47195 L/s per CFM (2 dp).
    expected_velocity_fpm = (
        1000 * 0.47195 / 1000
        / (math.pi * (12 * 0.0254) ** 2 / 4)
        * 196.850394
    )
    assert segment.velocity_fpm == pytest.approx(expected_velocity_fpm, rel=1e-9)
    assert segment.straight_friction_loss_inwg >= 0
    assert segment.fitting_loss_inwg == pytest.approx(0)



def test_mixed_round_rectangular_critical_path_sums_each_shape_pressure_loss():
    from duct_design.network.pressure_analysis import analyze_critical_path

    source = _branch_network()
    segments = (
        DuctNetworkSegment(
            "S1", "SRC", "J1", 30, duct_shape=DuctShape.ROUND, diameter_in=18
        ),
        DuctNetworkSegment("S2", "J1", "T1_NODE", 20),
        DuctNetworkSegment(
            "S3", "J1", "T2_NODE", 25, duct_shape=DuctShape.ROUND, diameter_in=16
        ),
    )
    network = DuctNetwork(
        source.network_id, source.network_type, source.nodes, segments,
        (
            DuctTerminal("T1", "T1_NODE", 1000, pressure_loss_inwg=0.05, pressure_loss_data_source="MANUFACTURER", pressure_loss_source_reference="Diffuser catalog", pressure_loss_source_revision="rev-1"),
            DuctTerminal("T2", "T2_NODE", 1500, pressure_loss_inwg=0.08, pressure_loss_data_source="MANUFACTURER", pressure_loss_source_reference="Diffuser catalog", pressure_loss_source_revision="rev-1"),
        ),
        source.source_node_id,
    )

    result = calculate_duct_network(network, _options())
    analysis = analyze_critical_path(network, result)

    assert result.validation.is_valid
    assert analysis.pressure_budget_complete
    assert analysis.critical_terminal_id in {"T1", "T2"}
    paths = {item.terminal_id: item for item in analysis.terminal_paths}
    for terminal_id, terminal_loss in (("T1", 0.05), ("T2", 0.08)):
        path = paths[terminal_id]
        segment_total = sum(
            item.straight_loss_inwg + item.fitting_loss_inwg
            for item in path.segment_losses
        )
        assert path.terminal_pressure_loss_inwg == pytest.approx(terminal_loss)
        assert path.total_loss_inwg == pytest.approx(segment_total + terminal_loss)
    assert analysis.critical_path_pressure_loss_inwg == pytest.approx(
        max(item.total_loss_inwg for item in paths.values())
    )


def test_mixed_round_and_rectangular_network_segments_keep_flow_conservation():
    source = _branch_network()
    segments = (
        DuctNetworkSegment(
            "S1", "SRC", "J1", 30, duct_shape=DuctShape.ROUND, diameter_in=18
        ),
        DuctNetworkSegment("S2", "J1", "T1_NODE", 20),
        DuctNetworkSegment(
            "S3", "J1", "T2_NODE", 25, duct_shape=DuctShape.ROUND, diameter_in=16
        ),
    )
    network = DuctNetwork(
        source.network_id, source.network_type, source.nodes, segments,
        source.terminals, source.source_node_id,
    )

    result = calculate_duct_network(network, _options())
    rows = {item.segment_id: item for item in result.segments}

    assert result.validation.is_valid
    assert rows["S1"].calculated_airflow_cfm == pytest.approx(2500)
    assert rows["S2"].calculated_airflow_cfm == pytest.approx(1000)
    assert rows["S3"].calculated_airflow_cfm == pytest.approx(1500)
    assert rows["S1"].sizing_result.diameter_in == pytest.approx(18)
    assert rows["S2"].sizing_result.width_in == pytest.approx(8)
    assert rows["S3"].sizing_result.diameter_in == pytest.approx(16)


def test_round_network_rejects_conflicting_rectangular_dimensions():
    network = DuctNetwork(
        network_id="ROUND-CONFLICT",
        network_type=NetworkType.SUPPLY,
        nodes=(
            DuctNode("SRC", NodeType.SOURCE),
            DuctNode("T1_NODE", NodeType.TERMINAL),
        ),
        segments=(
            DuctNetworkSegment(
                "R1", "SRC", "T1_NODE", 30,
                width_in=12, height_in=12, duct_shape=DuctShape.ROUND,
            ),
        ),
        terminals=(DuctTerminal("T1", "T1_NODE", 1000),),
        source_node_id="SRC",
    )

    validation = validate_network(network)
    assert not validation.is_valid
    assert any(
        item.code == "conflicting_duct_dimensions"
        for item in validation.diagnostics
    )



def test_explicit_round_diameter_is_checked_against_velocity_and_friction_limits():
    network = DuctNetwork(
        network_id="ROUND-FAIL",
        network_type=NetworkType.SUPPLY,
        nodes=(
            DuctNode("SRC", NodeType.SOURCE),
            DuctNode("T1_NODE", NodeType.TERMINAL),
        ),
        segments=(
            DuctNetworkSegment(
                "R1", "SRC", "T1_NODE", 30,
                duct_shape=DuctShape.ROUND, diameter_in=4,
            ),
        ),
        terminals=(DuctTerminal("T1", "T1_NODE", 1000),),
        source_node_id="SRC",
    )
    options = DuctDesignOptions(
        max_velocity_fpm=500,
        max_friction_inwg_100ft=0.08,
        min_width_in=8,
        max_width_in=48,
        min_height_in=8,
        max_height_in=24,
        size_step_in=1,
    )

    result = calculate_duct_network(network, options)

    assert not result.validation.is_valid
    assert any(
        item.code == "specified_size_exceeds_criteria"
        and "velocity limit" in item.message
        for item in result.validation.diagnostics
    )


def test_network_public_exports_are_unique_and_include_duct_shape():
    import duct_design.network as network_api

    assert len(network_api.__all__) == len(set(network_api.__all__))
    assert "DuctShape" in network_api.__all__
    assert network_api.DuctShape.ROUND.value == "ROUND"


def test_critical_path_includes_terminal_loss_and_marks_complete_budget():
    from dataclasses import replace

    from duct_design.network.pressure_analysis import (
        PressureAnalysisStatus,
        analyze_critical_path,
    )

    network = replace(
        _simple_network(),
        terminals=(DuctTerminal("T1", "T1_NODE", 1000, pressure_loss_inwg=0.05, pressure_loss_data_source="MANUFACTURER", pressure_loss_source_reference="Diffuser catalog", pressure_loss_source_revision="rev-1"),),
    )
    result = calculate_duct_network(network, _options())
    analysis = analyze_critical_path(network, result)

    assert analysis.status is PressureAnalysisStatus.COMPLETE
    assert analysis.pressure_budget_complete
    assert analysis.critical_terminal_id == "T1"
    assert analysis.critical_path_pressure_loss_inwg == pytest.approx(
        result.segments[0].sizing_result.total_modeled_loss_inwg + 0.05
    )


def test_critical_path_missing_terminal_loss_is_explicitly_incomplete():
    from duct_design.network.pressure_analysis import (
        PressureAnalysisStatus,
        analyze_critical_path,
    )

    network = _simple_network()
    result = calculate_duct_network(network, _options())
    analysis = analyze_critical_path(network, result)

    assert analysis.status is PressureAnalysisStatus.COMPLETE
    assert not analysis.pressure_budget_complete
    assert analysis.critical_path_pressure_loss_inwg is None
    assert analysis.terminal_paths[0].terminal_pressure_loss_inwg is None


def test_critical_path_terminal_loss_overflow_fails_closed():
    from dataclasses import replace

    from duct_design.network.pressure_analysis import (
        PressureAnalysisStatus,
        analyze_critical_path,
    )

    network = replace(
        _simple_network(airflow=1000.0),
        terminals=(DuctTerminal("T1", "T1_NODE", 1000, pressure_loss_inwg=1e308),),
    )
    result = calculate_duct_network(network, _options())
    segment_result = result.segments[0]
    sizing = segment_result.sizing_result
    overflow_sizing = replace(
        sizing,
        straight_friction_loss_inwg=1e308,
        fitting_loss_inwg=0.0,
        total_modeled_loss_inwg=1e308,
    )
    overflow_segment = replace(segment_result, sizing_result=overflow_sizing)
    overflow_result = replace(result, segments=(overflow_segment,))
    analysis = analyze_critical_path(network, overflow_result)

    assert analysis.status is PressureAnalysisStatus.INVALID
    assert not analysis.pressure_budget_complete
    assert analysis.critical_path_pressure_loss_inwg is None
    assert any(item.code == "path_pressure_overflow" for item in analysis.diagnostics)
    assert all(
        item.total_loss_inwg is None or math.isfinite(item.total_loss_inwg)
        for item in analysis.terminal_paths
    )


def test_explicit_return_critical_path_follows_grille_to_fan_direction():
    from duct_design.network.pressure_analysis import (
        PressureAnalysisStatus,
        analyze_critical_path,
    )

    network = DuctNetwork(
        network_id="RETURN-PRESSURE",
        network_type=NetworkType.RETURN,
        nodes=(
            DuctNode("GRILLE", NodeType.TERMINAL),
            DuctNode("FAN", NodeType.END),
        ),
        segments=(
            DuctNetworkSegment("RET-1", "GRILLE", "FAN", 30, fitting_k=0.5),
        ),
        terminals=(
            DuctTerminal("RG-1", "GRILLE", 500, pressure_loss_inwg=0.03, pressure_loss_data_source="MANUFACTURER", pressure_loss_source_reference="Return grille catalog", pressure_loss_source_revision="rev-1"),
        ),
        source_node_id="FAN",
        sink_node_id="FAN",
    )
    result = calculate_duct_network(network, _options())
    analysis = analyze_critical_path(network, result)

    assert result.validation.is_valid
    assert analysis.status is PressureAnalysisStatus.COMPLETE
    assert analysis.pressure_budget_complete
    assert analysis.critical_terminal_id == "RG-1"
    assert analysis.critical_path_segment_ids == ("RET-1",)
    assert analysis.critical_path_pressure_loss_inwg == pytest.approx(
        result.segments[0].sizing_result.total_modeled_loss_inwg + 0.03
    )
