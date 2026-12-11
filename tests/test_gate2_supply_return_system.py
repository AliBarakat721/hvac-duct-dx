"""Gate 2 regressions for complete Supply/Return fan circuits."""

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
    FanCalculationStatus,
    FanBoundaryComponent,
    FanSystemType,
    BoundaryClassification,
    PressureComponentType,
    PressureContribution,
    PressureDataSource,
    PressureUnit,
    fan_boundary_from_mapping,
    to_primitive,
    NetworkType,
    NodeType,
    verify_complete_system_esp,
)


def _options():
    return DuctDesignOptions(
        max_velocity_fpm=100_000,
        max_friction_inwg_100ft=10,
        min_width_in=8,
        max_width_in=16,
        min_height_in=8,
        max_height_in=16,
    )


def _supply_network(airflows=(250.0, 250.0)):
    return DuctNetwork(
        "SUPPLY-1",
        NetworkType.SUPPLY,
        (
            DuctNode("AHU-S", NodeType.SOURCE),
            DuctNode("S-J", NodeType.JUNCTION),
            DuctNode("S-G1", NodeType.TERMINAL),
            DuctNode("S-G2", NodeType.TERMINAL),
        ),
        (
            DuctNetworkSegment("S-MAIN", "AHU-S", "S-J", 20),
            DuctNetworkSegment("S-B1", "S-J", "S-G1", 15),
            DuctNetworkSegment("S-B2", "S-J", "S-G2", 18),
        ),
        (
            DuctTerminal("SD-1", "S-G1", airflows[0], "ROOM-1", 0.0),
            DuctTerminal("SD-2", "S-G2", airflows[1], "ROOM-2", 0.0),
        ),
        "AHU-S",
    )


def _return_network(airflows=(250.0, 250.0), *, terminal_losses=(0.0, 0.0)):
    return DuctNetwork(
        "RETURN-1",
        NetworkType.RETURN,
        (
            DuctNode("R-G1", NodeType.TERMINAL),
            DuctNode("R-G2", NodeType.TERMINAL),
            DuctNode("R-J", NodeType.JUNCTION),
            DuctNode("AHU-R", NodeType.END),
        ),
        (
            DuctNetworkSegment("R-B1", "R-G1", "R-J", 15),
            DuctNetworkSegment("R-B2", "R-G2", "R-J", 18),
            DuctNetworkSegment("R-MAIN", "R-J", "AHU-R", 20),
        ),
        (
            DuctTerminal("RG-1", "R-G1", airflows[0], "ROOM-1", terminal_losses[0]),
            DuctTerminal("RG-2", "R-G2", airflows[1], "ROOM-2", terminal_losses[1]),
        ),
        "AHU-R",
        sink_node_id="AHU-R",
    )


def _boundary(**overrides):
    values = {
        "fan_id": "AHU-1",
        "inlet_reference": "AHU return inlet plane",
        "outlet_reference": "AHU supply outlet plane",
        "inlet_velocity_fpm": 0.0,
        "outlet_velocity_fpm": 0.0,
        "boundaries_defined": True,
        "known_components_complete": True,
    }
    values.update(overrides)
    return FanBoundaryInput(**values)


def _fitting_with_density(density):
    from duct_design.fitting.models import (
        CoefficientSource,
        CoefficientValidity,
        FittingCoefficient,
        FittingInput,
        FittingType,
        ReferenceVelocity,
    )

    fitting_type = FittingType.OTHER
    return FittingInput(
        fitting_id="FIT-DENSITY-1",
        segment_id="S-MAIN",
        fitting_type=fitting_type,
        airflow_cfm=500.0,
        air_density_kg_m3=density,
        coefficient=FittingCoefficient(
            coefficient_id="COEF-DENSITY-1",
            fitting_type=fitting_type,
            k=0.25,
            reference_velocity=ReferenceVelocity.USER_DEFINED,
            source=CoefficientSource.USER_SUPPLIED,
            source_reference="Density contract regression",
            validity=CoefficientValidity.PROVISIONAL,
        ),
        reference_velocity_fpm=900.0,
    )


def test_connected_network_calculation_rejects_fitting_fan_density_mismatch():
    with pytest.raises(EngineeringWorkflowError, match="does not match fan-boundary"):
        EngineeringOrchestrator().calculate(
            _supply_network(),
            _options(),
            fittings=(_fitting_with_density(1.18),),
            fan_boundary=_boundary(air_density_kg_m3=1.204),
        )


def test_connected_system_recalculation_cannot_bypass_fitting_fan_density_check():
    with pytest.raises(EngineeringWorkflowError, match="does not match fan-boundary"):
        EngineeringOrchestrator().calculate_system(
            (_supply_network(), _return_network()),
            _options(),
            fittings_by_network={"SUPPLY-1": (_fitting_with_density(1.18),)},
            fan_boundary=_boundary(air_density_kg_m3=1.204),
        )


def test_complete_system_combines_supply_and_return_critical_paths():
    result = EngineeringOrchestrator().calculate_system(
        (_return_network(), _supply_network()),
        _options(),
        fan_boundary=_boundary(),
    )

    assert result.supply_airflow_cfm == pytest.approx(500.0)
    assert result.return_airflow_cfm == pytest.approx(500.0)
    assert {item.network.network_type for item in result.network_results} == {
        NetworkType.SUPPLY,
        NetworkType.RETURN,
    }
    assert result.fan_result.status is FanCalculationStatus.COMPLETE_MODELLED
    assert result.fan_result.supply_pressure_loss_inwg is not None
    assert result.fan_result.return_pressure_loss_inwg is not None
    assert result.fan_result.component_pressure_loss_inwg == pytest.approx(
        result.fan_result.supply_pressure_loss_inwg
        + result.fan_result.return_pressure_loss_inwg
    )
    assert result.fan_result.fan_total_pressure_inwg == pytest.approx(
        result.fan_result.component_pressure_loss_inwg
    )
    assert result.fan_result.fesp_is_authoritative is False


def test_return_multiple_grilles_use_the_governing_branch_and_shared_trunk():
    result = EngineeringOrchestrator().calculate_system(
        (_supply_network(), _return_network((200.0, 300.0))),
        _options(),
        fan_boundary=_boundary(),
    )
    return_result = next(
        item for item in result.network_results
        if item.network.network_type is NetworkType.RETURN
    )

    assert return_result.critical_path is not None
    assert return_result.critical_path.critical_terminal_id == "RG-2"
    assert return_result.critical_path.critical_path_segment_ids == (
        "R-B2",
        "R-MAIN",
    )
    assert result.fan_result.return_pressure_loss_inwg == pytest.approx(
        return_result.critical_path.critical_path_pressure_loss_inwg
    )
    assert result.return_airflow_cfm == pytest.approx(500.0)


def test_supply_return_airflow_mismatch_blocks_complete_fan_result():
    result = EngineeringOrchestrator().calculate_system(
        (_supply_network(), _return_network((200.0, 200.0))),
        _options(),
        fan_boundary=_boundary(),
    )

    assert result.supply_airflow_cfm == pytest.approx(500.0)
    assert result.return_airflow_cfm == pytest.approx(400.0)
    assert result.fan_result.status is FanCalculationStatus.INCOMPLETE
    assert any(
        item.code == "path_airflow_mismatch"
        for item in result.fan_result.diagnostics
    )
    assert result.fan_result.fan_total_pressure_inwg is None


def test_missing_return_terminal_pressure_keeps_complete_esp_unverified():
    result = EngineeringOrchestrator().calculate_system(
        (
            _supply_network(),
            _return_network(terminal_losses=(0.0, None)),
        ),
        _options(),
        fan_boundary=_boundary(),
    )

    assert result.fan_result.status is FanCalculationStatus.PRELIMINARY
    assert result.fan_result.fan_total_pressure_inwg is None
    assert result.fan_result.fan_external_static_pressure_inwg is None
    assert any(
        item.code == "incomplete_terminal_pressure_budget"
        for item in result.fan_result.diagnostics
    )


def test_complete_circuit_requires_both_supply_and_return_networks():
    with pytest.raises(EngineeringWorkflowError, match="at least one SUPPLY and one RETURN"):
        EngineeringOrchestrator().calculate_system(
            (_supply_network(),),
            _options(),
            fan_boundary=_boundary(),
        )


def test_system_fingerprints_are_stable_when_network_input_order_changes():
    forward = EngineeringOrchestrator().calculate_system(
        (_supply_network(), _return_network()),
        _options(),
        fan_boundary=_boundary(),
    )
    reverse = EngineeringOrchestrator().calculate_system(
        (_return_network(), _supply_network()),
        _options(),
        fan_boundary=_boundary(),
    )

    assert forward.input_fingerprint == reverse.input_fingerprint
    assert forward.result_fingerprint == reverse.result_fingerprint


def test_complete_system_esp_passes_only_with_verified_operating_point_evidence():
    result = EngineeringOrchestrator().calculate_system(
        (_supply_network(), _return_network()),
        _options(),
        fan_boundary=_boundary(),
    )
    required = result.fan_result.fan_external_static_pressure_inwg
    assert required is not None
    verification = verify_complete_system_esp(
        {
            "available_esp_inwg": required + 0.25,
            "available_esp_provenance": {
                "status": "VERIFIED_CATALOG_OPERATING_POINT",
                "value_inwg": required + 0.25,
                "airflow_cfm": 500.0,
            },
        },
        result.fan_result,
    )

    assert verification.status.value == "pass"
    assert verification.critical_path_pressure_inwg == pytest.approx(required)
    assert verification.margin_inwg == pytest.approx(0.25)
    assert "Supply plus Return" in verification.scope_note


def test_complete_system_esp_fails_when_external_circuit_exceeds_available_esp():
    result = EngineeringOrchestrator().calculate_system(
        (_supply_network(), _return_network()),
        _options(),
        fan_boundary=_boundary(),
    )
    required = result.fan_result.fan_external_static_pressure_inwg
    assert required is not None
    verification = verify_complete_system_esp(
        {
            "available_esp_inwg": 0.00001,
            "available_esp_provenance": {
                "status": "VERIFIED_CATALOG_OPERATING_POINT",
                "value_inwg": 0.00001,
                "airflow_cfm": 500.0,
            },
        },
        result.fan_result,
    )

    assert verification.status.value == "fail"
    assert verification.margin_inwg < 0


def test_complete_system_esp_requires_operating_point_airflow_match():
    result = EngineeringOrchestrator().calculate_system(
        (_supply_network(), _return_network()),
        _options(),
        fan_boundary=_boundary(),
    )
    verification = verify_complete_system_esp(
        {
            "available_esp_inwg": 2.0,
            "available_esp_provenance": {
                "status": "VERIFIED_CATALOG_OPERATING_POINT",
                "value_inwg": 2.0,
                "airflow_cfm": 450.0,
            },
        },
        result.fan_result,
    )

    assert verification.status.value == "unverified"
    assert verification.margin_inwg is None


def test_complete_system_esp_can_screen_external_static_when_only_velocity_is_missing():
    result = EngineeringOrchestrator().calculate_system(
        (_supply_network(), _return_network()),
        _options(),
        fan_boundary=_boundary(inlet_velocity_fpm=None),
    )
    assert result.fan_result.fan_total_pressure_inwg is None
    assert result.fan_result.fan_external_static_pressure_inwg is not None
    verification = verify_complete_system_esp(
        {
            "available_esp_inwg": 10.0,
            "available_esp_provenance": {
                "status": "VERIFIED_CATALOG_OPERATING_POINT",
                "value_inwg": 10.0,
                "airflow_cfm": 500.0,
            },
        },
        result.fan_result,
    )

    assert verification.status.value == "pass"


def test_complete_system_esp_is_unverified_when_known_components_are_not_confirmed():
    result = EngineeringOrchestrator().calculate_system(
        (_supply_network(), _return_network()),
        _options(),
        fan_boundary=_boundary(known_components_complete=False),
    )
    verification = verify_complete_system_esp(
        {
            "available_esp_inwg": 10.0,
            "available_esp_provenance": {
                "status": "VERIFIED_CATALOG_OPERATING_POINT",
                "value_inwg": 10.0,
                "airflow_cfm": 500.0,
            },
        },
        result.fan_result,
    )

    assert verification.status.value == "unverified"
    assert any("not been confirmed complete" in reason for reason in verification.reasons)



def _boundary_component(component_id, side, loss, airflow=500.0, boundary=BoundaryClassification.EXTERNAL):
    return FanBoundaryComponent(
        system_type=side,
        contribution=PressureContribution(
            component_id=component_id,
            component_type=PressureComponentType.FILTER,
            pressure_loss=loss,
            pressure_unit=PressureUnit.IN_WG,
            airflow_cfm=airflow,
            data_source=PressureDataSource.MANUFACTURER,
            boundary=boundary,
        ),
    )


def test_explicit_supply_and_return_boundary_components_are_counted_once_per_side():
    boundary = _boundary(
        boundary_components=(
            _boundary_component("SUP-FILTER", FanSystemType.SUPPLY, 0.20),
            _boundary_component(
                "RET-FILTER", FanSystemType.RETURN, 0.30,
                boundary=BoundaryClassification.INTERNAL,
            ),
        )
    )
    result = EngineeringOrchestrator().calculate_system(
        (_supply_network(), _return_network()),
        _options(),
        fan_boundary=boundary,
    )

    supply_network_result = next(
        item for item in result.network_results
        if item.network.network_type is NetworkType.SUPPLY
    )
    return_network_result = next(
        item for item in result.network_results
        if item.network.network_type is NetworkType.RETURN
    )
    assert result.fan_result.supply_pressure_loss_inwg == pytest.approx(
        supply_network_result.critical_path.critical_path_pressure_loss_inwg + 0.20
    )
    assert result.fan_result.return_pressure_loss_inwg == pytest.approx(
        return_network_result.critical_path.critical_path_pressure_loss_inwg + 0.30
    )
    assert result.fan_result.fan_external_static_pressure_inwg == pytest.approx(
        supply_network_result.critical_path.critical_path_pressure_loss_inwg + 0.20
        + return_network_result.critical_path.critical_path_pressure_loss_inwg
    )
    assert {line.component_id for line in result.fan_result.lines} >= {
        "SUP-FILTER", "RET-FILTER"
    }


def test_boundary_component_airflow_mismatch_blocks_pressure_result():
    boundary = _boundary(
        boundary_components=(
            _boundary_component("SUP-FILTER", FanSystemType.SUPPLY, 0.20, airflow=400.0),
        )
    )
    result = EngineeringOrchestrator().calculate_system(
        (_supply_network(), _return_network()),
        _options(),
        fan_boundary=boundary,
    )

    assert result.fan_result.status is FanCalculationStatus.INCOMPLETE
    assert result.fan_result.fan_total_pressure_inwg is None
    assert any(
        item.code == "boundary_component_airflow_mismatch"
        for item in result.fan_result.diagnostics
    )


def test_boundary_component_ids_must_not_collide_with_network_component_ids():
    # The segment ID is intentionally reused as a boundary component ID.
    boundary = _boundary(
        boundary_components=(
            _boundary_component("SUPPLY-1:S-MAIN:straight", FanSystemType.SUPPLY, 0.20),
        )
    )
    result = EngineeringOrchestrator().calculate_system(
        (_supply_network(), _return_network()),
        _options(),
        fan_boundary=boundary,
    )

    assert result.fan_result.status is FanCalculationStatus.INCOMPLETE
    assert any(
        item.code == "duplicate_boundary_component_id"
        for item in result.fan_result.diagnostics
    )


def test_typed_fan_boundary_components_round_trip_through_json_mapping():
    original = _boundary(
        boundary_components=(
            _boundary_component("SUP-FILTER", FanSystemType.SUPPLY, 0.2),
            _boundary_component("RET-COIL", FanSystemType.RETURN, 0.3),
        )
    )

    restored = fan_boundary_from_mapping(to_primitive(original))

    assert restored == original
