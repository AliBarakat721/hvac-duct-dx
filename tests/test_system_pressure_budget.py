"""System-level pressure budget adapter regression tests."""
from dataclasses import replace

import pytest

from duct_design.fan import (
    EQUIPMENT_BOUNDARY_COMPONENT_TYPES,
    FanBoundaryInventory,
    FanCalculationStatus,
    FanEquipmentArrangement,
    FanBoundaryInventoryItem,
    InventoryDisposition,
    BoundaryClassification,
    PressureComponentType,
    PressureContribution,
    PressureDataSource,
    PressureUnit,
    calculate_complete_system_pressure_budget,
)
from duct_design.network.models import NetworkType
from duct_design.network.pressure_analysis import (
    CriticalPathAnalysisResult,
    PressureAnalysisStatus,
    PressureSegmentResult,
    PressureTerminalPath,
)


def _critical_path(network_id, network_type, straight, fitting, terminal, airflow=1000.0):
    segment = PressureSegmentResult(
        segment_id="SEG-1",
        airflow_cfm=airflow,
        straight_loss_inwg=straight,
        fitting_loss_inwg=fitting,
        total_loss_inwg=straight + fitting,
    )
    terminal_path = PressureTerminalPath(
        terminal_id="TERM-1",
        node_id=f"{network_id}-NODE-1",
        segment_ids=(segment.segment_id,),
        segment_losses=(segment,),
        straight_loss_inwg=straight,
        fitting_loss_inwg=fitting,
        total_loss_inwg=straight + fitting + terminal,
        terminal_pressure_loss_inwg=terminal,
        terminal_pressure_data_source="MANUFACTURER",
        terminal_pressure_source_reference="Test diffuser catalog",
        terminal_pressure_source_revision="rev-1",
    )
    return CriticalPathAnalysisResult(
        network_id=network_id,
        network_type=network_type,
        pressure_unit="in.w.g.",
        critical_terminal_id=terminal_path.terminal_id,
        critical_path_segment_ids=(segment.segment_id,),
        critical_path_pressure_loss_inwg=straight + fitting + terminal,
        critical_path_segments=(segment,),
        terminal_paths=(terminal_path,),
        diagnostics=(),
        status=PressureAnalysisStatus.COMPLETE,
        pressure_budget_complete=True,
    )


def _calculate(supply=None, return_path=None, **overrides):
    kwargs = {
        "fan_id": "AHU-1-FAN",
        "design_airflow_cfm": 1000.0,
        "supply_airflow_cfm": 1000.0,
        "return_airflow_cfm": 1000.0,
        "fan_inlet_reference": "fan inlet plane",
        "fan_outlet_reference": "fan outlet plane",
        "air_density_kg_m3": 1.204,
        "inlet_velocity_fpm": 0.0,
        "outlet_velocity_fpm": 0.0,
        "boundaries_defined": True,
        "boundary_inventory": FanBoundaryInventory(
            fan_id="AHU-1-FAN",
            arrangement=FanEquipmentArrangement.DRAW_THROUGH,
            inlet_reference="fan inlet plane",
            outlet_reference="fan outlet plane",
            reviewed_component_types=EQUIPMENT_BOUNDARY_COMPONENT_TYPES,
            components=(),
        ),
    }
    kwargs.update(overrides)
    return calculate_complete_system_pressure_budget(
        supply or _critical_path("SUP-NET", NetworkType.SUPPLY, 0.30, 0.10, 0.05, kwargs["supply_airflow_cfm"]),
        return_path if return_path is not None else _critical_path(
            "RET-NET", NetworkType.RETURN, 0.20, 0.10, 0.04, kwargs["return_airflow_cfm"]
        ),
        **kwargs,
    )


def test_complete_system_budget_combines_supply_and_return_critical_paths_once():
    result = _calculate()

    assert result.supply_pressure_loss_inwg == pytest.approx(0.45)
    assert result.return_pressure_loss_inwg == pytest.approx(0.34)
    assert result.component_pressure_loss_inwg == pytest.approx(0.79)
    assert result.fan_total_pressure_inwg == pytest.approx(0.79)
    assert result.fan_external_static_pressure_inwg == pytest.approx(0.79)
    assert result.status is FanCalculationStatus.COMPLETE_MODELLED
    assert result.fesp_is_authoritative is False
    assert {line.network_id for line in result.lines} == {"SUP-NET", "RET-NET"}
    component_ids = [line.component_id for line in result.lines]
    assert len(component_ids) == len(set(component_ids))
    assert all(component_id.startswith(("SUP-NET:", "RET-NET:")) for component_id in component_ids)


def test_complete_system_budget_rejects_missing_return_network():
    with pytest.raises(TypeError, match="return_path must be a CriticalPathAnalysisResult"):
        _calculate(return_path="missing")


def test_complete_system_budget_rejects_incomplete_return_pressure_evidence():
    return_path = replace(
        _critical_path("RET-NET", NetworkType.RETURN, 0.2, 0.1, 0.04),
        pressure_budget_complete=False,
    )
    with pytest.raises(ValueError, match="Return critical path pressure budget is incomplete"):
        _calculate(return_path=return_path)


def test_complete_system_budget_accepts_independent_return_airflow():
    result = _calculate(return_airflow_cfm=770.0)
    assert result.design_airflow_cfm == pytest.approx(1000.0)
    assert result.return_design_airflow_cfm == pytest.approx(770.0)
    assert result.supply_pressure_loss_inwg == pytest.approx(0.45)
    assert result.return_pressure_loss_inwg == pytest.approx(0.34)
    assert result.component_pressure_loss_inwg == pytest.approx(0.79)


def test_complete_system_budget_rejects_wrong_network_types():
    wrong_return = _critical_path("RET-NET", NetworkType.SUPPLY, 0.2, 0.1, 0.04)
    with pytest.raises(ValueError, match="Return critical path must belong"):
        _calculate(return_path=wrong_return)


def test_incomplete_fan_boundary_keeps_budget_non_authoritative():
    result = _calculate(boundaries_defined=False)

    assert result.component_pressure_loss_inwg == pytest.approx(0.79)
    assert result.fan_external_static_pressure_inwg is None
    assert result.status is FanCalculationStatus.PRELIMINARY
    assert result.fesp_is_authoritative is False



def test_installed_internal_equipment_loss_is_counted_once_but_excluded_from_external_static():
    inventory = FanBoundaryInventory(
        fan_id="AHU-1-FAN",
        arrangement=FanEquipmentArrangement.DRAW_THROUGH,
        inlet_reference="fan inlet plane",
        outlet_reference="fan outlet plane",
        reviewed_component_types=EQUIPMENT_BOUNDARY_COMPONENT_TYPES,
        components=(
            FanBoundaryInventoryItem(
                component_id="AHU-FILTER-1",
                component_type=PressureComponentType.FILTER,
                disposition=InventoryDisposition.INSTALLED,
                boundary=BoundaryClassification.INTERNAL,
            ),
        ),
    )
    filter_contribution = PressureContribution(
        component_id="AHU-FILTER-1",
        component_type=PressureComponentType.FILTER,
        pressure_loss=0.10,
        pressure_unit=PressureUnit.IN_WG,
        airflow_cfm=1000.0,
        data_source=PressureDataSource.MANUFACTURER,
        boundary=BoundaryClassification.INTERNAL,
        source_reference="AHU manufacturer selection data",
        source_revision="catalog-rev-2026-01",
    )
    result = _calculate(
        boundary_inventory=inventory,
        equipment_contributions=(filter_contribution,),
    )

    assert result.supply_pressure_loss_inwg == pytest.approx(0.45)
    assert result.equipment_pressure_loss_inwg == pytest.approx(0.10)
    assert result.return_pressure_loss_inwg == pytest.approx(0.34)
    assert result.component_pressure_loss_inwg == pytest.approx(0.89)
    assert result.fan_total_pressure_inwg == pytest.approx(0.89)
    assert result.fan_external_static_pressure_inwg == pytest.approx(0.79)


def test_unreviewed_equipment_boundary_inventory_blocks_complete_budget():
    incomplete_inventory = FanBoundaryInventory(
        fan_id="AHU-1-FAN",
        arrangement=FanEquipmentArrangement.DRAW_THROUGH,
        inlet_reference="fan inlet plane",
        outlet_reference="fan outlet plane",
        reviewed_component_types=(),
        components=(),
    )
    result = _calculate(boundary_inventory=incomplete_inventory)

    assert result.status is FanCalculationStatus.INCOMPLETE
    assert result.fan_external_static_pressure_inwg is None
    assert any(item.code.startswith("fan-boundary-") for item in result.diagnostics)


def test_equipment_component_retains_its_own_declared_airflow():
    contribution = PressureContribution(
        component_id="AHU-FILTER-1",
        component_type=PressureComponentType.FILTER,
        pressure_loss=0.10,
        pressure_unit=PressureUnit.IN_WG,
        airflow_cfm=900.0,
        data_source=PressureDataSource.MANUFACTURER,
        boundary=BoundaryClassification.INTERNAL,
        source_reference="AHU manufacturer selection data",
        source_revision="catalog-rev-2026-01",
    )
    inventory = FanBoundaryInventory(
        fan_id="AHU-1-FAN",
        arrangement=FanEquipmentArrangement.DRAW_THROUGH,
        inlet_reference="fan inlet plane",
        outlet_reference="fan outlet plane",
        reviewed_component_types=EQUIPMENT_BOUNDARY_COMPONENT_TYPES,
        components=(FanBoundaryInventoryItem(
            component_id="AHU-FILTER-1",
            component_type=PressureComponentType.FILTER,
            disposition=InventoryDisposition.INSTALLED,
            boundary=BoundaryClassification.INTERNAL,
        ),),
    )
    result = _calculate(
        equipment_contributions=(contribution,),
        boundary_inventory=inventory,
    )
    assert result.equipment_pressure_loss_inwg == pytest.approx(0.10)
    assert result.supply_pressure_loss_inwg == pytest.approx(0.45)
    assert result.return_pressure_loss_inwg == pytest.approx(0.34)
    assert result.component_pressure_loss_inwg == pytest.approx(0.89)


def test_external_equipment_pressure_is_separate_and_included_once_in_external_static():
    inventory = FanBoundaryInventory(
        fan_id="AHU-1-FAN",
        arrangement=FanEquipmentArrangement.DRAW_THROUGH,
        inlet_reference="fan inlet plane",
        outlet_reference="fan outlet plane",
        reviewed_component_types=EQUIPMENT_BOUNDARY_COMPONENT_TYPES,
        components=(
            FanBoundaryInventoryItem(
                component_id="AHU-LOUVER-1",
                component_type=PressureComponentType.LOUVER,
                disposition=InventoryDisposition.INSTALLED,
                boundary=BoundaryClassification.EXTERNAL,
            ),
        ),
    )
    louver = PressureContribution(
        component_id="AHU-LOUVER-1",
        component_type=PressureComponentType.LOUVER,
        pressure_loss=0.12,
        pressure_unit=PressureUnit.IN_WG,
        airflow_cfm=1000.0,
        data_source=PressureDataSource.MANUFACTURER,
        boundary=BoundaryClassification.EXTERNAL,
        source_reference="Louver certified pressure-drop table",
        source_revision="rev-3",
    )
    result = _calculate(boundary_inventory=inventory, equipment_contributions=(louver,))
    assert result.supply_pressure_loss_inwg == pytest.approx(0.45)
    assert result.return_pressure_loss_inwg == pytest.approx(0.34)
    assert result.equipment_pressure_loss_inwg == pytest.approx(0.12)
    assert result.component_pressure_loss_inwg == pytest.approx(0.91)
    assert result.fan_total_pressure_inwg == pytest.approx(0.91)
    assert result.fan_external_static_pressure_inwg == pytest.approx(0.91)


@pytest.mark.parametrize("source", [
    PressureDataSource.MANUFACTURER,
    PressureDataSource.MEASURED,
    PressureDataSource.CALCULATED,
    PressureDataSource.USER_PROVIDED,
])
def test_terminal_pressure_provenance_kind_is_preserved(source):
    supply = _critical_path("SUP-NET", NetworkType.SUPPLY, 0.30, 0.10, 0.05)
    terminal = replace(
        supply.terminal_paths[0],
        terminal_pressure_data_source=source.value,
        terminal_pressure_source_reference=f"{source.value} evidence record",
        terminal_pressure_source_revision="evidence-rev-1",
    )
    supply = replace(supply, terminal_paths=(terminal,))
    result = _calculate(supply=supply)
    terminal_line = next(
        line for line in result.lines
        if line.component_type is PressureComponentType.TERMINAL
        and line.network_id == "SUP-NET"
    )
    assert terminal_line.data_source is source
    assert terminal_line.source_reference == f"{source.value} evidence record"
    assert terminal_line.source_revision == "evidence-rev-1"


def test_terminal_pressure_without_provenance_is_not_promoted_to_manufacturer():
    supply = _critical_path("SUP-NET", NetworkType.SUPPLY, 0.30, 0.10, 0.05)
    terminal = replace(
        supply.terminal_paths[0],
        terminal_pressure_data_source=None,
        terminal_pressure_source_reference=None,
        terminal_pressure_source_revision=None,
    )
    supply = replace(supply, terminal_paths=(terminal,))
    result = _calculate(supply=supply)

    assert result.status is FanCalculationStatus.INCOMPLETE
    assert any(
        item.code == "missing_terminal_pressure_provenance"
        for item in result.diagnostics
    )
    terminal_line = next(
        line for line in result.lines
        if line.component_type is PressureComponentType.TERMINAL
        and line.network_id == "SUP-NET"
    )
    assert terminal_line.data_source is PressureDataSource.UNKNOWN


def test_explicit_zero_terminal_loss_is_retained_with_its_source_evidence():
    supply = _critical_path("SUP-NET", NetworkType.SUPPLY, 0.30, 0.10, 0.0)
    result = _calculate(supply=supply)
    line = next(
        item for item in result.lines
        if item.component_type is PressureComponentType.TERMINAL
        and item.network_id == "SUP-NET"
    )
    assert line.pressure_loss_inwg == pytest.approx(0.0)
    assert line.data_source is PressureDataSource.MANUFACTURER
    assert line.source_reference == "Test diffuser catalog"
    assert line.source_revision == "rev-1"


def test_installed_equipment_with_unknown_source_classification_blocks_budget():
    inventory = FanBoundaryInventory(
        fan_id="AHU-1-FAN",
        arrangement=FanEquipmentArrangement.DRAW_THROUGH,
        inlet_reference="fan inlet plane",
        outlet_reference="fan outlet plane",
        reviewed_component_types=EQUIPMENT_BOUNDARY_COMPONENT_TYPES,
        components=(FanBoundaryInventoryItem(
            component_id="AHU-FILTER-UNKNOWN",
            component_type=PressureComponentType.FILTER,
            disposition=InventoryDisposition.INSTALLED,
            boundary=BoundaryClassification.INTERNAL,
        ),),
    )
    contribution = PressureContribution(
        component_id="AHU-FILTER-UNKNOWN",
        component_type=PressureComponentType.FILTER,
        pressure_loss=0.10,
        pressure_unit=PressureUnit.IN_WG,
        airflow_cfm=1000.0,
        data_source=PressureDataSource.UNKNOWN,
        boundary=BoundaryClassification.INTERNAL,
        source_reference="unclassified filter record",
        source_revision="rev-1",
    )
    result = _calculate(
        boundary_inventory=inventory,
        equipment_contributions=(contribution,),
    )
    assert result.status is FanCalculationStatus.INCOMPLETE
    assert any(
        item.code == "fan-boundary-unknown_pressure_data_source"
        for item in result.diagnostics
    )
    assert result.fan_total_pressure_inwg is None
