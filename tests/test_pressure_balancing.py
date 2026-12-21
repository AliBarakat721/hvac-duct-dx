import math
from dataclasses import replace

import pytest

from duct_design import (
    DuctDesignOptions,
    DuctNetwork,
    EngineeringOrchestrator,
    DuctNetworkSegment,
    DuctNode,
    DuctTerminal,
    NetworkType,
    NodeType,
    PressureBalancingStatus,
    analyze_pressure_balancing,
    calculate_duct_network,
)


def options():
    return DuctDesignOptions(
        max_velocity_fpm=100_000,
        max_friction_inwg_100ft=10,
        min_width_in=8,
        max_width_in=16,
        min_height_in=8,
        max_height_in=16,
    )


def branch_network(*, reverse=False, network_type=NetworkType.SUPPLY):
    nodes = (
        DuctNode("SRC", NodeType.SOURCE),
        DuctNode("J", NodeType.JUNCTION),
        DuctNode("T1N", NodeType.TERMINAL),
        DuctNode("T2N", NodeType.TERMINAL),
    )
    segments = (
        DuctNetworkSegment("MAIN", "SRC", "J", 20, width_in=12, height_in=12, fitting_k=0.2),
        DuctNetworkSegment("LOW", "J", "T1N", 40, width_in=12, height_in=12, fitting_k=0.1),
        DuctNetworkSegment("HIGH", "J", "T2N", 10, width_in=8, height_in=8, fitting_k=3.0),
    )
    terminals = (DuctTerminal("T1", "T1N", 400, pressure_loss_inwg=0.0), DuctTerminal("T2", "T2N", 400, pressure_loss_inwg=0.0))
    if reverse:
        nodes, segments, terminals = (
            tuple(reversed(nodes)),
            tuple(reversed(segments)),
            tuple(reversed(terminals)),
        )
    return DuctNetwork("BALANCE", network_type, nodes, segments, terminals, "SRC")


def calculate(network=None):
    network = network or branch_network()
    return network, calculate_duct_network(network, options())


def test_lower_loss_path_gets_only_the_additional_loss_needed_to_match_critical_path():
    network, sizing = calculate()
    result = analyze_pressure_balancing(network, sizing)

    assert result.status is PressureBalancingStatus.COMPLETE
    assert result.critical_terminal_id == "T2"
    assert result.critical_path_pressure_loss_inwg is not None
    requirements = {item.terminal_id: item for item in result.terminal_requirements}
    low = requirements["T1"]
    critical = requirements["T2"]

    assert not low.is_critical
    assert low.required_additional_loss_inwg == pytest.approx(
        result.critical_path_pressure_loss_inwg - low.current_path_loss_inwg
    )
    assert low.required_additional_loss_inwg > 0
    assert low.equalized_path_loss_inwg == pytest.approx(result.critical_path_pressure_loss_inwg)
    assert critical.is_critical
    assert critical.required_additional_loss_inwg == 0
    assert critical.equalized_path_loss_inwg == pytest.approx(
        result.critical_path_pressure_loss_inwg
    )


def test_result_is_deterministic_for_network_input_order():
    network, sizing = calculate()
    reversed_network, reversed_sizing = calculate(branch_network(reverse=True))
    assert analyze_pressure_balancing(network, sizing) == analyze_pressure_balancing(
        reversed_network, reversed_sizing
    )


def test_equal_path_losses_require_no_additional_balancing_loss():
    network = branch_network()
    segments = (
        network.segments[0],
        replace(network.segments[1], length_ft=10, fitting_k=0.1),
        replace(network.segments[2], width_in=12, height_in=12, fitting_k=0.1),
    )
    equal_network = replace(network, segments=segments)
    equal_network, sizing = calculate(equal_network)
    result = analyze_pressure_balancing(equal_network, sizing)

    assert result.status is PressureBalancingStatus.COMPLETE
    assert result.critical_terminal_id == "T1"
    assert all(
        item.required_additional_loss_inwg == pytest.approx(0)
        for item in result.terminal_requirements
    )


def test_incomplete_pressure_path_is_invalid_and_does_not_invent_a_balancing_value():
    network, sizing = calculate()
    missing_main = replace(
        sizing,
        segments=tuple(
            replace(item, sizing_result=None) if item.segment_id == "MAIN" else item
            for item in sizing.segments
        ),
    )
    result = analyze_pressure_balancing(network, missing_main)

    assert result.status is PressureBalancingStatus.INVALID
    assert any(item.code == "missing_segment_sizing_result" for item in result.diagnostics)
    assert all(item.required_additional_loss_inwg is None for item in result.terminal_requirements)


def test_return_network_balancing_is_explicitly_unsupported():
    network, sizing = calculate(branch_network(network_type=NetworkType.RETURN))
    result = analyze_pressure_balancing(network, sizing)

    assert result.status is PressureBalancingStatus.UNSUPPORTED
    assert result.critical_terminal_id is None
    assert result.terminal_requirements == ()
    assert any(item.code == "return_network_unsupported" for item in result.diagnostics)


def test_public_api_exports_balancing_service():
    import duct_design

    assert duct_design.analyze_pressure_balancing is analyze_pressure_balancing
    assert "analyze_pressure_balancing" in duct_design.__all__
    assert "PressureBalancingResult" in duct_design.__all__


def test_non_finite_design_loss_data_is_rejected():
    network, sizing = calculate()
    first = sizing.segments[0]
    invalid_sizing = replace(first.sizing_result, total_modeled_loss_inwg=math.nan)
    invalid = replace(
        sizing,
        segments=(replace(first, sizing_result=invalid_sizing), *sizing.segments[1:]),
    )
    result = analyze_pressure_balancing(network, invalid)
    assert result.status is PressureBalancingStatus.INVALID
    assert any(item.code == "invalid_segment_pressure_loss" for item in result.diagnostics)


def test_orchestrator_includes_pressure_balancing_in_authoritative_result_and_report():
    from duct_design.reporting import engineering_report_table

    network = branch_network()
    result = EngineeringOrchestrator().calculate(network, options())

    assert result.pressure_balancing is not None
    assert result.pressure_balancing.status is PressureBalancingStatus.COMPLETE
    _headers, rows, _summary = engineering_report_table(result)
    assert "Balancing requirement" in {row[0] for row in rows}
