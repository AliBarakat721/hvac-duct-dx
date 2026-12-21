import math
from dataclasses import replace

import pytest

from duct_design import (
    BoundaryClassification,
    DuctDesignOptions,
    EngineeringOrchestrator,
    FanBoundaryInput,
    DuctNetwork,
    DuctNetworkSegment,
    DuctNode,
    DuctTerminal,
    FanCalculationStatus,
    FanPressureCalculationError,
    FanPressureInput,
    FanPressurePath,
    FanSystemType,
    NetworkType,
    NodeType,
    PressureComponentType,
    PressureContribution,
    PressureSegmentResult,
    PressureTerminalPath,
    CriticalPathAnalysisResult,
    PressureAnalysisStatus,
    pressure_paths_from_terminal_analysis,
    PressureDataSource,
    PressureUnit,
    analyze_critical_path,
    calculate_duct_network,
    calculate_fan_pressure,
    pressure_path_from_critical_path,
    pressure_to_inwg,
    velocity_pressure_inwg,
)


def component(component_id, loss, unit=PressureUnit.IN_WG, *, kind=PressureComponentType.EQUIPMENT, boundary=BoundaryClassification.EXTERNAL, source=PressureDataSource.MANUFACTURER, airflow=1000):
    return PressureContribution(component_id, kind, loss, unit, airflow, source, boundary)


def path(path_id, system_type, *components, airflow=1000, room_id=None, system_id=None, fan_id=None):
    return FanPressurePath(
        path_id, system_type, "SYS", airflow, tuple(components), True,
        project_room_id=room_id, system_id=system_id, fan_id=fan_id,
    )


def fan_input(system_type, paths, **kwargs):
    return FanPressureInput(
        fan_id="FAN-1",
        system_type=system_type,
        design_airflow_cfm=1000,
        paths=tuple(paths),
        fan_inlet_reference=kwargs.pop("fan_inlet_reference", "fan inlet plane"),
        fan_outlet_reference=kwargs.pop("fan_outlet_reference", "fan outlet plane"),
        boundaries_defined=kwargs.pop("boundaries_defined", True),
        known_components_complete=kwargs.pop("known_components_complete", True),
        supply_design_airflow_cfm=kwargs.pop("supply_design_airflow_cfm", 1000),
        return_design_airflow_cfm=kwargs.pop("return_design_airflow_cfm", 1000),
        system_id=kwargs.pop("system_id", "SYS"),
        inlet_velocity_fpm=kwargs.pop("inlet_velocity_fpm", 0.0),
        outlet_velocity_fpm=kwargs.pop("outlet_velocity_fpm", 0.0),
        **kwargs,
    )


def test_pressure_unit_conversions_and_velocity_pressure():
    assert pressure_to_inwg(249.08891, PressureUnit.PA) == pytest.approx(1.0)
    assert pressure_to_inwg(1, PressureUnit.KPA) == pytest.approx(1000 / 249.08891)
    assert velocity_pressure_inwg(1.204, 1000) == pytest.approx(0.06237, rel=0.01)


def test_simple_supply_budget_separates_external_and_internal_losses():
    supply = path(
        "SUPPLY-CRITICAL", FanSystemType.SUPPLY,
        component("FILTER", 0.20, kind=PressureComponentType.FILTER, boundary=BoundaryClassification.INTERNAL),
        component("DUCT", 100, PressureUnit.PA, kind=PressureComponentType.DUCT_FRICTION),
        component("COIL", 0.30, kind=PressureComponentType.COOLING_COIL, boundary=BoundaryClassification.INTERNAL),
    )
    result = calculate_fan_pressure(fan_input(FanSystemType.SUPPLY, [supply], inlet_velocity_fpm=500, outlet_velocity_fpm=800))
    expected_components = 0.20 + 100 / 249.08891 + 0.30
    assert result.component_pressure_loss_inwg == pytest.approx(expected_components)
    assert result.supply_pressure_loss_inwg == pytest.approx(expected_components)
    assert result.fan_external_static_pressure_inwg == pytest.approx(100 / 249.08891)
    assert result.fan_total_pressure_inwg == pytest.approx(expected_components + result.outlet_velocity_pressure_inwg - result.inlet_velocity_pressure_inwg)
    assert result.fesp_is_authoritative is False
    assert result.status is FanCalculationStatus.COMPLETE_MODELLED


def test_missing_boundaries_produces_preliminary_budget_not_false_fesp():
    result = calculate_fan_pressure(fan_input(
        FanSystemType.SUPPLY,
        [path("S", FanSystemType.SUPPLY, component("D", 0.5))],
        boundaries_defined=False,
    ))
    assert result.component_pressure_loss_inwg == pytest.approx(0.5)
    assert result.fan_total_pressure_inwg == pytest.approx(0.5)
    assert result.fan_external_static_pressure_inwg is None
    assert result.status is FanCalculationStatus.PRELIMINARY
    assert any(item.code == "undefined_fan_boundaries" for item in result.diagnostics)


def test_complete_supply_return_circuit_sums_paths_but_not_unrelated_paths():
    result = calculate_fan_pressure(fan_input(
        FanSystemType.COMPLETE,
        [
            path("SUP", FanSystemType.SUPPLY, component("S-DUCT", 0.7), room_id="ROOM-1", system_id="SYS", fan_id="FAN-1"),
            path("RET", FanSystemType.RETURN, component("R-DUCT", 0.4), room_id="ROOM-1", system_id="SYS", fan_id="FAN-1"),
        ],
    ))
    assert result.supply_pressure_loss_inwg == pytest.approx(0.7)
    assert result.return_pressure_loss_inwg == pytest.approx(0.4)
    assert result.component_pressure_loss_inwg == pytest.approx(1.1)
    assert result.fan_total_pressure_inwg == pytest.approx(1.1)




def test_all_terminal_path_adapter_preserves_shared_segments_flow_and_zero_terminal_loss():
    shared = PressureSegmentResult(
        segment_id="SHARED", airflow_cfm=1000,
        straight_loss_inwg=0.05, fitting_loss_inwg=0.0, total_loss_inwg=0.05,
    )
    branch_a = PressureSegmentResult(
        segment_id="BRANCH-A", airflow_cfm=500,
        straight_loss_inwg=0.20, fitting_loss_inwg=0.0, total_loss_inwg=0.20,
    )
    branch_b = PressureSegmentResult(
        segment_id="BRANCH-B", airflow_cfm=500,
        straight_loss_inwg=0.30, fitting_loss_inwg=0.0, total_loss_inwg=0.30,
    )
    analysis = CriticalPathAnalysisResult(
        network_id="N-SUP", network_type=NetworkType.SUPPLY,
        pressure_unit="in.w.g.", critical_terminal_id="TA",
        critical_path_segment_ids=("SHARED", "BRANCH-A"),
        critical_path_pressure_loss_inwg=0.25,
        critical_path_segments=(shared, branch_a),
        terminal_paths=(
            PressureTerminalPath(
                "TA", "NODE-A", ("SHARED", "BRANCH-A"), (shared, branch_a),
                0.25, 0.0, 0.25, 0.0, 0.0,
            ),
            PressureTerminalPath(
                "TB", "NODE-B", ("SHARED", "BRANCH-B"), (shared, branch_b),
                0.35, 0.0, 0.35, 0.0, 0.0,
            ),
        ),
        diagnostics=(), status=PressureAnalysisStatus.COMPLETE,
        pressure_budget_complete=True,
    )
    paths = pressure_paths_from_terminal_analysis(
        analysis,
        canonical_room_by_terminal={"TA": "ROOM-A", "TB": "ROOM-B"},
        system_id="SYS", fan_id="FAN-1",
    )
    assert len(paths) == 2
    assert {item.project_room_id for item in paths} == {"ROOM-A", "ROOM-B"}
    assert all(item.system_id == "SYS" and item.fan_id == "FAN-1" for item in paths)
    assert [item.design_airflow_cfm for item in paths] == [500, 500]
    assert all(item.pressure_budget_complete for item in paths)
    assert all(any(
        contribution.component_type is PressureComponentType.TERMINAL
        and contribution.pressure_loss == 0.0
        for contribution in item.contributions
    ) for item in paths)
    assert all(any(
        contribution.segment_id == "SHARED"
        for contribution in item.contributions
    ) for item in paths)


def test_all_terminal_path_adapter_does_not_infer_missing_room_mapping():
    segment = PressureSegmentResult("S", 500, 0.2, 0.0, 0.2)
    analysis = CriticalPathAnalysisResult(
        "N", NetworkType.SUPPLY, "in.w.g.", "T", ("S",), 0.2,
        (segment,),
        (PressureTerminalPath("T", "NODE", ("S",), (segment,), 0.2, 0.0, 0.2, 0.0),),
        (), PressureAnalysisStatus.COMPLETE, True,
    )
    paths = pressure_paths_from_terminal_analysis(
        analysis, canonical_room_by_terminal={}, system_id="SYS", fan_id="FAN-1",
    )
    assert paths[0].project_room_id is None
    assert paths[0].pressure_budget_complete is True



def test_orchestrator_exposes_complete_supply_return_system_workflow():
    def analysis(network_id, side, segment_id, loss, terminal_id):
        segment = PressureSegmentResult(segment_id, 1000, loss, 0.0, loss)
        terminal = PressureTerminalPath(
            terminal_id, f"NODE-{terminal_id}", (segment_id,), (segment,),
            loss, 0.0, loss, 0.1, 0.0,
        )
        return CriticalPathAnalysisResult(
            network_id, side, "in.w.g.", terminal_id, (segment_id,),
            loss + 0.1, (segment,), (terminal,), (),
            PressureAnalysisStatus.COMPLETE, True,
        )

    supply = analysis("SUP-NET", NetworkType.SUPPLY, "SUP-SEG", 0.2, "SUP-T")
    returns = analysis("RET-NET", NetworkType.RETURN, "RET-SEG", 0.4, "RET-T")
    result = EngineeringOrchestrator().calculate_complete_fan_pressure(
        supply, returns,
        canonical_supply_room_by_terminal={"SUP-T": "PROJECT-ROOM-1"},
        canonical_return_room_by_terminal={"RET-T": "PROJECT-ROOM-1"},
        system_id="SYS-1",
        supply_design_airflow_cfm=1000,
        return_design_airflow_cfm=1000,
        fan_boundary=FanBoundaryInput(
            fan_id="FAN-1", inlet_reference="fan inlet",
            outlet_reference="fan outlet", inlet_velocity_fpm=0,
            outlet_velocity_fpm=0, boundaries_defined=True,
            known_components_complete=True,
        ),
    )
    assert result.status is FanCalculationStatus.COMPLETE_MODELLED
    assert result.supply_pressure_loss_inwg == pytest.approx(0.3)
    assert result.return_pressure_loss_inwg == pytest.approx(0.5)
    assert result.component_pressure_loss_inwg == pytest.approx(0.8)



def test_orchestrator_resolves_canonical_room_from_project_relationship_registry():
    from integration.project_relationships import (
        AirTerminalKind, ProjectRelationship, ProjectRelationshipRegistry,
        RelationshipSource, RelationshipType,
    )

    def make_analysis(network_id, side, terminal_id, node_id, segment_id):
        segment = PressureSegmentResult(segment_id, 1000, 0.2, 0.0, 0.2)
        terminal = PressureTerminalPath(
            terminal_id, node_id, (segment_id,), (segment,), 0.2, 0.0, 0.2, 0.1,
        )
        return CriticalPathAnalysisResult(
            network_id, side, "in.w.g.", terminal_id, (segment_id,),
            0.3, (segment,), (terminal,), (), PressureAnalysisStatus.COMPLETE, True,
        )

    relationships = []
    for terminal_id, network_id, node_id, air_terminal_id, kind in (
        ("SUP-T", "SUP-NET", "SUP-NODE", "DIFFUSER-1", AirTerminalKind.DIFFUSER),
        ("RET-T", "RET-NET", "RET-NODE", "GRILLE-1", AirTerminalKind.RETURN_GRILLE),
    ):
        relationships.extend((
            ProjectRelationship.create(
                RelationshipType.ROOM_TERMINAL,
                source=RelationshipSource.AUTOMATIC,
                room_id="PROJECT-ROOM-1", system_id="SYS-1",
                terminal_id=terminal_id, air_terminal_id=air_terminal_id,
                air_terminal_kind=kind,
            ),
            ProjectRelationship.create(
                RelationshipType.TERMINAL_NETWORK,
                source=RelationshipSource.AUTOMATIC,
                terminal_id=terminal_id, network_id=network_id, node_id=node_id,
                system_id="SYS-1",
            ),
        ))
        if not any(
            rel.relationship_type is RelationshipType.ROOM_NETWORK
            and rel.network_id == network_id for rel in relationships
        ):
            relationships.append(ProjectRelationship.create(
                RelationshipType.ROOM_NETWORK,
                source=RelationshipSource.AUTOMATIC,
                room_id="PROJECT-ROOM-1", network_id=network_id, system_id="SYS-1",
            ))
    registry = ProjectRelationshipRegistry(relationships)
    result = EngineeringOrchestrator().calculate_complete_fan_pressure_from_project_registry(
        make_analysis("SUP-NET", NetworkType.SUPPLY, "SUP-T", "SUP-NODE", "SUP-SEG"),
        make_analysis("RET-NET", NetworkType.RETURN, "RET-T", "RET-NODE", "RET-SEG"),
        project_relationships=registry,
        system_id="SYS-1",
        supply_design_airflow_cfm=1000,
        return_design_airflow_cfm=1000,
        fan_boundary=FanBoundaryInput(
            fan_id="FAN-1", inlet_reference="inlet", outlet_reference="outlet",
            inlet_velocity_fpm=0, outlet_velocity_fpm=0,
            boundaries_defined=True, known_components_complete=True,
        ),
    )
    assert result.status is FanCalculationStatus.COMPLETE_MODELLED
    assert result.component_pressure_loss_inwg == pytest.approx(0.6)


def test_orchestrator_rejects_stale_project_terminal_relationship():
    from integration.project_relationships import (
        AirTerminalKind, ProjectRelationship, ProjectRelationshipRegistry,
        RelationshipSource, RelationshipStatus, RelationshipType,
    )

    stale = ProjectRelationship.create(
        RelationshipType.ROOM_TERMINAL,
        source=RelationshipSource.AUTOMATIC,
        status=RelationshipStatus.STALE,
        stale_reasons=("room mapping changed",),
        room_id="ROOM-1", system_id="SYS-1", terminal_id="SUP-T",
        air_terminal_id="DIFFUSER-1", air_terminal_kind=AirTerminalKind.DIFFUSER,
    )
    terminal_network = ProjectRelationship.create(
        RelationshipType.TERMINAL_NETWORK,
        source=RelationshipSource.AUTOMATIC,
        terminal_id="SUP-T", network_id="SUP-NET", node_id="SUP-NODE",
        system_id="SYS-1",
    )
    room_network = ProjectRelationship.create(
        RelationshipType.ROOM_NETWORK,
        source=RelationshipSource.AUTOMATIC,
        room_id="ROOM-1", network_id="SUP-NET", system_id="SYS-1",
    )
    segment = PressureSegmentResult("SUP-SEG", 1000, 0.2, 0.0, 0.2)
    analysis = CriticalPathAnalysisResult(
        "SUP-NET", NetworkType.SUPPLY, "in.w.g.", "SUP-T", ("SUP-SEG",),
        0.3, (segment,),
        (PressureTerminalPath("SUP-T", "SUP-NODE", ("SUP-SEG",), (segment,),
                              0.2, 0.0, 0.2, 0.1),),
        (), PressureAnalysisStatus.COMPLETE, True,
    )
    return_segment = PressureSegmentResult("RET-SEG", 1000, 0.2, 0.0, 0.2)
    return_analysis = CriticalPathAnalysisResult(
        "RET-NET", NetworkType.RETURN, "in.w.g.", "RET-T", ("RET-SEG",),
        0.3, (return_segment,),
        (PressureTerminalPath("RET-T", "RET-NODE", ("RET-SEG",), (return_segment,),
                              0.2, 0.0, 0.2, 0.1),),
        (), PressureAnalysisStatus.COMPLETE, True,
    )
    with pytest.raises(ValueError, match="ROOM_TERMINAL"):
        EngineeringOrchestrator().calculate_complete_fan_pressure_from_project_registry(
            analysis, return_analysis,
            project_relationships=ProjectRelationshipRegistry(
                (stale, terminal_network, room_network)
            ),
            system_id="SYS-1", supply_design_airflow_cfm=1000,
            return_design_airflow_cfm=1000,
        )


def test_complete_selects_governing_same_room_pair_not_unrelated_side_maxima():
    # Room A: 1.00 + 0.10 = 1.10 in.w.g.
    # Room B: 0.20 + 0.90 = 1.10 in.w.g.
    # Independent side maxima would incorrectly produce 1.90 in.w.g.
    shared_supply = component("SHARED-SUPPLY-TRUNK", 0.05, airflow=1000)
    shared_return = component("SHARED-RETURN-TRUNK", 0.04, airflow=1000)
    paths = [
        path("SA", FanSystemType.SUPPLY, shared_supply, component("SA-BRANCH", 0.95), airflow=500,
             room_id="ROOM-A", system_id="SYS", fan_id="FAN-1"),
        path("SB", FanSystemType.SUPPLY, shared_supply, component("SB-BRANCH", 0.15), airflow=500,
             room_id="ROOM-B", system_id="SYS", fan_id="FAN-1"),
        path("RA", FanSystemType.RETURN, shared_return, component("RA-BRANCH", 0.06), airflow=500,
             room_id="ROOM-A", system_id="SYS", fan_id="FAN-1"),
        path("RB", FanSystemType.RETURN, shared_return, component("RB-BRANCH", 0.86), airflow=500,
             room_id="ROOM-B", system_id="SYS", fan_id="FAN-1"),
    ]
    result = calculate_fan_pressure(fan_input(FanSystemType.COMPLETE, paths))
    assert result.status is FanCalculationStatus.COMPLETE_MODELLED
    assert result.supply_pressure_loss_inwg == pytest.approx(1.00)
    assert result.return_pressure_loss_inwg == pytest.approx(0.10)
    assert result.component_pressure_loss_inwg == pytest.approx(1.10)
    assert result.fan_total_pressure_inwg == pytest.approx(1.10)
    assert result.fan_external_static_pressure_inwg == pytest.approx(1.10)
    assert not any(item.code == "duplicate_component_id" for item in result.diagnostics)



def test_complete_external_static_uses_governing_valid_paired_room_not_total_pressure_room():
    paths = [
        path("SA", FanSystemType.SUPPLY,
             component("SA-EXT", 0.1),
             component("SA-INT", 0.5, boundary=BoundaryClassification.INTERNAL),
             airflow=500, room_id="A", system_id="SYS", fan_id="FAN-1"),
        path("RA", FanSystemType.RETURN,
             component("RA-EXT", 0.1),
             component("RA-INT", 0.5, boundary=BoundaryClassification.INTERNAL),
             airflow=500, room_id="A", system_id="SYS", fan_id="FAN-1"),
        path("SB", FanSystemType.SUPPLY,
             component("SB-EXT", 0.45),
             component("SB-INT", 0.05, boundary=BoundaryClassification.INTERNAL),
             airflow=500, room_id="B", system_id="SYS", fan_id="FAN-1"),
        path("RB", FanSystemType.RETURN,
             component("RB-EXT", 0.45),
             component("RB-INT", 0.15, boundary=BoundaryClassification.INTERNAL),
             airflow=500, room_id="B", system_id="SYS", fan_id="FAN-1"),
    ]
    result = calculate_fan_pressure(fan_input(FanSystemType.COMPLETE, paths))
    assert result.component_pressure_loss_inwg == pytest.approx(1.2)
    assert result.fan_external_static_pressure_inwg == pytest.approx(0.9)


def test_complete_external_static_selects_external_critical_parallel_paths_within_same_room():
    paths = [
        # SUPPLY-A has the highest total loss, but SUPPLY-B has the highest
        # external-only loss. They are parallel alternatives in the same room.
        path("SUPPLY-A", FanSystemType.SUPPLY,
             component("SUPPLY-A-EXT", 0.1),
             component("SUPPLY-A-INT", 0.8, boundary=BoundaryClassification.INTERNAL),
             airflow=500, room_id="ROOM-1", system_id="SYS", fan_id="FAN-1"),
        path("SUPPLY-B", FanSystemType.SUPPLY,
             component("SUPPLY-B-EXT", 0.5),
             component("SUPPLY-B-INT", 0.0, boundary=BoundaryClassification.INTERNAL),
             airflow=500, room_id="ROOM-1", system_id="SYS", fan_id="FAN-1"),
        path("RETURN-A", FanSystemType.RETURN,
             component("RETURN-A-EXT", 0.2),
             component("RETURN-A-INT", 0.0, boundary=BoundaryClassification.INTERNAL),
             airflow=1000, room_id="ROOM-1", system_id="SYS", fan_id="FAN-1"),
    ]
    result = calculate_fan_pressure(fan_input(
        FanSystemType.COMPLETE,
        paths,
        supply_design_airflow_cfm=1000,
        return_design_airflow_cfm=1000,
    ))
    assert result.status is FanCalculationStatus.COMPLETE_MODELLED
    # Total-pressure governing SUPPLY-A (0.9) + RETURN-A (0.2).
    assert result.component_pressure_loss_inwg == pytest.approx(1.1)
    # External-static governing SUPPLY-B (0.5) + RETURN-A (0.2).
    assert result.fan_external_static_pressure_inwg == pytest.approx(0.7)


def test_complete_uses_independent_supply_and_return_design_airflows():
    paths = [
        path("S1", FanSystemType.SUPPLY, component("S1-D", 0.4, airflow=900), airflow=900,
             room_id="R1", system_id="SYS", fan_id="FAN-1"),
        path("R1", FanSystemType.RETURN, component("R1-D", 0.3, airflow=700), airflow=700,
             room_id="R1", system_id="SYS", fan_id="FAN-1"),
    ]
    result = calculate_fan_pressure(fan_input(
        FanSystemType.COMPLETE, paths,
        supply_design_airflow_cfm=900,
        return_design_airflow_cfm=700,
    ))
    assert result.status is FanCalculationStatus.COMPLETE_MODELLED
    assert result.component_pressure_loss_inwg == pytest.approx(0.7)
    assert result.supply_design_airflow_cfm == pytest.approx(900)
    assert result.return_design_airflow_cfm == pytest.approx(700)


def test_complete_fails_closed_for_missing_or_mismatched_canonical_identity():
    paths = [
        path("S1", FanSystemType.SUPPLY, component("S", 0.4), room_id=None,
             system_id="SYS", fan_id="FAN-1"),
        path("R1", FanSystemType.RETURN, component("R", 0.3), room_id="R1",
             system_id="OTHER-SYSTEM", fan_id="OTHER-FAN"),
    ]
    result = calculate_fan_pressure(fan_input(FanSystemType.COMPLETE, paths))
    codes = {item.code for item in result.diagnostics}
    assert result.status is FanCalculationStatus.INCOMPLETE
    assert {"missing_room_identity", "system_identity_mismatch", "fan_identity_mismatch",
            "no_complete_room_circuit"} <= codes
    assert result.component_pressure_loss_inwg is None
    assert result.fan_total_pressure_inwg is None


def test_return_budget_requires_explicit_return_path():
    result = calculate_fan_pressure(fan_input(
        FanSystemType.RETURN,
        [path("RET", FanSystemType.RETURN, component("R", 0.6))],
    ))
    assert result.return_pressure_loss_inwg == pytest.approx(0.6)
    assert result.supply_pressure_loss_inwg is None



def test_complete_fails_closed_when_any_represented_room_lacks_one_airside():
    paths = [
        path("SA", FanSystemType.SUPPLY, component("SA", 0.5), room_id="A",
             system_id="SYS", fan_id="FAN-1"),
        path("RA", FanSystemType.RETURN, component("RA", 0.2), room_id="A",
             system_id="SYS", fan_id="FAN-1"),
        path("SB", FanSystemType.SUPPLY, component("SB", 0.3), room_id="B",
             system_id="SYS", fan_id="FAN-1"),
    ]
    result = calculate_fan_pressure(fan_input(FanSystemType.COMPLETE, paths))
    assert result.status is FanCalculationStatus.INCOMPLETE
    assert any(item.code == "unpaired_room_circuit" for item in result.diagnostics)
    assert result.component_pressure_loss_inwg is None


def test_complete_requires_both_supply_and_return_paths():
    result = calculate_fan_pressure(fan_input(FanSystemType.COMPLETE, [path("SUP", FanSystemType.SUPPLY, component("S", 0.5))]))
    assert result.status is FanCalculationStatus.INCOMPLETE
    assert any(item.code == "incomplete_system_paths" for item in result.diagnostics)
    assert result.fan_total_pressure_inwg is None


def test_unrelated_path_is_not_silently_combined():
    result = calculate_fan_pressure(fan_input(
        FanSystemType.SUPPLY,
        [
            path("SUP", FanSystemType.SUPPLY, component("S", 0.5)),
            path("RET", FanSystemType.RETURN, component("R", 0.8)),
        ],
    ))
    assert result.status is FanCalculationStatus.INCOMPLETE
    assert any(item.code == "unselected_path" for item in result.diagnostics)


def test_missing_reference_plane_keeps_modelled_budget_but_not_complete_fesp():
    result = calculate_fan_pressure(fan_input(
        FanSystemType.SUPPLY,
        [path("S", FanSystemType.SUPPLY, component("D", 0.5))],
        fan_inlet_reference=None,
    ))
    assert result.component_pressure_loss_inwg == pytest.approx(0.5)
    assert result.fan_external_static_pressure_inwg is None
    assert result.status is FanCalculationStatus.PRELIMINARY
    assert any(item.code == "incomplete_fan_reference_planes" for item in result.diagnostics)


def test_internal_losses_are_not_added_to_external_static_budget():
    result = calculate_fan_pressure(fan_input(
        FanSystemType.SUPPLY,
        [path("S", FanSystemType.SUPPLY,
              component("EXT", 0.4, boundary=BoundaryClassification.EXTERNAL),
              component("INT", 0.9, boundary=BoundaryClassification.INTERNAL))],
    ))
    assert result.fan_external_static_pressure_inwg == pytest.approx(0.4)
    assert result.component_pressure_loss_inwg == pytest.approx(1.3)


def test_critical_path_adapter_reuses_straight_and_fitting_losses_once():
    network = DuctNetwork(
        "N", NetworkType.SUPPLY,
        (DuctNode("SRC", NodeType.SOURCE), DuctNode("TERM", NodeType.TERMINAL)),
        (DuctNetworkSegment("S1", "SRC", "TERM", 30, width_in=12, height_in=12, fitting_k=0.5),),
        (DuctTerminal("T1", "TERM", 1000, pressure_loss_inwg=0.0),), "SRC",
    )
    options = DuctDesignOptions(max_velocity_fpm=100000, max_friction_inwg_100ft=10, min_width_in=8, max_width_in=12, min_height_in=8, max_height_in=12)
    sized = calculate_duct_network(network, options)
    analysis = analyze_critical_path(network, sized)
    supply = pressure_path_from_critical_path(analysis, airflow_cfm=1000)
    result = calculate_fan_pressure(fan_input(FanSystemType.SUPPLY, [supply]))
    sized_segment = sized.segments[0].sizing_result
    assert len(result.lines) == 2
    assert result.component_pressure_loss_inwg == pytest.approx(sized_segment.total_modeled_loss_inwg)
    assert result.component_pressure_loss_inwg != pytest.approx(sized_segment.straight_friction_loss_inwg + sized_segment.fitting_loss_inwg + sized_segment.total_modeled_loss_inwg)


def test_critical_path_adapter_includes_terminal_pressure_loss():
    network = DuctNetwork(
        "N-TERMINAL", NetworkType.SUPPLY,
        (DuctNode("SRC", NodeType.SOURCE), DuctNode("TERM", NodeType.TERMINAL)),
        (DuctNetworkSegment("S1", "SRC", "TERM", 30, width_in=12, height_in=12),),
        (DuctTerminal("T1", "TERM", 1000, pressure_loss_inwg=0.15),), "SRC",
    )
    options = DuctDesignOptions(max_velocity_fpm=100000, max_friction_inwg_100ft=10, min_width_in=8, max_width_in=12, min_height_in=8, max_height_in=12)
    sized = calculate_duct_network(network, options)
    analysis = analyze_critical_path(network, sized)
    supply = pressure_path_from_critical_path(analysis, airflow_cfm=1000)
    result = calculate_fan_pressure(fan_input(FanSystemType.SUPPLY, [supply]))

    assert result.component_pressure_loss_inwg == pytest.approx(
        analysis.critical_path_pressure_loss_inwg
    )
    assert any(line.component_type is PressureComponentType.TERMINAL for line in result.lines)


def test_critical_path_adapter_rejects_incomplete_analysis():
    from duct_design.network.pressure_analysis import CriticalPathAnalysisResult, PressureAnalysisStatus

    incomplete = CriticalPathAnalysisResult("N", NetworkType.SUPPLY, "in.w.g.", None, (), None, (), (), (), PressureAnalysisStatus.INVALID)
    with pytest.raises(FanPressureCalculationError, match="complete critical"):
        pressure_path_from_critical_path(incomplete, airflow_cfm=1000)


@pytest.mark.parametrize("value", [-1, math.nan, math.inf, -math.inf])
def test_invalid_component_pressure_is_not_converted_to_zero(value):
    result = calculate_fan_pressure(fan_input(FanSystemType.SUPPLY, [path("S", FanSystemType.SUPPLY, component("BAD", value))]))
    assert result.status is FanCalculationStatus.INCOMPLETE
    assert any(item.code == "invalid_pressure_loss" for item in result.diagnostics)


def test_duplicate_component_and_path_ids_are_rejected():
    c1 = component("DUP", 0.2)
    result = calculate_fan_pressure(fan_input(FanSystemType.COMPLETE, [
        path("P", FanSystemType.SUPPLY, c1, c1),
        path("P", FanSystemType.RETURN, component("DUP", 0.2)),
    ]))
    codes = {item.code for item in result.diagnostics}
    assert {"duplicate_or_invalid_path_id", "duplicate_component_id"} <= codes


def test_airflow_mismatch_is_explicit():
    result = calculate_fan_pressure(fan_input(FanSystemType.SUPPLY, [path("S", FanSystemType.SUPPLY, component("D", 0.2), airflow=900)]))
    assert result.status is FanCalculationStatus.INCOMPLETE
    assert any(item.code == "path_airflow_mismatch" for item in result.diagnostics)


def test_invalid_units_are_explicit():
    with pytest.raises(FanPressureCalculationError, match="Unsupported pressure unit"):
        pressure_to_inwg(1, "psi")
    bad = replace(component("BAD", 1), pressure_unit="psi")
    result = calculate_fan_pressure(fan_input(FanSystemType.SUPPLY, [path("S", FanSystemType.SUPPLY, bad)]))
    assert any(item.code == "invalid_component_metadata" for item in result.diagnostics)


def test_zero_and_negative_airflow_are_rejected():
    zero = calculate_fan_pressure(replace(fan_input(FanSystemType.SUPPLY, [path("S", FanSystemType.SUPPLY, component("D", 0.2))]), design_airflow_cfm=0))
    assert any(item.code == "invalid_design_airflow" for item in zero.diagnostics)
    negative_path = path("S", FanSystemType.SUPPLY, component("D", 0.2), airflow=-10)
    negative = calculate_fan_pressure(fan_input(FanSystemType.SUPPLY, [negative_path]))
    assert any(item.code == "invalid_path_airflow" for item in negative.diagnostics)


def test_missing_component_is_not_represented_by_an_implicit_zero():
    result = calculate_fan_pressure(fan_input(FanSystemType.SUPPLY, [path("S", FanSystemType.SUPPLY)]))
    assert result.component_pressure_loss_inwg is None
    assert result.fan_total_pressure_inwg is None
    assert result.lines == ()
    assert result.status is FanCalculationStatus.INCOMPLETE
    assert any(item.code == "missing_pressure_contribution" for item in result.diagnostics)


def test_api_exports_and_trace_metadata():
    import duct_design

    result = calculate_fan_pressure(fan_input(FanSystemType.SUPPLY, [path("S", FanSystemType.SUPPLY, component("F", 0.1, kind=PressureComponentType.FILTER))]))
    assert duct_design.calculate_fan_pressure is calculate_fan_pressure
    assert result.lines[0].component_type is PressureComponentType.FILTER
    assert result.lines[0].data_source is PressureDataSource.MANUFACTURER
    assert result.lines[0].network_id == "SYS"
