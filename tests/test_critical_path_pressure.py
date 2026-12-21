import math
from dataclasses import replace

import pytest

from duct_design.fan.boundary import (
    EQUIPMENT_BOUNDARY_COMPONENT_TYPES,
    FanBoundaryInventory,
    FanBoundaryInventoryItem,
    FanEquipmentArrangement,
    InventoryDisposition,
)
from duct_design import (
    DuctDesignOptions,
    EngineeringOrchestrator,
    FanBoundaryInput,
    DuctNetworkCalculationError,
    DuctNetworkValidationError,
    DuctNetwork,
    DuctNetworkSegment,
    DuctNode,
    DuctTerminal,
    NetworkType,
    NodeType,
    PressureAnalysisStatus,
    analyze_critical_path,
    calculate_duct_network,
)


def _empty_inventory(fan_id, inlet_reference, outlet_reference):
    return FanBoundaryInventory(
        fan_id=fan_id,
        arrangement=FanEquipmentArrangement.DRAW_THROUGH,
        inlet_reference=inlet_reference,
        outlet_reference=outlet_reference,
        reviewed_component_types=tuple(EQUIPMENT_BOUNDARY_COMPONENT_TYPES),
        components=tuple(
            FanBoundaryInventoryItem(
                f"NOT-INSTALLED-{kind.value}",
                kind,
                InventoryDisposition.NOT_INSTALLED,
            )
            for kind in EQUIPMENT_BOUNDARY_COMPONENT_TYPES
        ),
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
    terminals = (DuctTerminal("T1", "T1N", 400, pressure_loss_inwg=0.0, pressure_loss_data_source="USER_PROVIDED", pressure_loss_source_reference="critical-path test fixture", pressure_loss_source_revision="fixture-1"), DuctTerminal("T2", "T2N", 400, pressure_loss_inwg=0.0, pressure_loss_data_source="USER_PROVIDED", pressure_loss_source_reference="critical-path test fixture", pressure_loss_source_revision="fixture-1"))
    if reverse:
        nodes, segments, terminals = tuple(reversed(nodes)), tuple(reversed(segments)), tuple(reversed(terminals))
    return DuctNetwork("PRESSURE", network_type, nodes, segments, terminals, "SRC")


def calculate(network=None):
    network = network or branch_network()
    return network, calculate_duct_network(network, options())


def test_single_path_sums_straight_fitting_and_total_without_double_counting():
    network = DuctNetwork(
        "ONE", NetworkType.SUPPLY,
        (DuctNode("SRC", NodeType.SOURCE), DuctNode("T", NodeType.TERMINAL)),
        (DuctNetworkSegment("S1", "SRC", "T", 30, width_in=12, height_in=12, fitting_k=1.0),),
        (DuctTerminal("TERM", "T", 500, pressure_loss_inwg=0.0, pressure_loss_data_source="USER_PROVIDED", pressure_loss_source_reference="critical-path test fixture", pressure_loss_source_revision="fixture-1"),), "SRC",
    )
    network, sized = calculate(network)
    result = analyze_critical_path(network, sized)
    segment = sized.segments[0].sizing_result
    assert result.critical_terminal_id == "TERM"
    assert result.critical_path_segment_ids == ("S1",)
    assert result.critical_path_pressure_loss_inwg == pytest.approx(segment.total_modeled_loss_inwg)
    path = result.terminal_paths[0]
    assert path.straight_loss_inwg == pytest.approx(segment.straight_friction_loss_inwg)
    assert path.fitting_loss_inwg == pytest.approx(segment.fitting_loss_inwg)
    assert path.total_loss_inwg == pytest.approx(path.straight_loss_inwg + path.fitting_loss_inwg)


def test_branch_paths_share_upstream_once_and_select_higher_loss_not_longer_path():
    network, sized = calculate()
    result = analyze_critical_path(network, sized)
    paths = {path.terminal_id: path for path in result.terminal_paths}
    assert paths["T1"].segment_ids == ("MAIN", "LOW")
    assert paths["T2"].segment_ids == ("MAIN", "HIGH")
    sized_by_id = {item.segment_id: item for item in sized.segments}
    main_loss = sized_by_id["MAIN"].sizing_result.total_modeled_loss_inwg
    assert paths["T1"].total_loss_inwg == pytest.approx(main_loss + paths["T1"].segment_losses[1].total_loss_inwg)
    assert result.critical_terminal_id == "T2"
    assert result.critical_path_pressure_loss_inwg == pytest.approx(paths["T2"].total_loss_inwg)
    assert paths["T1"].difference_from_critical_inwg == pytest.approx(
        paths["T2"].total_loss_inwg - paths["T1"].total_loss_inwg
    )


def test_deterministic_for_input_order_and_equal_loss_tie_uses_terminal_id():
    network, sized = calculate()
    reversed_network, reversed_sized = calculate(branch_network(reverse=True))
    assert analyze_critical_path(network, sized) == analyze_critical_path(reversed_network, reversed_sized)

    equal = branch_network()
    equal = replace(equal, segments=(
        equal.segments[0],
        replace(equal.segments[1], length_ft=10, fitting_k=0.1),
        replace(equal.segments[2], width_in=12, height_in=12, fitting_k=0.1),
    ))
    _, equal_sized = calculate(equal)
    equal_result = analyze_critical_path(equal, equal_sized)
    assert equal_result.critical_terminal_id == "T1"


def test_segment_details_are_reported_in_critical_path_order():
    network, sized = calculate()
    result = analyze_critical_path(network, sized)
    assert tuple(item.segment_id for item in result.critical_path_segments) == result.critical_path_segment_ids
    assert result.pressure_unit == "in.w.g."
    assert result.status is PressureAnalysisStatus.COMPLETE


def test_missing_segment_result_is_explicit_and_does_not_invent_zero():
    network, sized = calculate()
    missing_segments = tuple(
        replace(item, sizing_result=None) if item.segment_id == "MAIN" else item
        for item in sized.segments
    )
    missing = replace(sized, segments=missing_segments)
    result = analyze_critical_path(network, missing)
    assert result.status is PressureAnalysisStatus.INVALID
    assert any(item.code == "missing_segment_sizing_result" for item in result.diagnostics)
    assert all(path.total_loss_inwg is None for path in result.terminal_paths)


@pytest.mark.parametrize("field", ["straight_friction_loss_inwg", "fitting_loss_inwg", "total_modeled_loss_inwg"])
def test_negative_nan_and_infinite_pressure_values_are_rejected(field):
    network, sized = calculate()
    replacement = replace(sized.segments[0].sizing_result, **{field: -1.0})
    bad = replace(sized, segments=(replace(sized.segments[0], sizing_result=replacement), *sized.segments[1:]))
    assert any(item.code == "invalid_segment_pressure_loss" for item in analyze_critical_path(network, bad).diagnostics)
    for value in (math.nan, math.inf, -math.inf):
        replacement = replace(sized.segments[0].sizing_result, **{field: value})
        bad = replace(sized, segments=(replace(sized.segments[0], sizing_result=replacement), *sized.segments[1:]))
        assert any(item.code == "invalid_segment_pressure_loss" for item in analyze_critical_path(network, bad).diagnostics)


def test_extremely_large_finite_component_sum_reports_overflow():
    network, sized = calculate()
    huge = replace(
        sized.segments[0].sizing_result,
        straight_friction_loss_inwg=1e308,
        fitting_loss_inwg=1e308,
        total_modeled_loss_inwg=2e308,
    )
    bad = replace(sized, segments=(replace(sized.segments[0], sizing_result=huge), *sized.segments[1:]))
    result = analyze_critical_path(network, bad)
    assert any(item.code == "invalid_segment_pressure_loss" for item in result.diagnostics)


def test_inconsistent_total_is_rejected_with_component_tolerance():
    network, sized = calculate()
    original = sized.segments[0].sizing_result
    bad_total = replace(original, total_modeled_loss_inwg=original.total_modeled_loss_inwg + 0.1)
    bad = replace(sized, segments=(replace(sized.segments[0], sizing_result=bad_total), *sized.segments[1:]))
    result = analyze_critical_path(network, bad)
    assert any(item.code == "inconsistent_pressure_loss_total" for item in result.diagnostics)


def test_invalid_unit_and_return_network_are_explicit():
    network, sized = calculate()
    with pytest.raises(DuctNetworkCalculationError, match="Unsupported pressure unit"):
        analyze_critical_path(network, sized, pressure_unit="Pa")
    return_network, return_sized = calculate(branch_network(network_type=NetworkType.RETURN))
    result = analyze_critical_path(return_network, return_sized)
    assert result.status is PressureAnalysisStatus.UNSUPPORTED
    assert any(item.code == "return_network_unsupported" for item in result.diagnostics)
    assert result.critical_terminal_id is None


def test_explicit_return_paths_run_from_grilles_to_fan_and_select_critical_path():
    network = DuctNetwork(
        "RETURN-PRESSURE",
        NetworkType.RETURN,
        (
            DuctNode("G1", NodeType.TERMINAL),
            DuctNode("G2", NodeType.TERMINAL),
            DuctNode("J", NodeType.JUNCTION),
            DuctNode("FAN", NodeType.END),
        ),
        (
            DuctNetworkSegment("R1", "G1", "J", 10, width_in=8, height_in=8),
            DuctNetworkSegment("R2", "G2", "J", 20, width_in=8, height_in=8),
            DuctNetworkSegment("R3", "J", "FAN", 15, width_in=8, height_in=8),
        ),
        (DuctTerminal("RG1", "G1", 400, pressure_loss_inwg=0.0), DuctTerminal("RG2", "G2", 600, pressure_loss_inwg=0.0)),
        "FAN",
        sink_node_id="FAN",
    )
    _, sized = calculate(network)

    # Independent graph-sum fixture: the analyzer must sum supplied section
    # losses in physical return-flow order and count the common trunk once/path.
    section_losses = {
        "R1": (0.10, 0.01),
        "R2": (0.20, 0.03),
        "R3": (0.30, 0.04),
    }
    fixed_sizing = replace(
        sized,
        segments=tuple(
            replace(
                row,
                sizing_result=replace(
                    row.sizing_result,
                    straight_friction_loss_inwg=section_losses[row.segment_id][0],
                    fitting_loss_inwg=section_losses[row.segment_id][1],
                    total_modeled_loss_inwg=sum(section_losses[row.segment_id]),
                ),
            )
            for row in sized.segments
        ),
    )
    result = analyze_critical_path(network, fixed_sizing)

    assert result.status is PressureAnalysisStatus.COMPLETE
    assert result.network_type is NetworkType.RETURN
    paths = {path.terminal_id: path for path in result.terminal_paths}
    assert paths["RG1"].segment_ids == ("R1", "R3")
    assert paths["RG2"].segment_ids == ("R2", "R3")
    assert paths["RG1"].total_loss_inwg == pytest.approx(0.45)
    assert paths["RG2"].total_loss_inwg == pytest.approx(0.57)
    assert result.critical_terminal_id == "RG2"
    assert result.critical_path_pressure_loss_inwg == pytest.approx(0.57)


def test_orchestrator_integrates_return_critical_path_into_fan_budget():
    network = DuctNetwork(
        "RETURN-FAN",
        NetworkType.RETURN,
        (DuctNode("GRILLE", NodeType.TERMINAL), DuctNode("FAN", NodeType.END)),
        (DuctNetworkSegment("RETURN-DUCT", "GRILLE", "FAN", 20, width_in=12, height_in=12),),
        (DuctTerminal("RG1", "GRILLE", 500, pressure_loss_inwg=0.0),),
        "FAN",
        sink_node_id="FAN",
    )
    result = EngineeringOrchestrator().calculate(
        network,
        options(),
        fan_boundary=FanBoundaryInput(
            inlet_reference="fan inlet plane",
            outlet_reference="fan outlet plane",
            inlet_velocity_fpm=0,
            outlet_velocity_fpm=0,
            boundaries_defined=True,
            known_components_complete=True,
            inventory=_empty_inventory(
                "FAN-1", "fan inlet plane", "fan outlet plane",
            ),
        ),
    )

    assert result.critical_path is not None
    assert result.critical_path.status is PressureAnalysisStatus.COMPLETE
    assert result.fan_result is not None
    assert result.fan_result.return_pressure_loss_inwg == pytest.approx(
        result.critical_path.critical_path_pressure_loss_inwg
    )
    assert result.fan_result.supply_pressure_loss_inwg is None
    assert result.pressure_balancing is not None
    assert result.pressure_balancing.status.value == "COMPLETE"
    assert result.pressure_balancing.network_type is NetworkType.RETURN


def test_duplicate_result_and_mismatched_network_are_reported():
    network, sized = calculate()
    duplicate = replace(sized, segments=sized.segments + (sized.segments[0],))
    other = replace(duplicate, network_id="OTHER")
    result = analyze_critical_path(network, other)
    assert {item.code for item in result.diagnostics} >= {"duplicate_segment_result", "network_result_mismatch"}


def test_stale_result_is_rejected_when_network_geometry_changes():
    network, sized = calculate()
    changed = replace(
        network,
        segments=(replace(network.segments[0], length_ft=200), *network.segments[1:]),
    )
    result = analyze_critical_path(changed, sized)
    assert result.status is PressureAnalysisStatus.INVALID
    assert any(item.code == "network_result_stale" for item in result.diagnostics)


@pytest.mark.parametrize(
    "change",
    (
        "terminal_airflow",
        "terminal_pressure",
        "segment_width",
        "segment_height",
        "source_airflow",
        "topology",
    ),
)
def test_fingerprint_rejects_each_engineering_input_change_independently(change):
    network, sized = calculate()
    if change == "terminal_airflow":
        changed = replace(
            network,
            terminals=(replace(network.terminals[0], required_airflow_cfm=401), *network.terminals[1:]),
        )
    elif change == "terminal_pressure":
        changed = replace(
            network,
            terminals=(replace(network.terminals[0], pressure_loss_inwg=0.1), *network.terminals[1:]),
        )
    elif change == "segment_width":
        changed = replace(
            network,
            segments=(replace(network.segments[0], width_in=11), *network.segments[1:]),
        )
    elif change == "segment_height":
        changed = replace(
            network,
            segments=(replace(network.segments[0], height_in=11), *network.segments[1:]),
        )
    elif change == "source_airflow":
        changed = replace(network, source_airflow_cfm=801)
    else:
        low, high = network.segments[1:]
        changed = replace(
            network,
            segments=(network.segments[0], replace(low, end_node_id="T2N"), replace(high, end_node_id="T1N")),
        )

    result = analyze_critical_path(changed, sized)
    assert result.status is PressureAnalysisStatus.INVALID
    assert any(item.code == "network_result_stale" for item in result.diagnostics)


def test_zero_flow_terminal_has_no_sizing_and_is_not_silently_zero_loss():
    network = DuctNetwork(
        "ZERO", NetworkType.SUPPLY,
        (DuctNode("SRC", NodeType.SOURCE), DuctNode("T", NodeType.TERMINAL)),
        (DuctNetworkSegment("S1", "SRC", "T", 10, width_in=8, height_in=8),),
        (DuctTerminal("T1", "T", 0),), "SRC",
    )
    network, sized = calculate(network)
    result = analyze_critical_path(network, sized)
    assert result.status is PressureAnalysisStatus.INVALID
    assert any(item.code == "missing_segment_sizing_result" for item in result.diagnostics)


def test_topology_errors_remain_domain_errors_and_no_pressure_is_fabricated():
    network = DuctNetwork(
        "BAD", NetworkType.SUPPLY,
        (DuctNode("SRC", NodeType.SOURCE), DuctNode("T", NodeType.TERMINAL)),
        (), (DuctTerminal("T1", "T", 100),), "SRC",
    )
    with pytest.raises(DuctNetworkValidationError):
        calculate_duct_network(network, options())


def test_public_api_exports_analysis_function():
    import duct_design

    assert duct_design.analyze_critical_path is analyze_critical_path
    assert "analyze_critical_path" in duct_design.__all__


def test_explicit_zero_terminal_loss_without_provenance_is_not_complete():
    network, sized = calculate()
    zero_terminal = replace(
        network.terminals[0],
        pressure_loss_inwg=0.0,
        pressure_loss_data_source=None,
        pressure_loss_source_reference=None,
        pressure_loss_source_revision=None,
    )
    network = replace(
        network,
        terminals=(zero_terminal, *network.terminals[1:]),
    )

    result = analyze_critical_path(network, sized)

    assert not result.pressure_budget_complete
    path = next(item for item in result.terminal_paths if item.terminal_id == zero_terminal.terminal_id)
    assert path.terminal_pressure_loss_inwg == 0.0
    assert path.total_loss_inwg is not None


def test_terminal_pressure_accumulation_overflow_fails_closed():
    network = DuctNetwork(
        "OVERFLOW", NetworkType.SUPPLY,
        (DuctNode("SRC", NodeType.SOURCE), DuctNode("T", NodeType.TERMINAL)),
        (DuctNetworkSegment("S1", "SRC", "T", 30, width_in=12, height_in=12),),
        (DuctTerminal("TERM", "T", 500, pressure_loss_inwg=1e308),), "SRC",
    )
    network, sized = calculate(network)
    segment = sized.segments[0]
    overflowing_sizing = replace(
        segment.sizing_result,
        straight_friction_loss_inwg=1e308,
        fitting_loss_inwg=0.0,
        total_modeled_loss_inwg=1e308,
    )
    sized = replace(
        sized,
        segments=(replace(segment, sizing_result=overflowing_sizing),),
    )

    result = analyze_critical_path(network, sized)

    assert result.status is PressureAnalysisStatus.INVALID
    assert not result.pressure_budget_complete
    assert result.critical_path_pressure_loss_inwg is None
    assert any(item.code == "path_pressure_overflow" for item in result.diagnostics)
