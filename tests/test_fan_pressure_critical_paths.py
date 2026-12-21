"""Regression tests for critical-path fan pressure aggregation."""

import pytest

from duct_design.network.models import NetworkType
from duct_design.network.pressure_analysis import (
    CriticalPathAnalysisResult,
    PressureAnalysisStatus,
    PressureSegmentResult,
    PressureTerminalPath,
)

from duct_design.fan import (
    BoundaryClassification,
    EQUIPMENT_BOUNDARY_COMPONENT_TYPES,
    FanBoundaryInventory,
    FanBoundaryInventoryItem,
    FanEquipmentArrangement,
    InventoryDisposition,
    FanPressureInput,
    FanPressurePath,
    FanSystemType,
    PressureComponentType,
    PressureContribution,
    PressureDataSource,
    PressureUnit,
    calculate_fan_pressure,
    pressure_path_from_critical_path,
)


def _path(path_id, system_type, loss, *, airflow=400.0, external=True):
    contribution = PressureContribution(
        component_id=f"{path_id}-loss",
        component_type=PressureComponentType.DUCT_FRICTION,
        pressure_loss=loss,
        pressure_unit=PressureUnit.IN_WG,
        airflow_cfm=airflow,
        data_source=PressureDataSource.CALCULATED,
        boundary=(
            BoundaryClassification.EXTERNAL
            if external
            else BoundaryClassification.INTERNAL
        ),
        network_id="N1",
        segment_id=f"{path_id}-segment",
    )
    return FanPressurePath(
        path_id=path_id,
        system_type=system_type,
        network_id="N1",
        design_airflow_cfm=airflow,
        contributions=(contribution,),
    )


def _input(paths, system_type=FanSystemType.SUPPLY):
    inventory = FanBoundaryInventory(
        fan_id="FAN-1",
        arrangement=FanEquipmentArrangement.DRAW_THROUGH,
        inlet_reference="fan inlet plane",
        outlet_reference="fan outlet plane",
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
    return FanPressureInput(
        fan_id="FAN-1",
        system_type=system_type,
        design_airflow_cfm=1000.0,
        paths=tuple(paths),
        fan_inlet_reference="fan inlet plane",
        fan_outlet_reference="fan outlet plane",
        inlet_velocity_fpm=0.0,
        outlet_velocity_fpm=0.0,
        boundaries_defined=True,
        known_components_complete=True,
        boundary_inventory=inventory,
    )


def test_parallel_supply_paths_use_highest_loss_not_sum():
    result = calculate_fan_pressure(_input((
        _path("PATH-A", FanSystemType.SUPPLY, 0.80, airflow=600),
        _path("PATH-B", FanSystemType.SUPPLY, 0.35, airflow=400),
    )))

    assert result.supply_pressure_loss_inwg == pytest.approx(0.80)
    assert result.component_pressure_loss_inwg == pytest.approx(0.80)
    assert result.fan_total_pressure_inwg == pytest.approx(0.80)
    assert result.fan_external_static_pressure_inwg == pytest.approx(0.80)
    assert len(result.lines) == 2


def test_adding_a_lower_loss_parallel_branch_does_not_increase_fan_pressure():
    two_paths = calculate_fan_pressure(_input((
        _path("PATH-A", FanSystemType.SUPPLY, 0.80, airflow=600),
        _path("PATH-B", FanSystemType.SUPPLY, 0.35, airflow=400),
    )))
    three_paths = calculate_fan_pressure(_input((
        _path("PATH-A", FanSystemType.SUPPLY, 0.80, airflow=500),
        _path("PATH-B", FanSystemType.SUPPLY, 0.35, airflow=300),
        _path("PATH-C", FanSystemType.SUPPLY, 0.20, airflow=200),
    )))

    assert three_paths.supply_pressure_loss_inwg == pytest.approx(
        two_paths.supply_pressure_loss_inwg
    )
    assert three_paths.fan_total_pressure_inwg == pytest.approx(
        two_paths.fan_total_pressure_inwg
    )


def test_new_highest_loss_branch_becomes_the_critical_path():
    result = calculate_fan_pressure(_input((
        _path("PATH-A", FanSystemType.SUPPLY, 0.80, airflow=500),
        _path("PATH-B", FanSystemType.SUPPLY, 1.10, airflow=300),
        _path("PATH-C", FanSystemType.SUPPLY, 0.20, airflow=200),
    )))

    assert result.supply_pressure_loss_inwg == pytest.approx(1.10)
    assert result.component_pressure_loss_inwg == pytest.approx(1.10)
    assert result.fan_total_pressure_inwg == pytest.approx(1.10)


def test_parallel_supply_and_return_paths_select_one_critical_path_each():
    result = calculate_fan_pressure(_input((
        _path("SUPPLY-A", FanSystemType.SUPPLY, 0.80, airflow=600),
        _path("SUPPLY-B", FanSystemType.SUPPLY, 0.35, airflow=400),
        _path("RETURN-A", FanSystemType.RETURN, 0.25, airflow=550),
        _path("RETURN-B", FanSystemType.RETURN, 0.50, airflow=450),
    ), system_type=FanSystemType.COMPLETE))

    assert result.supply_pressure_loss_inwg == pytest.approx(0.80)
    assert result.return_pressure_loss_inwg == pytest.approx(0.50)
    assert result.component_pressure_loss_inwg == pytest.approx(1.30)
    assert result.fan_total_pressure_inwg == pytest.approx(1.30)
    assert result.fan_external_static_pressure_inwg == pytest.approx(1.30)


def test_external_static_uses_its_own_critical_external_path():
    result = calculate_fan_pressure(_input((
        _path("CRITICAL", FanSystemType.SUPPLY, 1.00, airflow=500, external=False),
        _path("NONCRITICAL", FanSystemType.SUPPLY, 0.90, airflow=500, external=True),
    )))

    # Total pressure is governed by the 1.00 path; external static is governed
    # independently by the 0.90 external-only path.
    assert result.supply_pressure_loss_inwg == pytest.approx(1.00)
    assert result.component_pressure_loss_inwg == pytest.approx(1.00)
    assert result.fan_external_static_pressure_inwg == pytest.approx(0.90)


def test_critical_path_tie_break_is_independent_of_input_order():
    paths = (
        _path("PATH-Z", FanSystemType.SUPPLY, 0.75, airflow=500),
        _path("PATH-A", FanSystemType.SUPPLY, 0.75, airflow=500),
    )
    forward = calculate_fan_pressure(_input(paths))
    reverse = calculate_fan_pressure(_input(tuple(reversed(paths))))

    assert forward.supply_pressure_loss_inwg == pytest.approx(0.75)
    assert reverse.supply_pressure_loss_inwg == pytest.approx(0.75)
    assert forward.component_pressure_loss_inwg == pytest.approx(
        reverse.component_pressure_loss_inwg
    )

def test_parallel_path_airflows_must_sum_to_fan_design_airflow():
    result = calculate_fan_pressure(_input((
        _path("PATH-A", FanSystemType.SUPPLY, 0.80, airflow=600),
        _path("PATH-B", FanSystemType.SUPPLY, 0.35, airflow=350),
    )))

    assert result.status.value == "INCOMPLETE"
    assert any(
        diagnostic.code == "path_airflow_mismatch"
        for diagnostic in result.diagnostics
    )


def test_invalid_fan_design_airflow_returns_incomplete_without_raising():
    result = calculate_fan_pressure(
        FanPressureInput(
            fan_id="FAN-1",
            system_type=FanSystemType.SUPPLY,
            design_airflow_cfm=None,
            paths=(_path("PATH-A", FanSystemType.SUPPLY, 0.8, airflow=500),),
            fan_inlet_reference="fan inlet plane",
            fan_outlet_reference="fan outlet plane",
            inlet_velocity_fpm=0.0,
            outlet_velocity_fpm=0.0,
            boundaries_defined=True,
            known_components_complete=True,
            boundary_inventory=_input(
                (_path("VALIDATION", FanSystemType.SUPPLY, 0.8, airflow=500),)
            ).boundary_inventory,
        )
    )

    assert result.status.value == "INCOMPLETE"
    assert any(
        diagnostic.code == "invalid_design_airflow"
        for diagnostic in result.diagnostics
    )

@pytest.mark.parametrize(
    ("network_type", "segment_order"),
    [
        ("SUPPLY", ("upstream", "terminal")),
        ("RETURN", ("terminal", "upstream")),
    ],
)
def test_terminal_pressure_contribution_uses_terminal_branch_airflow(
    network_type, segment_order
):
    terminal_segment = PressureSegmentResult(
        "terminal", 350.0, 0.1, 0.0, 0.1
    )
    upstream_segment = PressureSegmentResult(
        "upstream", 1000.0, 0.2, 0.0, 0.2
    )
    segment_by_name = {
        "terminal": terminal_segment,
        "upstream": upstream_segment,
    }
    ordered_segments = tuple(segment_by_name[name] for name in segment_order)
    analysis = CriticalPathAnalysisResult(
        network_id="N1",
        network_type=NetworkType(network_type),
        pressure_unit="in.w.g.",
        critical_terminal_id="T1",
        critical_path_segment_ids=tuple(item.segment_id for item in ordered_segments),
        critical_path_pressure_loss_inwg=0.3,
        critical_path_segments=ordered_segments,
        terminal_paths=(
            PressureTerminalPath(
                terminal_id="T1",
                node_id="T1-NODE",
                segment_ids=tuple(item.segment_id for item in ordered_segments),
                segment_losses=ordered_segments,
                straight_loss_inwg=0.3,
                fitting_loss_inwg=0.0,
                total_loss_inwg=0.3,
                terminal_pressure_loss_inwg=0.15,
                terminal_pressure_data_source="MANUFACTURER",
                terminal_pressure_source_reference="Test diffuser catalog",
                terminal_pressure_source_revision="rev-1",
            ),
        ),
        diagnostics=(),
        status=PressureAnalysisStatus.COMPLETE,
        pressure_budget_complete=True,
    )

    path = pressure_path_from_critical_path(analysis, airflow_cfm=1000.0)
    terminal = next(
        item for item in path.contributions
        if item.component_type is PressureComponentType.TERMINAL
    )

    assert path.design_airflow_cfm == pytest.approx(1000.0)
    assert terminal.airflow_cfm == pytest.approx(350.0)


def test_missing_terminal_provenance_is_never_inferred_as_manufacturer():
    analysis = CriticalPathAnalysisResult(
        network_id="N-UNKNOWN",
        network_type=NetworkType.SUPPLY,
        pressure_unit="in.w.g.",
        critical_terminal_id="T-UNKNOWN",
        critical_path_segment_ids=("S-1",),
        critical_path_pressure_loss_inwg=0.25,
        critical_path_segments=(PressureSegmentResult("S-1", 500.0, 0.25, 0.0, 0.25),),
        terminal_paths=(PressureTerminalPath(
            terminal_id="T-UNKNOWN",
            node_id="T-NODE",
            segment_ids=("S-1",),
            segment_losses=(PressureSegmentResult("S-1", 500.0, 0.25, 0.0, 0.25),),
            straight_loss_inwg=0.25,
            fitting_loss_inwg=0.0,
            total_loss_inwg=0.30,
            terminal_pressure_loss_inwg=0.05,
        ),),
        diagnostics=(),
        status=PressureAnalysisStatus.COMPLETE,
        pressure_budget_complete=True,
    )
    path = pressure_path_from_critical_path(analysis, airflow_cfm=500.0)
    terminal = next(item for item in path.contributions if item.component_type is PressureComponentType.TERMINAL)
    assert terminal.data_source is PressureDataSource.UNKNOWN
    assert terminal.source_reference is None
