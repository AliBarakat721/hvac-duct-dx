"""Regression tests for critical-path fan pressure aggregation."""

import pytest

from duct_design.fan import (
    BoundaryClassification,
    FanPressureInput,
    FanPressurePath,
    FanSystemType,
    PressureComponentType,
    PressureContribution,
    PressureDataSource,
    PressureUnit,
    calculate_fan_pressure,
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
        )
    )

    assert result.status.value == "INCOMPLETE"
    assert any(
        diagnostic.code == "invalid_design_airflow"
        for diagnostic in result.diagnostics
    )
