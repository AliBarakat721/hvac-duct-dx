"""P4.3 tests: Diffuser, independent return, terminal identity, and duct network integration."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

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
from equipment_selection.persistence import ConfirmedSelection
from integration.airflow_allocation import (
    AirflowAllocationRecord,
    apply_room_airflow_allocations,
    resolve_room_allocation_records,
)
from integration.dependency_invalidation import default_dependency_graph
from integration.duct_network_integration import (
    DuctNetworkIntegrationError,
    ReturnAirTerminalRecord,
    _canonical_room_dimensions,
    map_terminal_to_network,
    run_integrated_duct_network,
    run_room_diffuser_selection as _run_room_diffuser_selection_impl,
    validate_return_air_terminals,
)
from integration.equipment_cart_integration import (
    ProjectEquipmentContext,
    confirm_equipment_selection,
)
from integration.project_relationships import (
    AirTerminalKind,
    ProjectRelationshipRegistry,
)
from integration.project_room_service import ProjectRoomService, RoomCandidate
from integration.referential_integrity import CadDrawingContext
from room_engineering import RoomEngineering


SQ_A = ((0.0, 0.0), (5.0, 0.0), (5.0, 5.0), (0.0, 5.0))
SQ_B = ((8.0, 0.0), (13.0, 0.0), (13.0, 5.0), (8.0, 5.0))


from tests.diffuser_test_support import approved_test_diffuser_service


def _run_room_diffuser_selection(*args, **kwargs):
    kwargs.setdefault("diffuser_service", approved_test_diffuser_service())
    return _run_room_diffuser_selection_impl(*args, **kwargs)


def test_missing_canonical_ceiling_height_preserves_only_horizontal_dimensions():
    room = SimpleNamespace(
        exterior_polygon_m=((0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)),
        ceiling_height_m=None,
    )
    dimensions, mounting_height = _canonical_room_dimensions(room, "ROOM-1")
    assert dimensions == pytest.approx((5.0, 4.0))
    assert mounting_height is None

    room.ceiling_height_m = 3.1
    dimensions, mounting_height = _canonical_room_dimensions(room, "ROOM-1")
    assert dimensions == pytest.approx((5.0, 4.0, 3.1))
    assert mounting_height == pytest.approx(3.1)

    room.ceiling_height_m = float("nan")
    with pytest.raises(DuctNetworkIntegrationError, match="invalid ceiling height"):
        _canonical_room_dimensions(room, "ROOM-1")


def _setup():
    service = ProjectRoomService()
    service.set_project_context("PROJ-1")
    room_a, room_b = service.accept(
        "SYS-1",
        [
            RoomCandidate("CAD-A", "Office A", SQ_A, source_drawing="plan.dxf", source_identifiers={"handle": "RA"}),
            RoomCandidate("CAD-B", "Office B", SQ_B, source_drawing="plan.dxf", source_identifiers={"handle": "RB"}),
        ],
    ).accepted
    for idx, room in enumerate((room_a, room_b), start=1):
        hap = RoomEngineering(
            room_id=f"HAP-{idx}", room_name=room.name, system_id="SYS-1", validation_status="passed",
        )
        service.confirm_source_mapping(
            room.room_id, "hap", hap.room_id, source_name=hap.room_name,
            source_system_id="SYS-1", actor="Reviewer", reason="Confirmed",
            engineering=hap.to_dict(),
        )
        service.approve(room.room_id, actor="Reviewer", reason="Approved")

    ctx = ProjectEquipmentContext(
        cart={},
        confirmed_selections={},
        project_components={"outdoor_units": []},
        project_relationships=ProjectRelationshipRegistry.empty(project_key="PROJ-1"),
        project_room_service=service,
        unified_dependencies=default_dependency_graph(),
        project_key="PROJ-1",
    )
    sel = ConfirmedSelection(
        selection_id="SEL-1",
        room_id=room_a.room_id,
        room_name="Office A",
        system_id="SYS-1",
        quantity=1,
        catalog_id="qdmt",
        catalog_version="1",
        catalog_name="QDMT",
        catalog_sha256="sha",
        manufacturer="Carrier",
        model="53QDMT60-518",
        equipment_id="EQ-1",
        category="duct_split",
        required_total_capacity_btuh=36000.0,
        required_sensible_capacity_btuh=28000.0,
        required_heating_capacity_btuh=None,
        required_airflow_cfm=992.0,
        catalog_total_capacity_btuh=45920.0,
        catalog_sensible_capacity_btuh=36075.0,
        catalog_airflow_cfm=992.0,
        catalog_max_esp_inwg=0.4,
        available_esp_inwg=0.25,
        status="compatible",
        warnings=(),
        ranking_explanation="ok",
        policy_version="phase3-policy-1",
        confirmed_at_utc="2026-12-08T00:00:00Z",
        confirmed_by="user",
        available_esp_provenance={
            "status": "VERIFIED_CATALOG_OPERATING_POINT",
            "value_inwg": 0.25,
            "airflow_cfm": 992.0,
            "catalog_id": "qdmt",
            "catalog_version": "1",
            "catalog_sha256": "sha",
        },
    )
    confirm_equipment_selection(
        ctx, sel, indoor_unit_id="IDU-1", served_room_ids=(room_a.room_id, room_b.room_id),
    )
    allocs = [
        AirflowAllocationRecord(
            "EQ-1", room_a.room_id, 396.0, "CFM", system_id="SYS-1",
            indoor_unit_id="IDU-1", room_required_airflow_cfm=380.0,
        ),
        AirflowAllocationRecord(
            "EQ-1", room_b.room_id, 500.0, "CFM", system_id="SYS-1",
            indoor_unit_id="IDU-1", room_required_airflow_cfm=500.0,
        ),
    ]
    apply_room_airflow_allocations(ctx, allocs)
    return service, ctx, room_a, room_b, allocs


def _supply_network(room_a_id: str, room_b_id: str, *, flow_a: float = 396.0, flow_b: float = 500.0):
    return DuctNetwork(
        "SUP-NET-1",
        NetworkType.SUPPLY,
        (
            DuctNode("SRC", NodeType.SOURCE),
            DuctNode("J1", NodeType.JUNCTION),
            DuctNode("NA", NodeType.TERMINAL),
            DuctNode("NB", NodeType.TERMINAL),
        ),
        (
            DuctNetworkSegment("MAIN", "SRC", "J1", 20.0),
            DuctNetworkSegment("BR-A", "J1", "NA", 15.0),
            DuctNetworkSegment("BR-B", "J1", "NB", 18.0),
        ),
        (
            DuctTerminal("TERM-SUP-A", "NA", flow_a, room_a_id),
            DuctTerminal("TERM-SUP-B", "NB", flow_b, room_b_id),
        ),
        "SRC",
        source_airflow_cfm=flow_a + flow_b,
    )


def _return_network(room_a_id: str, room_b_id: str, *, flow_a: float = 320.0, flow_b: float = 450.0):
    return DuctNetwork(
        "RET-NET-1",
        NetworkType.RETURN,
        (
            DuctNode("RGA", NodeType.TERMINAL),
            DuctNode("RGB", NodeType.TERMINAL),
            DuctNode("RJ", NodeType.JUNCTION),
            DuctNode("AHU-RET", NodeType.END),
        ),
        (
            DuctNetworkSegment("RET-BR-A", "RGA", "RJ", 12.0),
            DuctNetworkSegment("RET-BR-B", "RGB", "RJ", 14.0),
            DuctNetworkSegment("RET-MAIN", "RJ", "AHU-RET", 20.0),
        ),
        (
            DuctTerminal("TERM-RET-A", "RGA", flow_a, room_a_id),
            DuctTerminal("TERM-RET-B", "RGB", flow_b, room_b_id),
        ),
        "AHU-RET",
        sink_node_id="AHU-RET",
    )


def _options():
    return DuctDesignOptions(
        max_velocity_fpm=1500.0,
        max_friction_inwg_100ft=0.5,
        min_width_in=8.0,
        max_width_in=48.0,
        min_height_in=8.0,
        max_height_in=24.0,
    )


def test_confirmed_equipment_to_diffuser_to_supply_and_independent_return_networks():
    service, ctx, room_a, room_b, allocs = _setup()

    diff_a = _run_room_diffuser_selection(
        ctx, allocs[0], all_allocations=allocs, room_required_airflow_cfm=380.0,
        diffuser_placements=[{"id": "DIFF-A1", "canonical_room_id": room_a.room_id, "geometry_revision": room_a.geometry_revision}],
        family="CCD-supply", max_pressure_drop_inwg=0.1,
    )
    diff_b = _run_room_diffuser_selection(
        ctx, allocs[1], all_allocations=allocs, room_required_airflow_cfm=500.0,
        diffuser_placements=[{"id": "DIFF-B1", "canonical_room_id": room_b.room_id, "geometry_revision": room_b.geometry_revision}],
        family="CCD-supply", max_pressure_drop_inwg=0.1,
    )

    assert diff_a.room_required_airflow_cfm == pytest.approx(380.0)
    assert diff_a.equipment_available_airflow_cfm == pytest.approx(992.0)
    assert diff_a.allocated_room_airflow_cfm == pytest.approx(396.0)
    assert diff_a.diffuser_design_airflow_cfm == pytest.approx(396.0)
    assert diff_a.selected_diffuser_rated_airflow_cfm is not None
    assert diff_a.selected_diffuser_rated_airflow_cfm + 1.0 >= 396.0
    assert diff_a.diffuser_result.pressure_drop_inwg <= 0.1
    assert diff_a.placement_quantity_status == "matched"
    assert diff_b.diffuser_result.pressure_drop_inwg <= 0.1

    sup_net = _supply_network(room_a.room_id, room_b.room_id)
    map_terminal_to_network(
        ctx, air_terminal_id="DIFF-A1", air_terminal_kind=AirTerminalKind.DIFFUSER,
        project_room_id=room_a.room_id, system_id="SYS-1", terminal_id="TERM-SUP-A",
        network=sup_net, node_id="NA",
    )
    map_terminal_to_network(
        ctx, air_terminal_id="DIFF-B1", air_terminal_kind=AirTerminalKind.DIFFUSER,
        project_room_id=room_b.room_id, system_id="SYS-1", terminal_id="TERM-SUP-B",
        network=sup_net, node_id="NB",
    )

    # Independent return air: 320 + 450 = 770 CFM (intentionally != 896 CFM supply!)
    ret_net = _return_network(room_a.room_id, room_b.room_id, flow_a=320.0, flow_b=450.0)
    ret_records = (
        ReturnAirTerminalRecord("RET-A1", room_a.room_id, "SYS-1", 320.0, "CFM", terminal_id="TERM-RET-A", network_id="RET-NET-1"),
        ReturnAirTerminalRecord("RET-B1", room_b.room_id, "SYS-1", 450.0, "CFM", terminal_id="TERM-RET-B", network_id="RET-NET-1"),
    )
    map_terminal_to_network(
        ctx, air_terminal_id="RET-A1", air_terminal_kind=AirTerminalKind.RETURN_GRILLE,
        project_room_id=room_a.room_id, system_id="SYS-1", terminal_id="TERM-RET-A",
        network=ret_net, node_id="RGA",
    )
    map_terminal_to_network(
        ctx, air_terminal_id="RET-B1", air_terminal_kind=AirTerminalKind.RETURN_GRILLE,
        project_room_id=room_b.room_id, system_id="SYS-1", terminal_id="TERM-RET-B",
        network=ret_net, node_id="RGB",
    )

    sup_out = run_integrated_duct_network(
        ctx, sup_net, _options(), system_id="SYS-1",
        allocations=allocs,
        diffuser_results_by_room={room_a.room_id: diff_a, room_b.room_id: diff_b},
        all_networks=(sup_net, ret_net),
        network_system_ids={"SUP-NET-1": "SYS-1", "RET-NET-1": "SYS-1"},
    )
    ret_out = run_integrated_duct_network(
        ctx, ret_net, _options(), system_id="SYS-1",
        return_terminals=ret_records,
        all_networks=(sup_net, ret_net),
        network_system_ids={"SUP-NET-1": "SYS-1", "RET-NET-1": "SYS-1"},
    )

    assert sup_out.engineering_result.network_result.calculated_airflow_cfm == pytest.approx(896.0)
    assert ret_out.engineering_result.network_result.calculated_airflow_cfm == pytest.approx(770.0)
    assert sup_out.engineering_result.critical_path.pressure_budget_complete is True
    assert any(
        path.terminal_pressure_loss_inwg is not None
        for path in sup_out.engineering_result.critical_path.terminal_paths
    )
    assert sup_out.esp_verification is not None
    assert sup_out.esp_verification.status.value == "pass"
    assert ret_out.esp_verification is not None
    assert ret_out.esp_verification.status.value == "unverified"
    assert ret_out.esp_verification.critical_path_pressure_inwg == pytest.approx(
        ret_out.engineering_result.critical_path.critical_path_pressure_loss_inwg
    )
    assert "supply-side pressure has not been combined" in " ".join(
        ret_out.esp_verification.reasons
    )


def test_diffuser_selection_uses_normalized_allocation_system_identity():
    service, ctx, room_a, room_b, allocs = _setup()
    allocation_without_system = AirflowAllocationRecord(
        equipment_id=allocs[0].equipment_id,
        project_room_id=allocs[0].project_room_id,
        allocated_airflow=allocs[0].allocated_airflow,
        airflow_unit=allocs[0].airflow_unit,
        system_id="",
        room_required_airflow_cfm=allocs[0].room_required_airflow_cfm,
    )
    allocations = (allocation_without_system, allocs[1])

    result = _run_room_diffuser_selection(
        ctx, allocation_without_system, all_allocations=allocations,
        family="CCD-supply",
    )

    assert result.system_id == "SYS-1"
    assert result.confirmed_selection_id == "SEL-1"
    assert result.project_room_id == room_a.room_id
    assert ctx.project_room_service.dependency_state(room_a.room_id)[
        "diffuser"]["status"] == "CURRENT"


def test_auto_increased_quantity_is_rejected_when_physical_placement_count_differs():
    _, ctx, room_a, _, allocations = _setup()

    with pytest.raises(
        DuctNetworkIntegrationError,
        match=r"requires 2 physical placement\(s\), but 1 placement ID\(s\) were supplied",
    ):
        _run_room_diffuser_selection(
            ctx,
            allocations[0],
            all_allocations=allocations,
            diffuser_placements=[{
                "id": "DIFF-A1",
                "canonical_room_id": room_a.room_id,
                "geometry_revision": room_a.geometry_revision,
            }],
            family="CCD-supply",
            neck_size="6 in diameter",
        )


def test_selection_without_physical_placements_is_explicitly_unverified():
    _, ctx, _, _, allocations = _setup()
    result = _run_room_diffuser_selection(
        ctx, allocations[0], all_allocations=allocations,
        family="CCD-supply", neck_size="6 in diameter",
    )

    assert result.diffuser_result.quantity == 2
    assert result.placement_quantity_status == "unverified"
    assert result.to_dict()["physical_placement_count"] == 0
    assert result.to_dict()["placement_quantity_status"] == "unverified"
    screening = result.diffuser_result.candidate["air_distribution_screening"]
    assert screening["status"] == "screened"
    assert screening["area_basis"] == "neck"
    assert screening["quantity"] == result.diffuser_result.quantity
    assert screening["ao_m2"] > 0
    assert screening["room_span_m"] == pytest.approx(5.0)
    assert screening["throw_to_room_span_ratio_by_terminal_velocity_fpm"]["100.0"] > 0
    assert screening["airflow_per_diffuser_cfm"] == pytest.approx(
        result.diffuser_result.airflow_per_diffuser_cfm)
    assert screening["throw_zone3_ft_by_terminal_velocity_fpm"]["100.0"] > 0
    alternatives = result.diffuser_result.candidate[
        "air_distribution_screening_alternatives"]
    assert alternatives
    assert any(
        option["screening"]["status"] == "screened"
        for option in alternatives
    )


def test_main_dispatches_p4_allocations_without_starting_legacy_selector(monkeypatch):
    import main
    import integration.duct_network_integration as duct_network_integration
    import integration.p4_dependency_coordinator as p4_coordinator
    from integration.p4_dependency_coordinator import (
        empty_p4_state,
        set_p4_allocations,
    )

    _, ctx, _, _, allocations = _setup()
    invalidated_rooms = []
    original_invalidate = p4_coordinator.invalidate_for_diffuser_change

    def track_invalidation(context, p4_state, *, room_id, **kwargs):
        invalidated_rooms.append(room_id)
        return original_invalidate(
            context, p4_state, room_id=room_id, **kwargs)

    monkeypatch.setattr(
        p4_coordinator, "invalidate_for_diffuser_change", track_invalidation)
    monkeypatch.setattr(
        duct_network_integration, "run_room_diffuser_selection",
        _run_room_diffuser_selection,
    )
    app = main.App.__new__(main.App)
    app.cart = {"SYS-1": {"system": "SYS-1"}}
    app._confirmed_selections = ctx.confirmed_selections
    app._p4_state = empty_p4_state()
    set_p4_allocations(app._p4_state, allocations)
    app._p4_state["networks"] = {
        f"SUP-{index}": {
            "network": {"network_type": "SUPPLY"},
            "result_snapshot": {
                "dependency_status": "CURRENT",
                "mapped_room_ids": [allocation.project_room_id],
            },
        }
        for index, allocation in enumerate(allocations, start=1)
    }
    app.diff_sys_combo = SimpleNamespace(currentText=lambda: "SYS-1")
    app.diff_type_combo = SimpleNamespace(currentText=lambda: "Circular (CCD)")
    app.diff_max_nc = SimpleNamespace(value=lambda: 0)
    app.diff_max_dp = SimpleNamespace(value=lambda: 0.5)
    app.diff_width = SimpleNamespace(value=lambda: 20.0)
    app.diff_length = SimpleNamespace(value=lambda: 20.0)
    app.diff_height = SimpleNamespace(value=lambda: 10.0)
    app.diff_apply_fallback_btn = SimpleNamespace(setEnabled=lambda _value: None)
    app.diff_model_name = SimpleNamespace(setText=lambda value: setattr(app, "model_text", value))
    app.diff_metrics_lbl = SimpleNamespace(setText=lambda value: setattr(app, "metrics_text", value))
    app.status = SimpleNamespace(setText=lambda value: setattr(app, "status_text", value))
    app._equipment_context = lambda: ctx
    app.project_relationships = ctx.project_relationships
    app.duct_design_page = SimpleNamespace(set_project_network_state=lambda *_args: None)
    app._cancel_diffuser_worker = lambda: None
    app._invalidate_diffuser_fallback = lambda: None
    app._populate_diffuser_candidate_choices = lambda *_args: None
    app._set_diffuser_canvas_data = lambda *_args, **_kwargs: None
    app._mark_project_dirty = lambda: None
    app._render_diffusers_summary_table = lambda: None
    app._start_diffuser_worker = lambda *_args, **_kwargs: pytest.fail(
        "P4 allocations must not enter the legacy diffuser worker")

    app._calculate_current_diffuser()

    selection = app.cart["SYS-1"]["diffuser_selection"]
    assert selection["calculation_source"] == "P4"
    assert selection["status"] == "p4_catalog_selected"
    assert len(selection["p4_room_results"]) == 2
    assert "ASHRAE Zone 3 screening" in app.metrics_text
    assert "evaluated options" in app.metrics_text
    assert set(app._p4_state["diffuser_results"]) == {
        allocation.project_room_id for allocation in allocations
    }
    assert set(invalidated_rooms) == {
        allocation.project_room_id for allocation in allocations
    }
    assert all(
        entry["result_snapshot"]["dependency_status"] == "STALE"
        for entry in app._p4_state["networks"].values()
    )



def test_main_return_airflow_updates_single_explicit_p4_return_record(monkeypatch):
    import main
    import integration.p4_dependency_coordinator as p4_coordinator
    from duct_design.orchestrator import to_primitive
    from integration.duct_network_integration import ReturnAirTerminalRecord
    from integration.p4_dependency_coordinator import (
        empty_p4_state,
        set_p4_allocations,
        set_p4_return_terminals,
    )

    _, ctx, room_a, _, allocations = _setup()
    invalidations = []
    monkeypatch.setattr(
        p4_coordinator,
        "invalidate_for_return_change",
        lambda _ctx, _state, **kwargs: invalidations.append(kwargs),
    )
    app = main.App.__new__(main.App)
    app.diff_sys_combo = SimpleNamespace(currentText=lambda: "SYS-1")
    app.cart = {"SYS-1": {}}
    app._p4_state = empty_p4_state()
    set_p4_allocations(app._p4_state, allocations)
    set_p4_return_terminals(
        app._p4_state,
        (ReturnAirTerminalRecord(
            "RG-A", room_a.room_id, "SYS-1", 350.0,
            terminal_id="TR-A", network_id="RET-1",
        ),),
    )
    return_network = DuctNetwork(
        "RET-1",
        NetworkType.RETURN,
        (DuctNode("RGA", NodeType.TERMINAL), DuctNode("AHU", NodeType.END)),
        (DuctNetworkSegment("RET-SEG", "RGA", "AHU", 10.0),),
        (DuctTerminal("TR-A", "RGA", 350.0, room_a.room_id),),
        "AHU",
        sink_node_id="AHU",
    )
    app._p4_state["networks"]["RET-1"] = {
        "system_id": "SYS-1",
        "network": to_primitive(return_network),
        "result_snapshot": {"dependency_status": "CURRENT"},
    }
    app._equipment_context = lambda: ctx
    app.project_relationships = ctx.project_relationships
    app.duct_design_page = SimpleNamespace(set_project_network_state=lambda *_args: None)
    app._mark_project_dirty = lambda: None
    app.status = SimpleNamespace(setText=lambda value: setattr(app, "status_text", value))
    app._calculate_current_diffuser = lambda: pytest.fail(
        "Return-only changes must not recalculate supply diffuser selection"
    )

    app._on_return_cfm_changed(400.0)

    updated = app._p4_state["return_terminals"][0]
    assert updated["return_airflow"] == 400.0
    assert updated["return_airflow_unit"] == "CFM"
    assert updated["revision"] == 2
    terminal = app._p4_state["networks"]["RET-1"]["network"]["terminals"][0]
    assert terminal["required_airflow_cfm"] == 400.0
    assert app._p4_state["networks"]["RET-1"]["result_snapshot"]["dependency_status"] == "STALE"
    assert invalidations[0]["room_id"] == room_a.room_id
    assert invalidations[0]["network_ids"] == ("RET-1",)
    assert "network is now STALE" in app.status_text



def test_main_return_airflow_does_not_split_system_total_across_multiple_p4_rooms(monkeypatch):
    import main
    import integration.p4_dependency_coordinator as p4_coordinator
    from integration.duct_network_integration import ReturnAirTerminalRecord
    from integration.p4_dependency_coordinator import (
        empty_p4_state,
        set_p4_allocations,
        set_p4_return_terminals,
    )

    _, ctx, room_a, room_b, allocations = _setup()
    invalidations = []
    monkeypatch.setattr(
        p4_coordinator,
        "invalidate_for_return_change",
        lambda _ctx, _state, **kwargs: invalidations.append(kwargs),
    )
    app = main.App.__new__(main.App)
    app.diff_sys_combo = SimpleNamespace(currentText=lambda: "SYS-1")
    app.cart = {"SYS-1": {}}
    app._p4_state = empty_p4_state()
    set_p4_allocations(app._p4_state, allocations)
    set_p4_return_terminals(
        app._p4_state,
        (
            ReturnAirTerminalRecord(
                "RG-A", room_a.room_id, "SYS-1", 300.0,
                terminal_id="TR-A", network_id="RET-1",
            ),
            ReturnAirTerminalRecord(
                "RG-B", room_b.room_id, "SYS-1", 400.0,
                terminal_id="TR-B", network_id="RET-1",
            ),
        ),
    )
    app._equipment_context = lambda: ctx
    app.project_relationships = ctx.project_relationships
    app.duct_design_page = SimpleNamespace(set_project_network_state=lambda *_args: None)
    app._mark_project_dirty = lambda: None
    app.status = SimpleNamespace(setText=lambda value: setattr(app, "status_text", value))
    app._calculate_current_diffuser = lambda: pytest.fail(
        "Return-only changes must not recalculate supply diffuser selection")

    app._on_return_cfm_changed(900.0)

    assert [record["return_airflow"] for record in app._p4_state["return_terminals"]] == [
        300.0, 400.0
    ]
    assert len(invalidations) == 2
    assert "was not split between rooms" in app.status_text



def test_missing_cad_room_terminal_mapping_is_removed_and_network_staled(monkeypatch):
    import main
    from types import SimpleNamespace
    from integration.project_relationships import (
        AirTerminalKind,
        ProjectRelationship,
        ProjectRelationshipRegistry,
        RelationshipSource,
        RelationshipStatus,
        RelationshipType,
    )

    _, ctx, room_a, _, _ = _setup()
    relationship = ProjectRelationship(
        relationship_id="REL-OLD",
        relationship_type=RelationshipType.ROOM_TERMINAL,
        status=RelationshipStatus.STALE,
        source=RelationshipSource.IMPORTED,
        room_id=room_a.room_id,
        system_id="SYS-1",
        network_id="SUP-1",
        terminal_id="TERM-OLD",
        air_terminal_id="DIFF-OLD",
        air_terminal_kind=AirTerminalKind.DIFFUSER,
        cad_handle="OLD-HANDLE",
        stale_reasons=("source_entity_missing_from_revision",),
    )
    registry = ProjectRelationshipRegistry((relationship,), project_key="PROJECT-1")
    ctx.project_relationships = registry
    app = main.App.__new__(main.App)
    app.project_relationships = registry
    app._p4_state = {
        "networks": {
            "SUP-1": {
                "system_id": "SYS-1",
                "network": {"network_id": "SUP-1", "nodes": [], "segments": [], "terminals": []},
                "result_snapshot": {"dependency_status": "CURRENT"},
            },
        },
    }
    app._equipment_context = lambda: ctx
    app.duct_design_page = SimpleNamespace(set_project_network_state=lambda *_args: None)
    app._mark_project_dirty = lambda: None
    app._refresh_relationship_diagnostics = lambda: None
    app.status = SimpleNamespace(setText=lambda value: setattr(app, "status_text", value))
    monkeypatch.setattr(
        main.QMessageBox, "question",
        lambda *_args, **_kwargs: main.QMessageBox.Yes,
    )
    monkeypatch.setattr(main.QMessageBox, "warning", lambda *_args, **_kwargs: None)

    assert app._on_p4_relationship_removal_requested("REL-OLD") is True
    assert app.project_relationships.relationships == ()
    assert app._p4_state["networks"]["SUP-1"]["result_snapshot"]["dependency_status"] == "STALE"
    assert "Affected networks are STALE" in app.status_text


def test_p4_report_handles_missing_pressure_and_nc_without_legacy_layout(monkeypatch):
    import diffuser_report
    from openpyxl import Workbook

    def legacy_layout_must_not_run(*_args, **_kwargs):
        pytest.fail("P4 report must reuse the saved selection, not calculate legacy layout")

    monkeypatch.setattr(
        diffuser_report, "select_layout_for_geometry", legacy_layout_must_not_run)
    item = {
        "system": "SYS-1",
        "required_airflow_cfm": 800.0,
        "floor_area_ft2": 400.0,
        "diffuser_selection": {
            "calculation_source": "P4",
            "status": "p4_catalog_selected",
            "model": "CCD-24",
            "size": "24x24",
            "qty": 2,
            "cfm_each": 400.0,
            "dp_inwg": None,
            "nc": None,
            "p4_room_results": [{"room_id": "ROOM-A"}],
        },
    }

    result = diffuser_report._solve_supply_diffuser(item)
    assert result["calculation_source"] == "P4"
    assert result["dp_inwg"] is None
    assert result["nc"] is None

    wb = Workbook()
    diffuser_report.add_diffuser_sheet_to_excel(wb, [item])
    ws = wb["Diffusers"]
    assert ws.cell(row=5, column=9).value is None
    assert ws.cell(row=5, column=10).value is None


def test_p43_negative_controls():
    service, ctx, room_a, room_b, allocs = _setup()
    sup_net = _supply_network(room_a.room_id, room_b.room_id)
    ret_net = _return_network(room_a.room_id, room_b.room_id)

    # Supply/return mismatch: diffuser -> return network rejected
    with pytest.raises(DuctNetworkIntegrationError, match="expected SUPPLY"):
        map_terminal_to_network(
            ctx, air_terminal_id="DIFF-A1", air_terminal_kind=AirTerminalKind.DIFFUSER,
            project_room_id=room_a.room_id, system_id="SYS-1", terminal_id="TERM-RET-A",
            network=ret_net, node_id="RGA",
        )

    # Return grille -> supply network rejected
    with pytest.raises(DuctNetworkIntegrationError, match="expected RETURN"):
        map_terminal_to_network(
            ctx, air_terminal_id="RET-A1", air_terminal_kind=AirTerminalKind.RETURN_GRILLE,
            project_room_id=room_a.room_id, system_id="SYS-1", terminal_id="TERM-SUP-A",
            network=sup_net, node_id="NA",
        )

    # Wrong terminal identity
    with pytest.raises(DuctNetworkIntegrationError, match="does not exist in network"):
        map_terminal_to_network(
            ctx, air_terminal_id="DIFF-A1", air_terminal_kind=AirTerminalKind.DIFFUSER,
            project_room_id=room_a.room_id, system_id="SYS-1", terminal_id="NO-SUCH-TERM",
            network=sup_net, node_id="NA",
        )

    # Missing / wrong network node
    with pytest.raises(DuctNetworkIntegrationError, match="attached to node"):
        map_terminal_to_network(
            ctx, air_terminal_id="DIFF-A1", air_terminal_kind=AirTerminalKind.DIFFUSER,
            project_room_id=room_a.room_id, system_id="SYS-1", terminal_id="TERM-SUP-A",
            network=sup_net, node_id="BAD-NODE",
        )

    # Invalid topology rejected
    bad_net = DuctNetwork(
        "BAD-NET", NetworkType.SUPPLY,
        (DuctNode("SRC", NodeType.SOURCE), DuctNode("NA", NodeType.TERMINAL)),
        (),  # disconnected
        (DuctTerminal("T1", "NA", 396.0, room_a.room_id),),
        "SRC", source_airflow_cfm=396.0,
    )
    with pytest.raises(DuctNetworkIntegrationError, match="topology is invalid"):
        map_terminal_to_network(
            ctx, air_terminal_id="DIFF-A1", air_terminal_kind=AirTerminalKind.DIFFUSER,
            project_room_id=room_a.room_id, system_id="SYS-1", terminal_id="T1",
            network=bad_net, node_id="NA",
        )

    # Duplicate mapping rejected
    map_terminal_to_network(
        ctx, air_terminal_id="DIFF-A1", air_terminal_kind=AirTerminalKind.DIFFUSER,
        project_room_id=room_a.room_id, system_id="SYS-1", terminal_id="TERM-SUP-A",
        network=sup_net, node_id="NA",
    )
    with pytest.raises(DuctNetworkIntegrationError, match="already exists"):
        map_terminal_to_network(
            ctx, air_terminal_id="DIFF-A1", air_terminal_kind=AirTerminalKind.DIFFUSER,
            project_room_id=room_a.room_id, system_id="SYS-1", terminal_id="TERM-SUP-A",
            network=sup_net, node_id="NA",
        )

    # Return terminal referencing supply network rejected
    with pytest.raises(DuctNetworkIntegrationError, match="cannot target SUPPLY"):
        validate_return_air_terminals(
            ctx,
            [ReturnAirTerminalRecord("RET-X", room_a.room_id, "SYS-1", 300.0, "CFM", network_id="SUP-NET-1")],
            networks=(sup_net, ret_net),
        )


def test_stale_room_stale_equipment_and_cad_change_block_network_calculation():
    service, ctx, room_a, room_b, allocs = _setup()
    diff_a = _run_room_diffuser_selection(
        ctx, allocs[0], all_allocations=allocs, family="CCD-supply",
    )
    diff_b = _run_room_diffuser_selection(
        ctx, allocs[1], all_allocations=allocs, family="CCD-supply",
    )
    sup_net = _supply_network(room_a.room_id, room_b.room_id)
    cad_v1 = CadImport(
        path="plan.dxf", version="AC1027", units="feet", scale_to_target=1.0, target_units="feet",
        entities=(CadEntity("H-A", CadEntityKind.INSERT, "DIFF", ((1.0, 1.0),), block_name="DIFF"),),
        layers=("DIFF",),
    )
    map_terminal_to_network(
        ctx, air_terminal_id="DIFF-A1", air_terminal_kind=AirTerminalKind.DIFFUSER,
        project_room_id=room_a.room_id, system_id="SYS-1", terminal_id="TERM-SUP-A",
        network=sup_net, node_id="NA",
        cad_handle="H-A", cad_drawing_id="DWG-1", cad_session_id="SESS-1",
        geometry_signature="orig-sig",
    )
    map_terminal_to_network(
        ctx, air_terminal_id="DIFF-B1", air_terminal_kind=AirTerminalKind.DIFFUSER,
        project_room_id=room_b.room_id, system_id="SYS-1", terminal_id="TERM-SUP-B",
        network=sup_net, node_id="NB",
    )

    # CAD geometry signature mismatch blocks calculation
    with pytest.raises(DuctNetworkIntegrationError, match="CAD source geometry changed"):
        run_integrated_duct_network(
            ctx, sup_net, _options(), system_id="SYS-1",
            allocations=allocs,
            diffuser_results_by_room={room_a.room_id: diff_a, room_b.room_id: diff_b},
            cad_drawings=(CadDrawingContext("DWG-1", cad_v1, "SESS-1"),),
        )

    # Stale room geometry blocks diffuser & network
    service.update_geometry("SYS-1", room_a.room_id, ((0.0, 0.0), (6.0, 0.0), (6.0, 5.0), (0.0, 5.0)))
    with pytest.raises(DuctNetworkIntegrationError, match="Cannot run diffuser selection"):
        _run_room_diffuser_selection(ctx, allocs[0], all_allocations=allocs, family="CCD-supply")


def test_authoritative_cart_allocations_drive_diffuser_selection_and_supply_network_airflow():
    _, ctx, room_a, room_b, original_allocations = _setup()
    edited_records = [
        AirflowAllocationRecord(
            "EQ-1", room_a.room_id, 400.0, "CFM", system_id="SYS-1",
            indoor_unit_id="IDU-1", room_required_airflow_cfm=380.0,
            allocation_revision=3,
        ).to_dict(),
        AirflowAllocationRecord(
            "EQ-1", room_b.room_id, 496.0, "CFM", system_id="SYS-1",
            indoor_unit_id="IDU-1", room_required_airflow_cfm=450.0,
            allocation_revision=3,
        ).to_dict(),
    ]
    stale_mirror = [item.to_dict() for item in original_allocations]
    resolved_rows = resolve_room_allocation_records(
        {"SYS-1": {"room_allocation_records": edited_records}},
        {"airflow_allocations": stale_mirror},
        "SYS-1",
    )
    allocations = tuple(AirflowAllocationRecord.from_dict(row) for row in resolved_rows)

    assert {
        item.project_room_id: item.allocated_airflow_cfm for item in allocations
    } == {
        room_a.room_id: pytest.approx(400.0),
        room_b.room_id: pytest.approx(496.0),
    }

    diff_a = _run_room_diffuser_selection(
        ctx, allocations[0], all_allocations=allocations,
        room_required_airflow_cfm=380.0,
        diffuser_placements=[{"id": "DIFF-A-EDIT", "canonical_room_id": room_a.room_id,
                             "geometry_revision": room_a.geometry_revision}],
        family="CCD-supply", max_pressure_drop_inwg=0.1,
    )
    diff_b = _run_room_diffuser_selection(
        ctx, allocations[1], all_allocations=allocations,
        room_required_airflow_cfm=450.0,
        diffuser_placements=[{"id": "DIFF-B-EDIT", "canonical_room_id": room_b.room_id,
                             "geometry_revision": room_b.geometry_revision}],
        family="CCD-supply", max_pressure_drop_inwg=0.1,
    )
    assert diff_a.allocated_room_airflow_cfm == pytest.approx(400.0)
    assert diff_b.allocated_room_airflow_cfm == pytest.approx(496.0)
    assert diff_a.diffuser_design_airflow_cfm == pytest.approx(400.0)
    assert diff_b.diffuser_design_airflow_cfm == pytest.approx(496.0)

    network = _supply_network(room_a.room_id, room_b.room_id, flow_a=400.0, flow_b=496.0)
    map_terminal_to_network(
        ctx, air_terminal_id="DIFF-A-EDIT", air_terminal_kind=AirTerminalKind.DIFFUSER,
        project_room_id=room_a.room_id, system_id="SYS-1", terminal_id="TERM-SUP-A",
        network=network, node_id="NA",
    )
    map_terminal_to_network(
        ctx, air_terminal_id="DIFF-B-EDIT", air_terminal_kind=AirTerminalKind.DIFFUSER,
        project_room_id=room_b.room_id, system_id="SYS-1", terminal_id="TERM-SUP-B",
        network=network, node_id="NB",
    )
    result = run_integrated_duct_network(
        ctx, network, _options(), system_id="SYS-1",
        allocations=allocations,
        diffuser_results_by_room={room_a.room_id: diff_a, room_b.room_id: diff_b},
        all_networks=(network,),
        network_system_ids={network.network_id: "SYS-1"},
    )
    assert result.engineering_result.network_result.calculated_airflow_cfm == pytest.approx(896.0)
    assert {
        terminal.terminal_id: terminal.required_airflow_cfm
        for terminal in result.engineering_result.network.terminals
    } == {
        "TERM-SUP-A": pytest.approx(400.0),
        "TERM-SUP-B": pytest.approx(496.0),
    }


def test_room_diffuser_integration_does_not_apply_an_implicit_pressure_cap():
    _, ctx, room_a, _, allocations = _setup()

    result = _run_room_diffuser_selection(
        ctx,
        allocations[0],
        all_allocations=allocations,
        room_required_airflow_cfm=380.0,
        family="CCD-supply",
    )

    assert result.diffuser_result.selected
    assert result.diffuser_result.candidate["pressure_assessment"]["mode"] == "unspecified"
