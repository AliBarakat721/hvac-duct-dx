"""P4.4 tests: Dependency invalidation (all 15 events), provenance, and persistence."""
from __future__ import annotations

import copy
import os
from dataclasses import replace
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

from duct_design.cad.models import (
    CadEntity,
    CadEntityKind,
    CadImport,
)
from duct_design.engine import DuctDesignOptions
from duct_design.network import (
    DuctNetwork,
    DuctNetworkSegment,
    DuctNode,
    DuctTerminal,
    NetworkType,
    NodeType,
)
from duct_design.reporting import export_engineering_report
from duct_design.orchestrator import FanBoundaryInput, to_primitive
from equipment_selection.persistence import ConfirmedSelection
from integration.airflow_allocation import (
    AirflowAllocationRecord,
    apply_room_airflow_allocations,
)
from integration.dependency_invalidation import default_dependency_graph
from integration.duct_network_integration import (
    ReturnAirTerminalRecord,
    map_terminal_to_network,
    run_integrated_duct_network,
    run_room_diffuser_selection as _run_room_diffuser_selection_impl,
)
from integration.equipment_cart_integration import (
    ProjectEquipmentContext,
    confirm_equipment_selection,
    remove_equipment_selection,
    replace_equipment_selection,
    replace_outdoor_unit,
)
from integration.cad_p4_application import CadP4ApplicationError, recalculate_p4_system
from integration.p4_dependency_coordinator import (
    empty_p4_state,
    invalidate_for_cad_change,
    invalidate_for_diffuser_change,
    invalidate_for_equipment_change,
    invalidate_for_network_change,
    invalidate_for_return_change,
    invalidate_for_room_change,
    record_p4_diffuser_result,
    record_p4_network_outcome,
    set_p4_allocations,
    set_p4_return_terminals,
    update_p4_return_terminal_airflow,
    update_p4_system_fan_boundary,
)
from integration.project_relationships import (
    AirTerminalKind,
    ProjectRelationshipRegistry,
    RelationshipStatus,
)
from integration.project_room_service import ProjectRoomService, RoomCandidate
from integration.referential_integrity import CadDrawingContext
from project_components import OutdoorUnitPlacement
from project_persistence import (
    ProjectFileError,
    create_project_document,
    load_project,
    restore_p4_state,
    restore_project_components,
    restore_project_relationships,
    restore_room_registry,
    restore_project_state,
    restore_selections,
    save_project,
)
from project_reporting import export_project_report, project_report_table
from room_engineering import RoomEngineering


SQ_1 = ((0.0, 0.0), (5.0, 0.0), (5.0, 5.0), (0.0, 5.0))
SQ_2 = ((8.0, 0.0), (13.0, 0.0), (13.0, 5.0), (8.0, 5.0))
SQ_3 = ((16.0, 0.0), (21.0, 0.0), (21.0, 5.0), (16.0, 5.0))


from tests.diffuser_test_support import approved_test_diffuser_service


def _run_room_diffuser_selection(*args, **kwargs):
    kwargs.setdefault("diffuser_service", approved_test_diffuser_service())
    return _run_room_diffuser_selection_impl(*args, **kwargs)


def _settings():
    return {
        "diffuser_application": "Office (Private)",
        "diffuser_type": "Circular (CCD)",
        "diffuser_max_nc": 35.0,
        "diffuser_max_dp_inwg": 0.20,
        "energy_hours_per_year": 2000,
        "energy_tariff": "0.20",
        "energy_currency": "USD",
        "diffuser_room_width_ft": 20.0,
        "diffuser_room_length_ft": 20.0,
        "diffuser_ceiling_height_ft": 10.0,
    }


def _options():
    return DuctDesignOptions(
        max_velocity_fpm=1500.0,
        max_friction_inwg_100ft=0.5,
        min_width_in=8.0,
        max_width_in=48.0,
        min_height_in=8.0,
        max_height_in=24.0,
    )


def _sel(room_id: str, system_id: str, *, sel_id: str, eq_id: str, cfm: float) -> ConfirmedSelection:
    return ConfirmedSelection(
        selection_id=sel_id,
        room_id=room_id,
        room_name=room_id,
        system_id=system_id,
        quantity=1,
        catalog_id="qdmt",
        catalog_version="1",
        catalog_name="QDMT",
        catalog_sha256="sha",
        manufacturer="Carrier",
        model="53QDMT60-518",
        equipment_id=eq_id,
        category="duct_split",
        required_total_capacity_btuh=24000.0,
        required_sensible_capacity_btuh=18000.0,
        required_heating_capacity_btuh=None,
        required_airflow_cfm=cfm,
        catalog_total_capacity_btuh=45920.0,
        catalog_sensible_capacity_btuh=36075.0,
        catalog_airflow_cfm=cfm,
        catalog_max_esp_inwg=0.4,
        available_esp_inwg=0.25,
        status="compatible",
        warnings=(),
        ranking_explanation="ok",
        policy_version="phase3-policy-1",
        confirmed_at_utc="2026-12-08T00:00:00Z",
        confirmed_by="user",
    )


def _build_full_project():
    service = ProjectRoomService()
    service.set_project_context("PROJ-P44")
    r1, r2 = service.accept(
        "SYS-1",
        [
            RoomCandidate("C1", "Room One", SQ_1, source_drawing="p.dxf", source_identifiers={"handle": "R1"}),
            RoomCandidate("C2", "Room Two", SQ_2, source_drawing="p.dxf", source_identifiers={"handle": "R2"}),
        ],
    ).accepted
    r3 = service.accept(
        "SYS-2",
        [RoomCandidate("C3", "Room Three", SQ_3, source_drawing="p.dxf", source_identifiers={"handle": "R3"})],
    ).accepted[0]

    for idx, room in enumerate((r1, r2, r3), start=1):
        hap = RoomEngineering(
            room_id=f"HAP-{idx}", room_name=room.name, system_id=room.system_id, validation_status="passed",
        )
        service.confirm_source_mapping(
            room.room_id, "hap", hap.room_id, source_name=hap.room_name,
            source_system_id=room.system_id, actor="Reviewer", reason="Mapped",
            engineering=hap.to_dict(),
        )
        service.approve(room.room_id, actor="Reviewer", reason="Approved")

    ctx = ProjectEquipmentContext(
        cart={},
        confirmed_selections={},
        project_components={"outdoor_units": []},
        project_relationships=ProjectRelationshipRegistry.empty(project_key="PROJ-P44"),
        project_room_service=service,
        unified_dependencies=default_dependency_graph(),
        project_key="PROJ-P44",
    )
    p4_state = empty_p4_state()

    confirm_equipment_selection(
        ctx, _sel(r1.room_id, "SYS-1", sel_id="SEL-1", eq_id="EQ-1", cfm=992.0),
        indoor_unit_id="IDU-1",
        outdoor_unit=OutdoorUnitPlacement("ODU-1", 10.0, 2.0),
        served_room_ids=(r1.room_id, r2.room_id),
    )
    confirm_equipment_selection(
        ctx, _sel(r3.room_id, "SYS-2", sel_id="SEL-2", eq_id="EQ-2", cfm=600.0),
        indoor_unit_id="IDU-2",
        outdoor_unit=OutdoorUnitPlacement("ODU-2", 20.0, 2.0),
    )
    allocs = [
        AirflowAllocationRecord("EQ-1", r1.room_id, 396.0, "CFM", system_id="SYS-1", indoor_unit_id="IDU-1"),
        AirflowAllocationRecord("EQ-1", r2.room_id, 500.0, "CFM", system_id="SYS-1", indoor_unit_id="IDU-1"),
        AirflowAllocationRecord("EQ-2", r3.room_id, 500.0, "CFM", system_id="SYS-2", indoor_unit_id="IDU-2"),
    ]
    apply_room_airflow_allocations(ctx, allocs)
    set_p4_allocations(p4_state, allocs)

    diff_1 = _run_room_diffuser_selection(ctx, allocs[0], all_allocations=allocs, family="CCD-supply")
    diff_2 = _run_room_diffuser_selection(ctx, allocs[1], all_allocations=allocs, family="CCD-supply")
    diff_3 = _run_room_diffuser_selection(ctx, allocs[2], all_allocations=allocs, family="CCD-supply")
    for dr in (diff_1, diff_2, diff_3):
        record_p4_diffuser_result(p4_state, dr)

    sup_net_1 = DuctNetwork(
        "SUP-1", NetworkType.SUPPLY,
        (DuctNode("SRC1", NodeType.SOURCE), DuctNode("J1", NodeType.JUNCTION), DuctNode("N1", NodeType.TERMINAL), DuctNode("N2", NodeType.TERMINAL)),
        (DuctNetworkSegment("M1", "SRC1", "J1", 20), DuctNetworkSegment("B1", "J1", "N1", 10), DuctNetworkSegment("B2", "J1", "N2", 12)),
        (DuctTerminal("TS-1", "N1", 396.0, r1.room_id), DuctTerminal("TS-2", "N2", 500.0, r2.room_id)),
        "SRC1", source_airflow_cfm=896.0,
    )
    sup_net_2 = DuctNetwork(
        "SUP-2", NetworkType.SUPPLY,
        (DuctNode("SRC2", NodeType.SOURCE), DuctNode("N3", NodeType.TERMINAL)),
        (DuctNetworkSegment("M2", "SRC2", "N3", 15),),
        (DuctTerminal("TS-3", "N3", 500.0, r3.room_id),),
        "SRC2", source_airflow_cfm=500.0,
    )
    ret_net_1 = DuctNetwork(
        "RET-1", NetworkType.RETURN,
        (DuctNode("RN1", NodeType.TERMINAL), DuctNode("AHU1", NodeType.END)),
        (DuctNetworkSegment("RSEG1", "RN1", "AHU1", 15),),
        (DuctTerminal("TR-1", "RN1", 350.0, r1.room_id),),
        "AHU1", sink_node_id="AHU1",
    )
    ret_recs = (
        ReturnAirTerminalRecord("RG-1", r1.room_id, "SYS-1", 350.0, "CFM", terminal_id="TR-1", network_id="RET-1"),
    )
    set_p4_return_terminals(p4_state, ret_recs)

    map_terminal_to_network(
        ctx, air_terminal_id="DIFF-1", air_terminal_kind=AirTerminalKind.DIFFUSER,
        project_room_id=r1.room_id, system_id="SYS-1", terminal_id="TS-1",
        network=sup_net_1, node_id="N1", cad_handle="H-DIFF-1", cad_drawing_id="DWG-1",
    )
    map_terminal_to_network(
        ctx, air_terminal_id="DIFF-2", air_terminal_kind=AirTerminalKind.DIFFUSER,
        project_room_id=r2.room_id, system_id="SYS-1", terminal_id="TS-2",
        network=sup_net_1, node_id="N2",
    )
    map_terminal_to_network(
        ctx, air_terminal_id="DIFF-3", air_terminal_kind=AirTerminalKind.DIFFUSER,
        project_room_id=r3.room_id, system_id="SYS-2", terminal_id="TS-3",
        network=sup_net_2, node_id="N3",
    )
    map_terminal_to_network(
        ctx, air_terminal_id="RG-1", air_terminal_kind=AirTerminalKind.RETURN_GRILLE,
        project_room_id=r1.room_id, system_id="SYS-1", terminal_id="TR-1",
        network=ret_net_1, node_id="RN1",
    )

    cad_import = CadImport(
        path="p.dxf", version="AC1027", units="feet", scale_to_target=1.0, target_units="feet",
        entities=(CadEntity("H-DIFF-1", CadEntityKind.INSERT, "DIFF", ((1.0, 1.0),), block_name="DIFF"),),
        layers=("DIFF",),
    )
    all_nets = (sup_net_1, sup_net_2, ret_net_1)
    sys_ids = {"SUP-1": "SYS-1", "SUP-2": "SYS-2", "RET-1": "SYS-1"}
    cad_ctx = (CadDrawingContext("DWG-1", cad_import),)
    ctx.cad_drawings = cad_ctx
    out_s1 = run_integrated_duct_network(
        ctx, sup_net_1, _options(), system_id="SYS-1", allocations=allocs[:2],
        diffuser_results_by_room={r1.room_id: diff_1, r2.room_id: diff_2},
        all_networks=all_nets, network_system_ids=sys_ids, cad_drawings=cad_ctx,
    )
    out_s2 = run_integrated_duct_network(
        ctx, sup_net_2, _options(), system_id="SYS-2", allocations=[allocs[2]],
        diffuser_results_by_room={r3.room_id: diff_3},
        all_networks=all_nets, network_system_ids=sys_ids, cad_drawings=cad_ctx,
    )
    out_r1 = run_integrated_duct_network(
        ctx, ret_net_1, _options(), system_id="SYS-1", return_terminals=ret_recs,
        all_networks=all_nets, network_system_ids=sys_ids, cad_drawings=cad_ctx,
    )
    record_p4_network_outcome(p4_state, sup_net_1, out_s1)
    record_p4_network_outcome(p4_state, sup_net_2, out_s2)
    record_p4_network_outcome(p4_state, ret_net_1, out_r1)
    return service, ctx, p4_state, (r1, r2, r3), (sup_net_1, sup_net_2, ret_net_1), (out_s1, out_s2, out_r1)




def test_p4_snapshot_preserves_exact_enriched_calculation_network():
    _, _, p4_state, _, source_networks, outcomes = _build_full_project()

    for source_network, outcome in zip(source_networks, outcomes):
        snapshot = p4_state["networks"][source_network.network_id]["result_snapshot"]
        assert snapshot["calculation_network"] == to_primitive(
            outcome.engineering_result.network
        )
        assert snapshot["calculation_network"]["network_id"] == source_network.network_id




def test_individual_network_result_invalidates_combined_system_snapshot():
    _, _, p4_state, _, networks, outcomes = _build_full_project()
    p4_state["system_results"]["SYS-1"] = {
        "system_id": "SYS-1",
        "network_ids": ["RET-1", "SUP-1"],
        "dependency_status": "CURRENT",
        "stale_reason": None,
        "input_fingerprint": "system-input",
        "result_fingerprint": "system-result",
        "fan_boundary": {"fan_id": "FAN-1"},
    }

    record_p4_network_outcome(p4_state, networks[0], outcomes[0])

    assert p4_state["system_results"]["SYS-1"]["dependency_status"] == "STALE"
    assert "recalculated independently" in p4_state["system_results"]["SYS-1"]["stale_reason"]


def test_recalculate_p4_system_publishes_supply_return_and_survives_save_reopen(tmp_path):
    service, ctx, p4_state, _, _, _ = _build_full_project()

    result = recalculate_p4_system(ctx, p4_state, system_id="SYS-1")

    assert result.system_id == "SYS-1"
    assert {item.network_id for item in result.network_outcomes} == {"SUP-1", "RET-1"}
    system_snapshot = result.p4_state["system_results"]["SYS-1"]
    assert system_snapshot["dependency_status"] == "CURRENT"
    assert system_snapshot["network_ids"] == ["RET-1", "SUP-1"]
    assert set(system_snapshot["network_input_fingerprints"]) == {"RET-1", "SUP-1"}
    assert set(system_snapshot["network_result_fingerprints"]) == {"RET-1", "SUP-1"}
    assert system_snapshot["fan_boundary"]["fan_id"] == "FAN-1"
    for network_id in ("SUP-1", "RET-1"):
        saved_inputs = (
            result.p4_state["networks"][network_id]["result_snapshot"]
            ["provenance"]["calculation_inputs"]
        )
        assert saved_inputs["fan_boundary"]["air_density_kg_m3"] == pytest.approx(
            system_snapshot["fan_boundary"]["air_density_kg_m3"]
        )
        assert all(
            fitting["air_density_kg_m3"]
            == pytest.approx(system_snapshot["fan_boundary"]["air_density_kg_m3"])
            for fitting in saved_inputs["fittings"]
        )
    assert system_snapshot["calculation_result"]["fan_result"]["system_type"] == "COMPLETE"
    assert system_snapshot["calculation_status"] == result.outcome.fan_result.status.value
    assert all(
        result.p4_state["networks"][network_id]["result_snapshot"]["dependency_status"] == "CURRENT"
        for network_id in ("SUP-1", "RET-1")
    )

    doc = create_project_document(
        ctx.cart,
        _settings(),
        systems=[
            {"system_id": "SYS-1", "name": "SYS-1"},
            {"system_id": "SYS-2", "name": "SYS-2"},
        ],
        project_name="System P4 Round Trip",
        selections=list(ctx.confirmed_selections.values()),
        engineering_data={
            "unified_dependencies": ctx.unified_dependencies,
            "unified_room_registry": service.to_dict(),
            "project_components": ctx.project_components,
            "project_relationships": ctx.project_relationships.to_dict(),
            "p4_state": result.p4_state,
        },
    )
    from project_persistence import validate_project_document

    missing_network_doc = copy.deepcopy(doc)
    missing_network_doc["engineering_data"]["p4_state"]["system_results"]["SYS-1"][
        "network_ids"
    ] = ["SUP-1"]
    with pytest.raises(ProjectFileError, match="include every network"):
        validate_project_document(missing_network_doc)

    mismatched_density_doc = copy.deepcopy(doc)
    mismatched_density_doc["engineering_data"]["p4_state"]["networks"]["SUP-1"][
        "result_snapshot"
    ]["provenance"]["calculation_inputs"]["fan_boundary"]["air_density_kg_m3"] = 1.18
    with pytest.raises(ProjectFileError, match="fan-boundary density"):
        validate_project_document(mismatched_density_doc)

    path = tmp_path / "system-p4.ductdx"
    save_project(path, doc)
    restored = restore_p4_state(load_project(path))
    restored_system = restored["system_results"]["SYS-1"]
    assert restored_system["input_fingerprint"] == system_snapshot["input_fingerprint"]
    assert restored_system["result_fingerprint"] == system_snapshot["result_fingerprint"]
    assert restored_system["fan_boundary"] == system_snapshot["fan_boundary"]
    for network_id in ("SUP-1", "RET-1"):
        restored_inputs = (
            restored["networks"][network_id]["result_snapshot"]
            ["provenance"]["calculation_inputs"]
        )
        assert restored_inputs["fan_boundary"]["air_density_kg_m3"] == pytest.approx(
            restored_system["fan_boundary"]["air_density_kg_m3"]
        )
    assert restored_system["calculation_result"] == system_snapshot["calculation_result"]


def test_p4_recalculation_rejects_missing_saved_fan_density():
    _, ctx, p4_state, _, _, _ = _build_full_project()
    del p4_state["networks"]["SUP-1"]["result_snapshot"]["provenance"][
        "calculation_inputs"
    ]["fan_boundary"]["air_density_kg_m3"]

    with pytest.raises(CadP4ApplicationError, match="no explicit air density") as error:
        recalculate_p4_system(ctx, p4_state, system_id="SYS-1")

    assert error.value.staged_p4_state is not None
    assert all(
        error.value.staged_p4_state["networks"][network_id]["result_snapshot"][
            "dependency_status"
        ] == "STALE"
        for network_id in ("SUP-1", "RET-1")
    )


def test_p4_system_recalculation_rejects_saved_fitting_density_mismatch():
    from duct_design.fitting.models import (
        CoefficientSource,
        CoefficientValidity,
        FittingCoefficient,
        FittingInput,
        FittingType,
        ReferenceVelocity,
    )
    from duct_design.orchestrator import to_primitive

    _, ctx, p4_state, _, _, _ = _build_full_project()
    segment_id = p4_state["networks"]["SUP-1"]["network"]["segments"][0]["segment_id"]
    fitting_type = FittingType.OTHER
    fitting = FittingInput(
        fitting_id="FIT-DENSITY-MISMATCH",
        segment_id=segment_id,
        fitting_type=fitting_type,
        airflow_cfm=500.0,
        air_density_kg_m3=1.18,
        coefficient=FittingCoefficient(
            coefficient_id="COEF-DENSITY-MISMATCH",
            fitting_type=fitting_type,
            k=0.25,
            reference_velocity=ReferenceVelocity.USER_DEFINED,
            source=CoefficientSource.USER_SUPPLIED,
            source_reference="P4 density mismatch regression",
            validity=CoefficientValidity.PROVISIONAL,
        ),
        reference_velocity_fpm=900.0,
    )
    p4_state["networks"]["SUP-1"]["result_snapshot"]["provenance"][
        "calculation_inputs"
    ]["fittings"] = [to_primitive(fitting)]

    with pytest.raises(CadP4ApplicationError, match="does not match fan-boundary") as error:
        recalculate_p4_system(ctx, p4_state, system_id="SYS-1")

    assert error.value.staged_p4_state is not None
    assert all(
        error.value.staged_p4_state["networks"][network_id]["result_snapshot"][
            "dependency_status"
        ] == "STALE"
        for network_id in ("SUP-1", "RET-1")
    )


def test_recalculate_p4_system_rolls_back_every_network_when_a_later_network_fails(monkeypatch):
    import integration.cad_p4_application as application

    _, ctx, p4_state, _, _, _ = _build_full_project()
    p4_state["system_results"]["SYS-1"] = {
        "system_id": "SYS-1",
        "network_ids": ["RET-1", "SUP-1"],
        "dependency_status": "CURRENT",
        "stale_reason": None,
        "input_fingerprint": "system-input",
        "result_fingerprint": "system-result",
        "fan_boundary": {"fan_id": "FAN-1"},
    }
    original_state = copy.deepcopy(p4_state)
    original_dependencies = copy.deepcopy(ctx.unified_dependencies)
    original_relationships = ctx.project_relationships.to_dict()
    original_rooms = ctx.project_room_service.create_snapshot()
    original_run = application.run_integrated_duct_network
    calls = 0

    def fail_on_second_network(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ValueError("injected second-network failure")
        return original_run(*args, **kwargs)

    monkeypatch.setattr(application, "run_integrated_duct_network", fail_on_second_network)
    with pytest.raises(CadP4ApplicationError, match="injected second-network failure") as error:
        recalculate_p4_system(ctx, p4_state, system_id="SYS-1")

    assert calls == 2
    assert p4_state == original_state
    staged_state = error.value.staged_p4_state
    assert staged_state is not None
    assert all(
        staged_state["networks"][network_id]["result_snapshot"]["dependency_status"] == "STALE"
        for network_id in ("SUP-1", "RET-1")
    )
    assert staged_state["system_results"]["SYS-1"]["dependency_status"] == "STALE"
    assert ctx.unified_dependencies == original_dependencies
    assert ctx.project_relationships.to_dict() == original_relationships
    assert ctx.project_room_service.create_snapshot() == original_rooms

def test_system_fan_boundary_update_stales_every_network_in_that_system():
    _, _, p4_state, _, _, _ = _build_full_project()
    p4_state["system_results"]["SYS-1"] = {
        "system_id": "SYS-1",
        "network_ids": ["RET-1", "SUP-1"],
        "dependency_status": "CURRENT",
        "stale_reason": None,
        "input_fingerprint": "system-input",
        "result_fingerprint": "system-result",
        "fan_boundary": {"fan_id": "OLD-FAN"},
        "calculation_inputs": {
            "fittings_by_network": {
                "SUP-1": [{"fitting_id": "FIT-SUP-1", "air_density_kg_m3": 1.204}],
                "RET-1": [{"fitting_id": "FIT-RET-1", "air_density_kg_m3": 1.204}],
            }
        },
    }
    boundary = FanBoundaryInput(
        fan_id="AHU-SYS-1",
        inlet_reference="return inlet plane",
        outlet_reference="supply outlet plane",
        inlet_velocity_fpm=650.0,
        outlet_velocity_fpm=900.0,
        boundaries_defined=True,
        known_components_complete=True,
        air_density_kg_m3=1.18,
    )
    p4_state["networks"]["SUP-1"]["result_snapshot"]["provenance"]["calculation_inputs"]["fittings"] = [
        {"fitting_id": "FIT-SUP-1", "air_density_kg_m3": 1.204}
    ]
    p4_state["networks"]["RET-1"]["result_snapshot"]["provenance"]["calculation_inputs"]["fittings"] = [
        {"fitting_id": "FIT-RET-1", "air_density_kg_m3": 1.204}
    ]

    affected = update_p4_system_fan_boundary(
        p4_state, system_id="SYS-1", fan_boundary=boundary
    )

    assert affected == ("RET-1", "SUP-1")
    for network_id in affected:
        snapshot = p4_state["networks"][network_id]["result_snapshot"]
        assert snapshot["dependency_status"] == "STALE"
        assert snapshot["provenance"]["calculation_inputs"]["fan_boundary"] == to_primitive(boundary)
        assert all(
            fitting["air_density_kg_m3"] == pytest.approx(1.18)
            for fitting in snapshot["provenance"]["calculation_inputs"]["fittings"]
        )
        assert snapshot["system_fan_boundary_fingerprint"]
    assert p4_state["networks"]["SUP-2"]["result_snapshot"]["dependency_status"] == "CURRENT"
    assert p4_state["system_results"]["SYS-1"]["dependency_status"] == "STALE"
    assert p4_state["system_results"]["SYS-1"]["fan_boundary"] == to_primitive(boundary)
    assert all(
        fitting["air_density_kg_m3"] == pytest.approx(1.18)
        for rows in p4_state["system_results"]["SYS-1"]["calculation_inputs"]["fittings_by_network"].values()
        for fitting in rows
    )


def test_system_fan_boundary_update_fails_without_mutating_incomplete_system():
    _, _, p4_state, _, _, _ = _build_full_project()
    del p4_state["networks"]["RET-1"]["result_snapshot"]["provenance"]["calculation_inputs"]

    expected = copy.deepcopy(p4_state)
    with pytest.raises(ValueError, match="no reproducible calculation-input snapshot"):
        update_p4_system_fan_boundary(
            p4_state,
            system_id="SYS-1",
            fan_boundary=FanBoundaryInput(fan_id="AHU-SYS-1"),
        )
    assert p4_state == expected


def test_return_airflow_update_changes_typed_network_and_stales_snapshot():
    _, _, p4_state, (room_a, _, _), _, _ = _build_full_project()

    network_id = update_p4_return_terminal_airflow(
        p4_state,
        system_id="SYS-1",
        return_grille_id="RG-1",
        airflow_cfm=400.0,
    )

    assert network_id == "RET-1"
    return_record = p4_state["return_terminals"][0]
    assert return_record["return_airflow"] == 400.0
    assert return_record["return_airflow_unit"] == "CFM"
    assert return_record["revision"] == 2
    network_record = p4_state["networks"]["RET-1"]["network"]
    terminal = next(
        row for row in network_record["terminals"]
        if row["terminal_id"] == "TR-1"
    )
    assert terminal["required_airflow_cfm"] == 400.0
    snapshot = p4_state["networks"]["RET-1"]["result_snapshot"]
    assert snapshot["dependency_status"] == "STALE"
    assert room_a.room_id in snapshot["mapped_room_ids"]




def test_individual_return_grille_edit_preserves_other_room_airflow():
    from duct_design.orchestrator import to_primitive

    _, _, p4_state, (room_a, room_b, _), _, _ = _build_full_project()
    return_network = DuctNetwork(
        "RET-1",
        NetworkType.RETURN,
        (
            DuctNode("RGA", NodeType.TERMINAL),
            DuctNode("RGB", NodeType.TERMINAL),
            DuctNode("RJ", NodeType.JUNCTION),
            DuctNode("AHU", NodeType.END),
        ),
        (
            DuctNetworkSegment("RET-A", "RGA", "RJ", 10.0),
            DuctNetworkSegment("RET-B", "RGB", "RJ", 12.0),
            DuctNetworkSegment("RET-MAIN", "RJ", "AHU", 15.0),
        ),
        (
            DuctTerminal("TR-A", "RGA", 350.0, room_a.room_id),
            DuctTerminal("TR-B", "RGB", 450.0, room_b.room_id),
        ),
        "AHU",
        sink_node_id="AHU",
    )
    p4_state["networks"]["RET-1"]["network"] = to_primitive(return_network)
    set_p4_return_terminals(
        p4_state,
        (
            ReturnAirTerminalRecord(
                "RG-A", room_a.room_id, "SYS-1", 350.0,
                terminal_id="TR-A", network_id="RET-1",
            ),
            ReturnAirTerminalRecord(
                "RG-B", room_b.room_id, "SYS-1", 450.0,
                terminal_id="TR-B", network_id="RET-1",
            ),
        ),
    )

    update_p4_return_terminal_airflow(
        p4_state,
        system_id="SYS-1",
        return_grille_id="RG-A",
        airflow_cfm=400.0,
    )

    records = {item["return_grille_id"]: item for item in p4_state["return_terminals"]}
    assert records["RG-A"]["return_airflow_cfm"] == 400.0
    assert records["RG-B"]["return_airflow_cfm"] == 450.0
    terminals = {
        item["terminal_id"]: item
        for item in p4_state["networks"]["RET-1"]["network"]["terminals"]
    }
    assert terminals["TR-A"]["required_airflow_cfm"] == 400.0
    assert terminals["TR-B"]["required_airflow_cfm"] == 450.0
    assert p4_state["networks"]["RET-1"]["result_snapshot"]["dependency_status"] == "STALE"




def test_saved_p4_network_recalculation_failure_restores_context_and_state(monkeypatch):
    import integration.cad_p4_application as cad_p4_application
    from integration.cad_p4_application import CadP4ApplicationError, recalculate_p4_network

    _, ctx, p4_state, _, _, _ = _build_full_project()
    before_state = copy.deepcopy(p4_state)
    before_dependencies = copy.deepcopy(ctx.unified_dependencies)
    before_relationships = ctx.project_relationships

    def fail_calculation(*_args, **_kwargs):
        ctx.unified_dependencies["temporary"] = {"status": "STALE"}
        raise ValueError("deliberate recalculation failure")

    monkeypatch.setattr(
        cad_p4_application, "run_integrated_duct_network", fail_calculation
    )
    with pytest.raises(CadP4ApplicationError, match="deliberate recalculation failure"):
        recalculate_p4_network(ctx, p4_state, network_id="SUP-1")

    assert p4_state == before_state
    assert ctx.unified_dependencies == before_dependencies
    assert ctx.project_relationships is before_relationships


def test_saved_p4_network_recalculation_uses_canonical_state():
    from integration.cad_p4_application import recalculate_p4_network

    _, ctx, p4_state, _, _, _ = _build_full_project()
    before = p4_state["networks"]["SUP-1"]["result_snapshot"]
    calculation_inputs = before["provenance"]["calculation_inputs"]
    assert calculation_inputs["options"]["max_velocity_fpm"] == pytest.approx(1500.0)
    assert calculation_inputs["fan_boundary"]["boundaries_defined"] is False
    assert calculation_inputs["fittings"] == []

    result = recalculate_p4_network(
        ctx,
        p4_state,
        network_id="SUP-1",
    )

    assert result.network.network_id == "SUP-1"
    after = result.p4_state["networks"]["SUP-1"]["result_snapshot"]
    assert after["dependency_status"] == "CURRENT"
    assert after["input_fingerprint"] == before["input_fingerprint"]
    assert p4_state["networks"]["SUP-1"]["result_snapshot"]["dependency_status"] == "CURRENT"



def test_saved_fitting_input_reconstructs_typed_enum_and_geometry_fields():
    from duct_design.fitting.models import (
        CoefficientSource,
        CoefficientValidity,
        FittingCoefficient,
        FittingGeometry,
        FittingInput,
        FittingType,
        ReferenceVelocity,
    )
    from duct_design.orchestrator import to_primitive
    from integration.cad_p4_application import _fitting_input_from_dict

    original = FittingInput(
        fitting_id="FIT-ELBOW-1",
        segment_id="SUP-MAIN",
        fitting_type=FittingType.ELBOW_90_RECTANGULAR,
        airflow_cfm=800.0,
        air_density_kg_m3=1.204,
        coefficient=FittingCoefficient(
            coefficient_id="COEF-ELBOW-1",
            fitting_type=FittingType.ELBOW_90_RECTANGULAR,
            k=0.42,
            reference_velocity=ReferenceVelocity.INLET,
            source=CoefficientSource.USER_SUPPLIED,
            source_reference="Engineering schedule E-01",
            validity=CoefficientValidity.PROVISIONAL,
            standard_uncertainty_k=0.02,
            flow_directions=("FORWARD",),
            source_version="v4.0.0",
            evaluation_unit_system="IP",
            evaluation_inputs=(("W", 12.0), ("H", 10.0)),
            evaluation_input_units=(("W", "in"), ("H", "in")),
            evaluation_outputs=(("Co", 0.42),),
            evaluation_output_units=(("Co", "(Co)"),),
        ),
        geometry=FittingGeometry(
            inlet_width_in=18.0,
            inlet_height_in=12.0,
            angle_deg=90.0,
            radius_in=9.0,
            turning_vane_count=2,
            flow_direction="STRAIGHT",
        ),
        reference_velocity_fpm=900.0,
        air_dynamic_viscosity_pa_s=1.81e-5,
        air_density_standard_uncertainty_kg_m3=0.01,
        reference_velocity_standard_uncertainty_fpm=10.0,
        uncertainties_independent=True,
        distance_along_segment_in=36.0,
    )

    restored = _fitting_input_from_dict(to_primitive(original))
    assert restored == original

def test_legacy_p4_network_without_saved_calculation_inputs_fails_closed():
    from copy import deepcopy
    from integration.cad_p4_application import (
        CadP4ApplicationError,
        recalculate_p4_network,
    )

    _, ctx, p4_state, _, _, _ = _build_full_project()
    legacy_state = deepcopy(p4_state)
    del legacy_state["networks"]["SUP-1"]["result_snapshot"]["provenance"]["calculation_inputs"]

    with pytest.raises(CadP4ApplicationError, match="predates reproducible calculation-input snapshots"):
        recalculate_p4_network(ctx, legacy_state, network_id="SUP-1")



def test_main_return_airflow_handler_updates_canonical_p4_and_marks_dirty():
    import main
    from types import SimpleNamespace

    _, ctx, p4_state, _, _, _ = _build_full_project()
    app = SimpleNamespace()
    app._p4_state = p4_state
    app._unified_dependencies = ctx.unified_dependencies
    app.project_relationships = ctx.project_relationships
    app._equipment_context = lambda: ctx
    app._mark_project_dirty = lambda: setattr(app, "project_dirty", True)
    app.status = SimpleNamespace(setText=lambda value: setattr(app, "status_text", value))
    app.duct_design_page = SimpleNamespace(
        set_project_network_state=lambda state, _relationships=None: setattr(
            app, "rendered_p4_state", state
        )
    )

    assert main.App._on_p4_return_airflow_edit_requested(
        app, "SYS-1", "RG-1", 400.0
    )
    assert app._p4_state["return_terminals"][0]["return_airflow_cfm"] == pytest.approx(400.0)
    assert app._p4_state["networks"]["RET-1"]["result_snapshot"]["dependency_status"] == "STALE"
    assert app.rendered_p4_state is app._p4_state
    assert app.project_dirty is True
    assert "recalculate" in app.status_text.lower()


def test_main_relationship_confirmation_handler_uses_registry_transition():
    import main
    from types import SimpleNamespace
    from integration.project_relationships import RelationshipStatus

    _, ctx, p4_state, _, _, _ = _build_full_project()
    relationship = ctx.project_relationships.relationships[0]
    registry = ctx.project_relationships.with_status(
        relationship.relationship_id,
        RelationshipStatus.STALE,
        stale_reasons=("source_revision_changed",),
        actor="test",
        reason="Simulate a changed CAD source revision.",
    )
    app = main.App.__new__(main.App)
    app.project_relationships = registry
    app._p4_state = p4_state
    app._mark_project_dirty = lambda: setattr(app, "project_dirty", True)
    app._refresh_relationship_diagnostics = lambda validate=False: SimpleNamespace(
        is_valid=True, errors=()
    )
    app.status = SimpleNamespace(setText=lambda value: setattr(app, "status_text", value))
    app.duct_design_page = SimpleNamespace(
        set_project_network_state=lambda state, relationships: setattr(
            app, "rendered_relationships", relationships
        )
    )

    assert main.App._on_p4_relationship_resolution_requested(
        app, relationship.relationship_id
    )
    resolved = app.project_relationships.get(relationship.relationship_id)
    assert resolved.status is RelationshipStatus.RESOLVED
    assert app.rendered_relationships is app.project_relationships
    assert app.project_dirty is True

def test_main_geometry_invalidation_updates_p4_network_snapshots():
    import main

    _, ctx, p4_state, (room_a, _, _), _, _ = _build_full_project()
    app = main.App.__new__(main.App)
    app._p4_state = p4_state
    app._unified_dependencies = ctx.unified_dependencies
    app._equipment_context = lambda: ctx
    app.project_relationships = ctx.project_relationships
    app.duct_design_page = SimpleNamespace(set_project_network_state=lambda state, _relationships=None: setattr(
        app, "rendered_p4_state", state))

    app._invalidate_project_dependency(
        "geometry",
        "Canonical room geometry changed.",
        source_value={"project_room_id": room_a.room_id},
    )

    assert app._p4_state["networks"]["SUP-1"]["result_snapshot"]["dependency_status"] == "STALE"
    assert app._p4_state["networks"]["RET-1"]["result_snapshot"]["dependency_status"] == "STALE"
    assert app.rendered_p4_state is app._p4_state


def test_scoped_invalidation_across_all_15_upstream_events():
    service, ctx, p4_state, (r1, r2, r3), _, _ = _build_full_project()

    # Verify unrelated SYS-2 / r3 / SUP-2 starts CURRENT
    assert p4_state["diffuser_results"][r3.room_id]["dependency_status"] == "CURRENT"
    assert p4_state["networks"]["SUP-2"]["result_snapshot"]["dependency_status"] == "CURRENT"

    # 1-5: Equipment / Indoor / Outdoor / Allocation change on SYS-1 leaves SYS-2 (r3 / SUP-2) CURRENT!
    s_copy = copy.deepcopy(p4_state)
    invalidate_for_equipment_change(
        ctx, s_copy, affected_room_ids=(r1.room_id,), reason="Allocation for r1 changed",
    )
    assert s_copy["diffuser_results"][r1.room_id]["dependency_status"] == "STALE"
    assert s_copy["networks"]["SUP-1"]["result_snapshot"]["dependency_status"] == "STALE"
    assert s_copy["diffuser_results"][r2.room_id]["dependency_status"] == "CURRENT"
    assert s_copy["diffuser_results"][r3.room_id]["dependency_status"] == "CURRENT"
    assert s_copy["networks"]["SUP-2"]["result_snapshot"]["dependency_status"] == "CURRENT"

    # 6-7: Room geometry / mapping change on r1 leaves r2, r3, SUP-2 CURRENT
    s_geom = copy.deepcopy(p4_state)
    service.update_geometry("SYS-1", r1.room_id, ((0.0, 0.0), (6.0, 0.0), (6.0, 5.0), (0.0, 5.0)))
    invalidate_for_room_change(ctx, s_geom, room_id=r1.room_id, source="geometry", reason="Geometry changed")
    assert s_geom["diffuser_results"][r1.room_id]["dependency_status"] == "STALE"
    assert s_geom["networks"]["SUP-1"]["result_snapshot"]["dependency_status"] == "STALE"
    assert s_geom["networks"]["RET-1"]["result_snapshot"]["dependency_status"] == "STALE"
    assert s_geom["networks"]["SUP-2"]["result_snapshot"]["dependency_status"] == "CURRENT"

    # 8-9: Diffuser placement / selection change on r2 leaves r1 diffuser & SUP-2 CURRENT
    s_diff = copy.deepcopy(p4_state)
    invalidate_for_diffuser_change(ctx, s_diff, room_id=r2.room_id, reason="Diffuser selection changed")
    assert s_diff["diffuser_results"][r2.room_id]["dependency_status"] == "STALE"
    assert s_diff["networks"]["SUP-1"]["result_snapshot"]["dependency_status"] == "STALE"
    assert s_diff["diffuser_results"][r1.room_id]["dependency_status"] == "CURRENT"
    assert s_diff["networks"]["SUP-2"]["result_snapshot"]["dependency_status"] == "CURRENT"

    # 10-11: Return placement / airflow change leaves SUPPLY diffusers & SUP-1 & SUP-2 CURRENT!
    s_ret = copy.deepcopy(p4_state)
    invalidate_for_return_change(ctx, s_ret, room_id=r1.room_id, reason="Return airflow changed")
    assert s_ret["networks"]["RET-1"]["result_snapshot"]["dependency_status"] == "STALE"
    assert s_ret["diffuser_results"][r1.room_id]["dependency_status"] == "CURRENT"
    assert s_ret["networks"]["SUP-1"]["result_snapshot"]["dependency_status"] == "CURRENT"
    assert s_ret["networks"]["SUP-2"]["result_snapshot"]["dependency_status"] == "CURRENT"

    # 12-13: Terminal mapping / network topology change on SUP-1 leaves SUP-2 & RET-1 CURRENT
    s_net = copy.deepcopy(p4_state)
    invalidate_for_network_change(ctx, s_net, network_id="SUP-1", reason="Topology changed")
    assert s_net["networks"]["SUP-1"]["result_snapshot"]["dependency_status"] == "STALE"
    assert s_net["networks"]["SUP-2"]["result_snapshot"]["dependency_status"] == "CURRENT"
    assert s_net["networks"]["RET-1"]["result_snapshot"]["dependency_status"] == "CURRENT"

    # 14-15: CAD mapping / geometry revision change on handle H-DIFF-1 marks CAD relationships STALE and scopes to r1/SUP-1
    s_cad = copy.deepcopy(p4_state)
    invalidate_for_cad_change(ctx, s_cad, affected_cad_handles=("H-DIFF-1",), reason="CAD entity moved")
    assert s_cad["diffuser_results"][r1.room_id]["dependency_status"] == "STALE"
    assert s_cad["networks"]["SUP-1"]["result_snapshot"]["dependency_status"] == "STALE"
    assert s_cad["diffuser_results"][r3.room_id]["dependency_status"] == "CURRENT"
    assert s_cad["networks"]["SUP-2"]["result_snapshot"]["dependency_status"] == "CURRENT"
    assert any(
        r.status is RelationshipStatus.STALE and r.cad_handle == "H-DIFF-1"
        for r in ctx.project_relationships.relationships
    )


def test_real_equipment_replacement_and_outdoor_replacement_invalidation():
    service, ctx, p4_state, (r1, r2, r3), _, _ = _build_full_project()
    replace_outdoor_unit(
        ctx, "ODU-1",
        OutdoorUnitPlacement("ODU-1-NEW", 11.0, 2.0, connected_indoor_unit_ids=("IDU-1",)),
        system_id="SYS-1",
    )
    assert service.dependency_state(r1.room_id)["duct"]["status"] == "STALE"
    assert service.dependency_state(r3.room_id)["duct"]["status"] == "CURRENT"

    replace_equipment_selection(
        ctx, _sel(r1.room_id, "SYS-1", sel_id="SEL-1B", eq_id="EQ-1B", cfm=1005.0),
        indoor_unit_id="IDU-1B",
        outdoor_component_id="ODU-1-NEW",
        served_room_ids=(r1.room_id, r2.room_id),
    )
    assert service.dependency_state(r1.room_id)["diffuser"]["status"] == "STALE"
    assert service.dependency_state(r2.room_id)["diffuser"]["status"] == "STALE"
    assert service.dependency_state(r3.room_id)["diffuser"]["status"] == "CURRENT"

    remove_equipment_selection(ctx, "SYS-1")
    assert "SYS-1" not in ctx.cart
    assert service.dependency_state(r1.room_id)["equipment"]["status"] == "STALE"
    assert service.dependency_state(r3.room_id)["equipment"]["status"] == "CURRENT"


def test_indoor_unit_placement_change_invalidates_room_and_both_air_circuits():
    from integration.p4_dependency_coordinator import (
        invalidate_for_indoor_unit_placement_change,
    )

    service, ctx, p4_state, (r1, r2, r3), _, _ = _build_full_project()
    affected = invalidate_for_indoor_unit_placement_change(
        ctx,
        p4_state,
        room_id=r1.room_id,
        reason="Indoor Unit position or orientation changed.",
        source_value={
            "room_id": r1.room_id,
            "indoor_unit_id": "IDU-1",
            "x_m": 3.0,
            "y_m": 2.0,
            "rotation_deg": 90.0,
        },
    )

    assert affected == {"SUP-1", "RET-1"}
    assert p4_state["diffuser_results"][r1.room_id]["dependency_status"] == "STALE"
    assert p4_state["networks"]["SUP-1"]["result_snapshot"]["dependency_status"] == "STALE"
    assert p4_state["networks"]["RET-1"]["result_snapshot"]["dependency_status"] == "STALE"
    assert p4_state["diffuser_results"][r2.room_id]["dependency_status"] == "CURRENT"
    assert p4_state["diffuser_results"][r3.room_id]["dependency_status"] == "CURRENT"
    assert p4_state["networks"]["SUP-2"]["result_snapshot"]["dependency_status"] == "CURRENT"

    room_dependencies = service.dependency_state(r1.room_id)
    assert room_dependencies["equipment"]["status"] == "CURRENT"
    assert room_dependencies["diffuser"]["status"] == "STALE"
    assert room_dependencies["duct"]["status"] == "STALE"
    assert service.dependency_state(r2.room_id)["duct"]["status"] == "CURRENT"


def test_stale_results_blocked_from_export_and_quarantined_in_report(tmp_path):
    service, ctx, p4_state, (r1, _, _), _, (out_s1, _, _) = _build_full_project()

    stale_calc = replace(
        out_s1.engineering_result,
        dependency_status="STALE",
        dependency_reason="Indoor unit replaced",
    )
    with pytest.raises(ValueError, match="Cannot export STALE engineering result"):
        export_engineering_report(stale_calc, tmp_path / "blocked.pdf")

    invalidate_for_equipment_change(
        ctx, p4_state, affected_room_ids=(r1.room_id,), reason="Equipment airflow changed",
    )
    doc = create_project_document(
        ctx.cart, _settings(),
        systems=[{"system_id": "SYS-1", "name": "SYS-1"}, {"system_id": "SYS-2", "name": "SYS-2"}],
        selections=list(ctx.confirmed_selections.values()),
        engineering_data={
            "unified_dependencies": ctx.unified_dependencies,
            "unified_room_registry": service.to_dict(),
            "project_components": ctx.project_components,
            "project_relationships": ctx.project_relationships.to_dict(),
            "p4_state": p4_state,
        },
    )
    _, rows, _ = project_report_table(doc)
    assert any(r[0] == "Blocked / Stale Results" and "Diffuser:" + r1.room_id in r[1] for r in rows)
    assert not any(r[0] == "P4 Diffuser Selection" and r[1] == r1.room_id for r in rows)

    with pytest.raises(ValueError, match="Refusing to export project report containing stale or invalid results"):
        export_project_report(doc, tmp_path / "blocked-project.md")


def test_full_p4_save_reopen_legacy_malformed_and_app_rollback(tmp_path, monkeypatch):
    service, ctx, p4_state, (r1, r2, r3), _, (out_s1, _, out_r1) = _build_full_project()
    doc = create_project_document(
        ctx.cart, _settings(),
        systems=[
            {"system_id": "SYS-1", "name": "SYS-1", "total_btu": 36000.0, "sensible_btu": 28000.0, "cfm": 896.0, "heating_btu": 0.0, "esp": 0.25, "status": "Added", "model": "53QDMT60-518"},
            {"system_id": "SYS-2", "name": "SYS-2", "total_btu": 24000.0, "sensible_btu": 18000.0, "cfm": 500.0, "heating_btu": 0.0, "esp": 0.25, "status": "Added", "model": "53QDMT60-518"},
        ],
        project_name="Full P4",
        selections=list(ctx.confirmed_selections.values()),
        engineering_data={
            "unified_dependencies": ctx.unified_dependencies,
            "unified_room_registry": service.to_dict(),
            "project_components": ctx.project_components,
            "project_relationships": ctx.project_relationships.to_dict(),
            "p4_state": p4_state,
        },
    )
    path = tmp_path / "full-p4.ductdx"
    save_project(path, doc)
    loaded = load_project(path)
    restored_p4 = restore_p4_state(loaded)
    assert len(restored_p4["airflow_allocations"]) == 3
    assert len(restored_p4["return_terminals"]) == 1
    assert restored_p4["diffuser_results"][r1.room_id]["input_fingerprint"]
    assert restored_p4["networks"]["SUP-1"]["result_snapshot"]["input_fingerprint"] == out_s1.input_fingerprint
    assert restored_p4["networks"]["RET-1"]["result_snapshot"]["input_fingerprint"] == out_r1.input_fingerprint
    assert (
        restored_p4["networks"]["SUP-1"]["result_snapshot"]["provenance"]["calculation_inputs"]
        == p4_state["networks"]["SUP-1"]["result_snapshot"]["provenance"]["calculation_inputs"]
    )
    assert restore_project_components(loaded)["outdoor_units"][0]["connected_indoor_unit_ids"] == ["IDU-1"]
    assert len(restore_selections(loaded)) == 2
    assert len(restore_project_relationships(loaded).relationships) > 0

    # Legacy compatibility: no p4_state, no fabricated provenance
    legacy_doc = create_project_document({}, _settings(), systems=[], project_name="Legacy")
    assert restore_p4_state(legacy_doc) == empty_p4_state()

    # Malformed P4 payloads rejected
    bad_unit_doc = copy.deepcopy(doc)
    bad_unit_doc["engineering_data"]["p4_state"]["airflow_allocations"][0]["airflow_unit"] = "bogus"
    with pytest.raises(ProjectFileError, match="airflow_allocations"):
        create_project_document(
            ctx.cart, _settings(), systems=[{"system_id": "SYS-1"}, {"system_id": "SYS-2"}],
            engineering_data=bad_unit_doc["engineering_data"],
        )

    bad_ret_doc = copy.deepcopy(doc)
    bad_ret_doc["engineering_data"]["p4_state"]["return_terminals"][0]["return_airflow"] = -10
    with pytest.raises(ProjectFileError, match="return_terminals"):
        create_project_document(
            ctx.cart, _settings(), systems=[{"system_id": "SYS-1"}, {"system_id": "SYS-2"}],
            engineering_data=bad_ret_doc["engineering_data"],
        )

    # Failed App.open_project restoration rolls back _p4_state cleanly
    import main

    QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "critical", staticmethod(lambda *a, **k: QMessageBox.Ok))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.No))
    window = main.App()
    try:
        assert window.open_project(str(path)) is True
        assert len(window._p4_state["airflow_allocations"]) == 3

        broken_path = tmp_path / "broken-p4.ductdx"
        broken_doc = copy.deepcopy(doc)
        broken_doc["engineering_data"]["p4_state"]["networks"]["SUP-1"]["network"]["network_type"] = "INVALID"
        broken_path.write_text(__import__("json").dumps(broken_doc), encoding="utf-8")
        assert window.open_project(str(broken_path)) is False
        assert len(window._p4_state["airflow_allocations"]) == 3
    finally:
        window._shutdown_accepted = True
        window.close()

def test_main_return_mapping_handler_persists_relationships_and_stales_network(monkeypatch):
    import main
    from types import SimpleNamespace
    import integration.referential_integrity as integrity_module

    _, ctx, p4_state, (room_a, _, _), _, _ = _build_full_project()
    raw_record = p4_state["return_terminals"][0]
    raw_record["network_id"] = None
    raw_record["terminal_id"] = None
    registry = ctx.project_relationships
    for relationship in tuple(registry.relationships):
        if (
            relationship.air_terminal_id == "RG-1"
            or relationship.terminal_id == "TR-1"
            or relationship.network_id == "RET-1"
        ):
            registry = registry.without(relationship.relationship_id)
    ctx.project_relationships = registry

    monkeypatch.setattr(
        integrity_module,
        "validate_project_relationships",
        lambda **_kwargs: SimpleNamespace(is_valid=True, errors=()),
    )
    app = main.App.__new__(main.App)
    app._p4_state = p4_state
    app._unified_dependencies = ctx.unified_dependencies
    app.project_relationships = registry
    app._equipment_context = lambda: ctx
    app._relationship_validation_context = lambda: {}
    app._mark_project_dirty = lambda: setattr(app, "project_dirty", True)
    app._refresh_relationship_diagnostics = lambda: None
    app.status = SimpleNamespace(setText=lambda value: setattr(app, "status_text", value))
    app.duct_design_page = SimpleNamespace(
        set_project_network_state=lambda state, relationships: setattr(
            app, "rendered_state", (state, relationships)
        )
    )

    assert main.App._on_p4_return_mapping_requested(
        app, "SYS-1", "RG-1", "RET-1", "TR-1"
    )
    mapped = app._p4_state["return_terminals"][0]
    assert mapped["network_id"] == "RET-1"
    assert mapped["terminal_id"] == "TR-1"
    assert app._p4_state["networks"]["RET-1"]["result_snapshot"]["dependency_status"] == "STALE"
    assert any(
        rel.air_terminal_id == "RG-1"
        for rel in app.project_relationships.relationships
    )
    assert app.rendered_state[0] is app._p4_state
    assert app.project_dirty is True

def test_main_removes_missing_cad_terminal_mapping_and_stales_network(monkeypatch):
    import main
    from types import SimpleNamespace
    from integration.project_relationships import RelationshipStatus

    _, ctx, p4_state, _, _, _ = _build_full_project()
    relationship = next(
        rel for rel in ctx.project_relationships.relationships
        if rel.air_terminal_id == "DIFF-1" and rel.relationship_type.value.upper() == "ROOM_TERMINAL"
    )
    ctx.project_relationships = ctx.project_relationships.with_status(
        relationship.relationship_id,
        RelationshipStatus.STALE,
        stale_reasons=("source_entity_missing_from_revision",),
        actor="test",
        reason="The source CAD entity was removed.",
    )
    monkeypatch.setattr(main.QMessageBox, "question", lambda *_args, **_kwargs: main.QMessageBox.Yes)
    app = main.App.__new__(main.App)
    app._p4_state = p4_state
    app._unified_dependencies = ctx.unified_dependencies
    app.project_relationships = ctx.project_relationships
    app._equipment_context = lambda: ctx
    app._mark_project_dirty = lambda: setattr(app, "project_dirty", True)
    app._refresh_relationship_diagnostics = lambda: None
    app.status = SimpleNamespace(setText=lambda value: setattr(app, "status_text", value))
    app.duct_design_page = SimpleNamespace(
        set_project_network_state=lambda state, relationships: setattr(
            app, "rendered_state", (state, relationships)
        )
    )

    assert main.App._on_p4_relationship_removal_requested(
        app, relationship.relationship_id
    )
    assert app.project_relationships.get(relationship.relationship_id) is None
    assert app._p4_state["networks"]["SUP-1"]["result_snapshot"]["dependency_status"] == "STALE"
    assert app.rendered_state[0] is app._p4_state
    assert app.project_dirty is True



def test_recalculation_persists_typed_fitting_inputs(tmp_path):
    from duct_design.fitting.models import (
        CoefficientSource,
        CoefficientValidity,
        FittingCoefficient,
        FittingGeometry,
        FittingInput,
        FittingType,
        ReferenceVelocity,
    )
    from integration.cad_p4_application import recalculate_p4_network

    service, ctx, p4_state, _, _, _ = _build_full_project()
    segment_id = p4_state["networks"]["SUP-1"]["network"]["segments"][0]["segment_id"]
    fitting_type = FittingType.ELBOW_90_RECTANGULAR
    fitting = FittingInput(
        fitting_id="FIT-ASHRAE-01",
        segment_id=segment_id,
        fitting_type=fitting_type,
        airflow_cfm=896.0,
        air_density_kg_m3=1.204,
        coefficient=FittingCoefficient(
            coefficient_id="ASHRAE-TST-1-Co",
            fitting_type=fitting_type,
            k=0.42,
            reference_velocity=ReferenceVelocity.INLET,
            source=CoefficientSource.CATALOG_REFERENCE,
            source_reference="ASHRAE Duct Fitting Database vtest-1, TST-1, output Co",
            validity=CoefficientValidity.PROVISIONAL,
            source_document="ASHRAE Duct Fitting Database",
            coefficient_definition="Co",
            source_version="test-1",
            evaluation_unit_system="IP",
            evaluation_inputs=(("W", 12.0), ("H", 12.0)),
            evaluation_input_units=(("W", "in"), ("H", "in")),
            evaluation_outputs=(("Co", 0.42),),
            evaluation_output_units=(("Co", "(Co)"),),
        ),
        geometry=FittingGeometry(inlet_width_in=12.0, inlet_height_in=12.0),
    )

    result = recalculate_p4_network(
        ctx,
        p4_state,
        network_id="SUP-1",
        fittings=(fitting,),
    )

    snapshot = result.p4_state["networks"]["SUP-1"]["result_snapshot"]
    saved = snapshot["provenance"]["calculation_inputs"]["fittings"]
    assert len(saved) == 1
    assert saved[0]["fitting_id"] == "FIT-ASHRAE-01"
    assert saved[0]["coefficient"]["validity"] == "PROVISIONAL"
    assert saved[0]["coefficient"]["source"] == "CATALOG_REFERENCE"
    assert saved[0]["coefficient"]["source_version"] == "test-1"
    assert saved[0]["coefficient"]["evaluation_inputs"] == [
        ["W", 12.0], ["H", 12.0]
    ]
    assert saved[0]["coefficient"]["evaluation_input_units"] == [
        ["W", "in"], ["H", "in"]
    ]
    assert snapshot["fitting_results"][0]["fitting_id"] == "FIT-ASHRAE-01"

    document = create_project_document(
        ctx.cart,
        _settings(),
        systems=[
            {"system_id": "SYS-1", "name": "SYS-1"},
            {"system_id": "SYS-2", "name": "SYS-2"},
        ],
        project_name="P4 Fitting Density Round Trip",
        selections=list(ctx.confirmed_selections.values()),
        engineering_data={
            "unified_dependencies": ctx.unified_dependencies,
            "unified_room_registry": service.to_dict(),
            "project_components": ctx.project_components,
            "project_relationships": ctx.project_relationships.to_dict(),
            "p4_state": result.p4_state,
        },
    )
    path = tmp_path / "p4-fitting-density.ductdx"
    save_project(path, document)
    restored = restore_p4_state(load_project(path))
    restored_inputs = restored["networks"]["SUP-1"]["result_snapshot"][
        "provenance"
    ]["calculation_inputs"]
    assert restored_inputs["fan_boundary"]["air_density_kg_m3"] == pytest.approx(1.204)
    assert restored_inputs["fittings"][0]["air_density_kg_m3"] == pytest.approx(1.204)


def test_main_fitting_editor_handler_persists_inputs_transactionally():
    import main
    from types import SimpleNamespace
    from duct_design.fitting.models import (
        CoefficientSource,
        CoefficientValidity,
        FittingCoefficient,
        FittingGeometry,
        FittingInput,
        FittingType,
        ReferenceVelocity,
    )

    _, ctx, p4_state, _, _, _ = _build_full_project()
    segment_id = p4_state["networks"]["SUP-1"]["network"]["segments"][0]["segment_id"]
    fitting_type = FittingType.ELBOW_90_RECTANGULAR
    fitting = FittingInput(
        fitting_id="FIT-HANDLER-01",
        segment_id=segment_id,
        fitting_type=fitting_type,
        airflow_cfm=896.0,
        air_density_kg_m3=1.204,
        coefficient=FittingCoefficient(
            coefficient_id="ASHRAE-HANDLER-01",
            fitting_type=fitting_type,
            k=0.35,
            reference_velocity=ReferenceVelocity.INLET,
            source=CoefficientSource.CATALOG_REFERENCE,
            source_reference="ASHRAE Duct Fitting Database vtest-1",
            validity=CoefficientValidity.PROVISIONAL,
        ),
        geometry=FittingGeometry(inlet_width_in=12.0, inlet_height_in=12.0),
    )
    app = main.App.__new__(main.App)
    app._p4_state = p4_state
    app.project_relationships = ctx.project_relationships
    app._unified_dependencies = ctx.unified_dependencies
    app._equipment_context = lambda: ctx
    app._current_cad_drawing_contexts = lambda: ()
    app._mark_project_dirty = lambda: setattr(app, "project_dirty", True)
    app._refresh_relationship_diagnostics = lambda: None
    app.status = SimpleNamespace(setText=lambda value: setattr(app, "status_text", value))
    app.duct_design_page = SimpleNamespace(
        set_project_network_state=lambda state, _relationships: setattr(
            app, "rendered_p4_state", state
        )
    )

    assert main.App._on_p4_fitting_inputs_edit_requested(
        app, "SUP-1", (fitting,)
    )
    saved = app._p4_state["networks"]["SUP-1"]["result_snapshot"][
        "provenance"
    ]["calculation_inputs"]["fittings"]
    assert saved[0]["fitting_id"] == "FIT-HANDLER-01"
    assert app.rendered_p4_state is app._p4_state
    assert app.project_dirty is True
    assert "Saved 1 typed fitting input" in app.status_text


def test_gate31_indoor_unit_move_invalidates_both_circuits_without_rewriting_identity():
    """A physical placement edit invalidates dependent results, not equipment ownership."""
    service, ctx, p4_state, (r1, r2, r3), _, _ = _build_full_project()
    relationships_before = ctx.project_relationships.to_dict()
    room_ownership_before = tuple(
        (rel.room_id, rel.indoor_unit_id, rel.system_id)
        for rel in ctx.project_relationships.for_room(r1.room_id)
        if rel.relationship_type.value == "room_indoor_unit"
    )
    assert room_ownership_before

    from integration.p4_dependency_coordinator import (
        invalidate_for_indoor_unit_placement_change,
    )

    affected = invalidate_for_indoor_unit_placement_change(
        ctx,
        p4_state,
        room_id=r1.room_id,
        reason="Room Designer Indoor Unit position changed.",
        source_value={
            "canonical_room_id": r1.room_id,
            "indoor_unit_id": room_ownership_before[0][1],
            "x_m": 4.25,
            "y_m": 2.5,
            "rotation_deg": 90.0,
        },
    )

    assert affected == {"SUP-1", "RET-1"}
    assert p4_state["networks"]["SUP-1"]["result_snapshot"]["dependency_status"] == "STALE"
    assert p4_state["networks"]["RET-1"]["result_snapshot"]["dependency_status"] == "STALE"
    assert p4_state["networks"]["SUP-2"]["result_snapshot"]["dependency_status"] == "CURRENT"
    assert ctx.project_relationships.to_dict() == relationships_before
    assert tuple(
        (rel.room_id, rel.indoor_unit_id, rel.system_id)
        for rel in ctx.project_relationships.for_room(r1.room_id)
        if rel.relationship_type.value == "room_indoor_unit"
    ) == room_ownership_before
    assert service.dependency_state(r2.room_id)["duct"]["status"] == "CURRENT"
    assert service.dependency_state(r3.room_id)["duct"]["status"] == "CURRENT"


def test_gate32_equipment_identity_replacement_updates_room_indoor_unit_links():
    """Changing the confirmed Indoor Unit identity replaces, rather than duplicates, its link."""
    service, ctx, _p4_state, (r1, r2, _r3), _, _ = _build_full_project()

    from integration.equipment_cart_integration import replace_equipment_selection

    replace_equipment_selection(
        ctx,
        _sel(r1.room_id, "SYS-1", sel_id="SEL-G32", eq_id="EQ-G32", cfm=1005.0),
        indoor_unit_id="IDU-G32",
        outdoor_component_id="ODU-1",
        served_room_ids=(r1.room_id, r2.room_id),
    )

    old_links = [
        rel for rel in ctx.project_relationships.for_indoor_unit("IDU-1")
        if rel.relationship_type.value == "room_indoor_unit"
    ]
    new_links = [
        rel for rel in ctx.project_relationships.for_indoor_unit("IDU-G32")
        if rel.relationship_type.value == "room_indoor_unit"
    ]
    assert old_links == []
    assert len(new_links) == 2
    assert {rel.room_id for rel in new_links} == {r1.room_id, r2.room_id}
    assert {rel.system_id for rel in new_links} == {"SYS-1"}
    assert service.dependency_state(r1.room_id)["diffuser"]["status"] == "STALE"


def test_gate3_persistence_roundtrip_keeps_room_equipment_relationship_and_p4_consistent(tmp_path):
    service, ctx, p4_state, (r1, _r2, _r3), _, (out_s1, _, _out_r1) = _build_full_project()
    doc = create_project_document(
        ctx.cart,
        _settings(),
        systems=[
            {"system_id": "SYS-1", "name": "SYS-1"},
            {"system_id": "SYS-2", "name": "SYS-2"},
        ],
        project_name="Gate 3 cross-object roundtrip",
        selections=list(ctx.confirmed_selections.values()),
        engineering_data={
            "unified_dependencies": ctx.unified_dependencies,
            "unified_room_registry": service.to_dict(),
            "project_components": ctx.project_components,
            "project_relationships": ctx.project_relationships.to_dict(),
            "p4_state": p4_state,
        },
    )
    path = tmp_path / "gate3-cross-object.ductdx"
    save_project(path, doc)
    loaded = load_project(path)

    restored_cart, _, _, _ = restore_project_state(loaded)
    restored_rooms = ProjectRoomService()
    restored_rooms.restore_dict(
        restore_room_registry(loaded), project_key="PROJ-P44"
    )
    restored_relationships = restore_project_relationships(loaded)
    restored_components = restore_project_components(loaded)
    restored_p4 = restore_p4_state(loaded)

    indoor_id = restored_cart["SYS-1"]["indoor_unit_id"]
    assert indoor_id == "IDU-1"
    assert restored_rooms.find_room(r1.room_id) is not None
    assert restored_rooms.is_ready_for_calculation(r1.room_id)
    ownership = [
        rel for rel in restored_relationships.for_indoor_unit(indoor_id)
        if rel.relationship_type.value == "room_indoor_unit"
    ]
    assert {rel.room_id for rel in ownership} == {r1.room_id, _r2.room_id}
    assert restored_components["outdoor_units"][0]["connected_indoor_unit_ids"] == ["IDU-1"]
    assert restored_p4["networks"]["SUP-1"]["result_snapshot"]["input_fingerprint"] == out_s1.input_fingerprint
    assert restored_p4["networks"]["SUP-1"]["result_snapshot"]["dependency_status"] == "CURRENT"


def test_stale_network_snapshot_remains_blocked_after_save_reopen(tmp_path):
    service, ctx, p4_state, (r1, _r2, _r3), _, _ = _build_full_project()
    invalidate_for_equipment_change(
        ctx,
        p4_state,
        affected_room_ids=(r1.room_id,),
        reason="Confirmed equipment input changed.",
    )
    assert p4_state["networks"]["SUP-1"]["result_snapshot"]["dependency_status"] == "STALE"

    doc = create_project_document(
        ctx.cart,
        _settings(),
        systems=[
            {"system_id": "SYS-1", "name": "SYS-1"},
            {"system_id": "SYS-2", "name": "SYS-2"},
        ],
        project_name="Stale P4 reload",
        engineering_data={
            "unified_dependencies": ctx.unified_dependencies,
            "unified_room_registry": service.to_dict(),
            "project_components": ctx.project_components,
            "project_relationships": ctx.project_relationships.to_dict(),
            "p4_state": p4_state,
        },
    )
    path = tmp_path / "stale-p4-reload.ductdx"
    save_project(path, doc)
    restored = load_project(path)
    restored_p4 = restore_p4_state(restored)

    assert restored_p4["networks"]["SUP-1"]["result_snapshot"]["dependency_status"] == "STALE"
    _, rows, _ = project_report_table(restored)
    assert any(
        row[0] == "Blocked / Stale Results" and "Network:SUP-1" in row[1]
        for row in rows
    )
    assert not any(
        row[0] == "P4 Duct Network Calculations" and row[1] == "SUP-1"
        for row in rows
    )

