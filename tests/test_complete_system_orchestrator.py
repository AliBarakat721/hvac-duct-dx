"""End-to-end EngineeringOrchestrator Supply + Return ESP composition tests."""
import pytest

from duct_design import (
    DuctDesignOptions,
    DuctNetwork,
    DuctNetworkSegment,
    DuctNode,
    DuctTerminal,
    EngineeringOrchestrator,
    EngineeringWorkflowError,
    FanBoundaryInput,
    FanBoundaryInventory,
    FanEquipmentArrangement,
    EQUIPMENT_BOUNDARY_COMPONENT_TYPES,
    NetworkType,
    NodeType,
)


def _options():
    return DuctDesignOptions(
        max_velocity_fpm=100_000,
        max_friction_inwg_100ft=10,
        min_width_in=8,
        max_width_in=24,
        min_height_in=8,
        max_height_in=24,
    )


def _supply_network(airflow=1000.0):
    return DuctNetwork(
        network_id="SYS-SUPPLY",
        network_type=NetworkType.SUPPLY,
        nodes=(
            DuctNode("SUP-SOURCE", NodeType.SOURCE),
            DuctNode("SUP-TERM", NodeType.TERMINAL),
        ),
        segments=(
            DuctNetworkSegment(
                "SUP-SEG", "SUP-SOURCE", "SUP-TERM", 30,
                width_in=12, height_in=8,
            ),
        ),
        terminals=(
            DuctTerminal(
                "SUP-DIFFUSER", "SUP-TERM", airflow,
                room_id="ROOM-1", pressure_loss_inwg=0.15,
                pressure_loss_data_source="MANUFACTURER",
                pressure_loss_source_reference="Diffuser manufacturer catalog",
                pressure_loss_source_revision="rev-1",
            ),
        ),
        source_node_id="SUP-SOURCE",
        source_airflow_cfm=airflow,
    )


def _return_network(airflow=1000.0):
    return DuctNetwork(
        network_id="SYS-RETURN",
        network_type=NetworkType.RETURN,
        nodes=(
            DuctNode("RET-GRILLE", NodeType.TERMINAL),
            DuctNode("RET-FAN", NodeType.END),
        ),
        segments=(
            DuctNetworkSegment(
                "RET-SEG", "RET-GRILLE", "RET-FAN", 25,
                width_in=12, height_in=8,
            ),
        ),
        terminals=(
            DuctTerminal(
                "RET-GRILLE-1", "RET-GRILLE", airflow,
                room_id="ROOM-1", pressure_loss_inwg=0.08,
                pressure_loss_data_source="MANUFACTURER",
                pressure_loss_source_reference="Return grille manufacturer catalog",
                pressure_loss_source_revision="rev-1",
            ),
        ),
        source_node_id="RET-FAN",
        sink_node_id="RET-FAN",
    )


def _fan_boundary():
    return FanBoundaryInput(
        fan_id="AHU-FAN-1",
        inlet_reference="AHU fan inlet plane",
        outlet_reference="AHU fan outlet plane",
        inlet_velocity_fpm=0.0,
        outlet_velocity_fpm=0.0,
        boundaries_defined=True,
        air_density_kg_m3=1.204,
        inventory=FanBoundaryInventory(
            fan_id="AHU-FAN-1",
            arrangement=FanEquipmentArrangement.DRAW_THROUGH,
            inlet_reference="AHU fan inlet plane",
            outlet_reference="AHU fan outlet plane",
            reviewed_component_types=EQUIPMENT_BOUNDARY_COMPONENT_TYPES,
            components=(),
        ),
    )


def test_orchestrator_calculates_complete_supply_return_system_budget():
    result = EngineeringOrchestrator().calculate_complete_system(
        _supply_network(),
        _return_network(),
        _options(),
        design_airflow_cfm=1000.0,
        fan_boundary=_fan_boundary(),
    )

    assert result.supply.network.network_type is NetworkType.SUPPLY
    assert result.return_network.network.network_type is NetworkType.RETURN
    assert result.supply.critical_path is not None
    assert result.return_network.critical_path is not None
    assert result.fan_result.system_type.value == "COMPLETE"
    assert result.fan_result.supply_pressure_loss_inwg == pytest.approx(
        result.supply.critical_path.critical_path_pressure_loss_inwg
    )
    assert result.fan_result.return_pressure_loss_inwg == pytest.approx(
        result.return_network.critical_path.critical_path_pressure_loss_inwg
    )
    assert result.fan_result.component_pressure_loss_inwg == pytest.approx(
        result.fan_result.supply_pressure_loss_inwg
        + result.fan_result.return_pressure_loss_inwg
    )
    assert result.fan_result.fan_total_pressure_inwg == pytest.approx(
        result.fan_result.component_pressure_loss_inwg
    )
    assert result.fan_result.status.value == "COMPLETE_MODELLED"
    assert result.input_fingerprint
    assert result.result_fingerprint


def test_orchestrator_accepts_independent_return_airflow():
    result = EngineeringOrchestrator().calculate_complete_system(
        _supply_network(),
        _return_network(950.0),
        _options(),
        design_airflow_cfm=1000.0,
        fan_boundary=_fan_boundary(),
    )
    assert result.fan_result.design_airflow_cfm == pytest.approx(1000.0)
    assert result.fan_result.return_design_airflow_cfm == pytest.approx(950.0)


def test_orchestrator_rejects_supply_airflow_that_does_not_match_selected_fan_point():
    with pytest.raises(EngineeringWorkflowError, match="Supply airflow does not reconcile"):
        EngineeringOrchestrator().calculate_complete_system(
            _supply_network(950.0),
            _return_network(),
            _options(),
            design_airflow_cfm=1000.0,
            fan_boundary=_fan_boundary(),
        )


def test_orchestrator_requires_explicit_equipment_boundary_inventory():
    boundary = FanBoundaryInput(
        fan_id="AHU-FAN-1",
        inlet_reference="AHU fan inlet plane",
        outlet_reference="AHU fan outlet plane",
        boundaries_defined=True,
    )
    with pytest.raises(EngineeringWorkflowError, match="FanBoundaryInventory"):
        EngineeringOrchestrator().calculate_complete_system(
            _supply_network(),
            _return_network(),
            _options(),
            design_airflow_cfm=1000.0,
            fan_boundary=boundary,
        )
