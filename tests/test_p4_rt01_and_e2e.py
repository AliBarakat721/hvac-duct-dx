"""RT-01 source policy & P4 end-to-end acceptance tests."""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

import ezdxf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

import main
from duct_design.engine import DuctDesignOptions
from duct_design.network import (
    DuctNetwork,
    DuctNetworkSegment,
    DuctNode,
    DuctTerminal,
    NetworkType,
    NodeType,
)
from duct_design.orchestrator import FanBoundaryInput, to_primitive
from extractors import RTFNativeText
from equipment_selection.requirements import EquipmentRequirement
from equipment_selection.service import EquipmentSelectionService
from integration.airflow_allocation import (
    AirflowAllocationError,
    AirflowAllocationRecord,
    apply_room_airflow_allocations,
)
from integration.duct_network_integration import (
    ReturnAirTerminalRecord,
    map_terminal_to_network,
    run_integrated_duct_network,
    run_room_diffuser_selection as _run_room_diffuser_selection_impl,
)
from integration.equipment_cart_integration import (
    EquipmentCartError,
    ProjectEquipmentContext,
    confirm_equipment_selection,
    require_confirmed_cart_item,
    stage_cart_equipment,
)
from integration.p4_dependency_coordinator import (
    invalidate_for_equipment_change,
    record_p4_diffuser_result,
    record_p4_network_outcome,
    set_p4_allocations,
    set_p4_return_terminals,
)
from integration.project_relationships import (
    AirTerminalKind,
    ProjectRelationshipRegistry,
    RelationshipType,
)
from integration.project_room_service import ProjectRoomService, RoomCandidate
from project_components import OutdoorUnitPlacement
from project_persistence import load_project
from project_reporting import export_project_report, project_report_table
from room_engineering.integration import import_hap_report
from room_engineering.models import RoomEngineering


ROOT = Path(__file__).resolve().parents[1]
SQLITE_DB = ROOT / "hvac_equipment.sqlite"
G01_RTF = ROOT / "tests" / "hap" / "fixtures" / "G01.RTF"


from tests.diffuser_test_support import approved_test_diffuser_service


def _run_room_diffuser_selection(*args, **kwargs):
    kwargs.setdefault("diffuser_service", approved_test_diffuser_service())
    return _run_room_diffuser_selection_impl(*args, **kwargs)




def _approved_test_engineering(room):
    """Use explicit, manually verified loads for downstream approval fixtures.

    G01.RTF contains sensible-only space data; it must remain incomplete as an
    HAP extraction. The P4 workflow fixture supplies a separate documented
    design assumption rather than pretending HAP contained a total load.
    """
    engineering = room.to_dict()
    loads = dict(engineering.get("loads") or {})
    for key, btuh in (("total_cooling_w", 25300.0), ("sensible_cooling_w", 22800.0)):
        loads[key] = {
            "value": btuh * 0.29307107,
            "unit": "W",
            "source": "user",
            "source_section": "P4 test fixture — manually verified design assumption",
            "source_line": None,
            "source_report": engineering.get("source_report"),
            "state": "manually_verified",
            "raw_value": btuh,
            "raw_unit": "Btu/hr",
        }
    engineering["loads"] = loads
    engineering["validation_status"] = "passed"
    engineering["validation_messages"] = []
    engineering.setdefault("extraction_metadata", {})["test_fixture_load_override"] = {
        "source": "explicit_test_assumption",
        "note": "Not extracted from the HAP sensible-only space table.",
    }
    return engineering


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


def test_rt01_catalog_truth_992_vs_hap_995_and_396_room_allocation():
    """Keep catalog equipment capacity separate from HAP room demand."""
    assert SQLITE_DB.is_file()
    assert G01_RTF.is_file()

    # 1. Verify G01.RTF HAP fixture is the origin of 995 CFM
    _parsed, hap_result = import_hap_report(G01_RTF)
    assert len(hap_result.rooms) == 1
    assert hap_result.rooms[0].airflow.supply_m3_s.raw_value == pytest.approx(995.0)
    assert hap_result.rooms[0].airflow.supply_m3_s.raw_unit == "CFM"

    conn = sqlite3.connect(SQLITE_DB)
    try:
        svc = EquipmentSelectionService(conn)

        # 2. Negative control: G01 (995 CFM required) at Medium / 0.04 in.wg rejects 53QDMT60-518 (992 CFM)
        req_995 = EquipmentRequirement(
            room_id="G01",
            room_name="G01",
            system_id="G01",
            application="duct_split",
            required_total_capacity_btuh=25300.0,
            required_sensible_capacity_btuh=22800.0,
            required_airflow_cfm=995.0,
            required_esp_inwg=0.04,
            provenance={"required_esp": {
                "status": "SOURCE_RECORDED",
                "value_inwg": 0.04,
                "source_reference": "G01.RTF#SYS-1 ESP",
                "source_kind": "HAP_IMPORT",
            }},
        )
        out_995_med = svc.candidates_for(req_995, fan_speed="Medium")
        rejected_60 = next(c for c in out_995_med.rejected if c.model == "53QDMT60-518")
        assert rejected_60.catalog_airflow_cfm == pytest.approx(992.0)
        assert not rejected_60.is_acceptable
        assert any("airflow" in r.lower() for r in rejected_60.rejection_reasons)

        # 3. Single-room 396 CFM requirement against real catalog
        req_396 = EquipmentRequirement(
            room_id="ROOM-396",
            room_name="Office 396",
            system_id="SYS-396",
            application="duct_split",
            required_total_capacity_btuh=14000.0,
            required_sensible_capacity_btuh=10500.0,
            required_airflow_cfm=396.0,
            required_esp_inwg=0.04,
            provenance={"required_esp": {
                "status": "SOURCE_RECORDED",
                "value_inwg": 0.04,
                "source_reference": "SYS-396 equipment schedule",
                "source_kind": "USER_ENTERED",
            }},
        )
        out_396 = svc.candidates_for(req_396)
        assert any(c.model == "53QDMT18-718" and c.catalog_airflow_cfm == pytest.approx(508.0) for c in out_396.acceptable)
        assert not any(c.model == "53QDMT60-518" for c in out_396.acceptable)

        # 4. Real catalog 992 CFM (53QDMT60-518 Medium @ 0.04 in.wg) serving Room A (396 CFM) + Room B (596 CFM)
        req_sys_992 = EquipmentRequirement(
            room_id="SYS-RT01",
            room_name="RT-01 System",
            system_id="SYS-RT01",
            application="duct_split",
            required_total_capacity_btuh=42000.0,
            required_sensible_capacity_btuh=33000.0,
            required_airflow_cfm=992.0,
            required_esp_inwg=0.04,
            provenance={"required_esp": {
                "status": "SOURCE_RECORDED",
                "value_inwg": 0.04,
                "source_reference": "RT-01 HAP report",
                "source_kind": "HAP_IMPORT",
            }},
        )
        out_992 = svc.candidates_for(req_sys_992, fan_speed="Medium")
        cand_992 = next(c for c in out_992.acceptable if c.model == "53QDMT60-518")
        assert cand_992.catalog_airflow_cfm == pytest.approx(992.0)
        assert cand_992.fan_speed == "Medium"
        assert cand_992.is_acceptable
        confirmed = svc.confirm(req_sys_992, cand_992, confirmed_by="rt01-test")
    finally:
        conn.close()

    # Connect confirmed 992 CFM unit into P4 canonical rooms (396 CFM + 596 CFM = 992 CFM) -> diffuser selection
    room_svc = ProjectRoomService()
    room_svc.set_project_context("RT01")
    room_a, room_b = room_svc.accept(
        "SYS-RT01",
        [
            RoomCandidate("C-A", "Room 396", ((0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)), source_drawing="rt01.dxf"),
            RoomCandidate("C-B", "Room 596", ((6.0, 0.0), (12.0, 0.0), (12.0, 5.0), (6.0, 5.0)), source_drawing="rt01.dxf"),
        ],
    ).accepted
    for idx, rm in enumerate((room_a, room_b), start=1):
        room_svc.confirm_source_mapping(
            rm.room_id, "hap", f"HAP-{idx}", source_name=rm.name,
            source_system_id="SYS-RT01", actor="Reviewer", reason="RT01",
            engineering=RoomEngineering(
                room_id=f"HAP-{idx}",
                room_name=rm.name,
                system_id="SYS-RT01",
                validation_status="passed",
            ).to_dict(),
        )
        room_svc.approve(rm.room_id, actor="Reviewer", reason="RT01 approved")

    ctx = ProjectEquipmentContext(
        cart={},
        confirmed_selections={},
        project_components={"outdoor_units": []},
        project_relationships=ProjectRelationshipRegistry.empty(project_key="RT01"),
        project_room_service=room_svc,
        unified_dependencies=__import__("integration.dependency_invalidation", fromlist=["default_dependency_graph"]).default_dependency_graph(),
        project_key="RT01",
    )
    # Confirm against room_a as primary room, serving both room_a (396) and room_b (596)
    sys_sel_canonical = type(confirmed)(**{**confirmed.to_dict(), "room_id": room_a.room_id, "warnings": tuple(confirmed.warnings), "design_conditions": dict(confirmed.design_conditions), "configuration": dict(confirmed.configuration), "provenance": dict(confirmed.provenance), "requirement_snapshot": dict(confirmed.requirement_snapshot), "catalog_record": dict(confirmed.catalog_record), "dependency_revisions": dict(confirmed.dependency_revisions)})
    confirm_equipment_selection(ctx, sys_sel_canonical, indoor_unit_id="IDU-RT01", served_room_ids=(room_a.room_id, room_b.room_id))

    allocs = [
        AirflowAllocationRecord(
            sys_sel_canonical.equipment_id, room_a.room_id, 396.0, "CFM",
            system_id="SYS-RT01", indoor_unit_id="IDU-RT01", room_required_airflow_cfm=396.0,
        ),
        AirflowAllocationRecord(
            sys_sel_canonical.equipment_id, room_b.room_id, 596.0, "CFM",
            system_id="SYS-RT01", indoor_unit_id="IDU-RT01", room_required_airflow_cfm=596.0,
        ),
    ]
    apply_room_airflow_allocations(ctx, allocs)
    diff_a = _run_room_diffuser_selection(
        ctx, allocs[0], all_allocations=allocs, room_required_airflow_cfm=396.0, family="CCD-supply",
    )
    assert diff_a.equipment_available_airflow_cfm == pytest.approx(992.0)
    assert diff_a.allocated_room_airflow_cfm == pytest.approx(396.0)
    assert diff_a.diffuser_design_airflow_cfm == pytest.approx(396.0)
    assert diff_a.diffuser_result.selected


def test_p4_end_to_end_app_save_reopen_and_negative_controls(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "critical", staticmethod(lambda *a, **k: QMessageBox.Ok))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.Ok))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: QMessageBox.Ok))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.No))

    project_path = tmp_path / "e2e-p4.ductdx"
    project_key = str(project_path.resolve())

    # Process / App 1: full workflow
    w1 = main.App()
    try:
        # 1-2. Import real HAP text into App
        hap_text = RTFNativeText().extract(G01_RTF)
        w1._record_hap_import(hap_text)
        assert w1.room_engineering_result is not None
        hap_rooms = w1._p3_phase2_rooms()
        assert len(hap_rooms) == 1

        # 3. Accept two canonical rooms and map HAP -> Room A (G01) and Room B (sub-zone)
        w1.project_room_service.set_project_context(project_key)
        r_a, r_b = w1.project_room_service.accept(
            "G01",
            [
                RoomCandidate("CAD-A", "Room A", ((0.0, 0.0), (5.0, 0.0), (5.0, 5.0), (0.0, 5.0)), source_drawing="e2e.dxf", source_identifiers={"handle": "HA"}),
                RoomCandidate("CAD-B", "Room B", ((7.0, 0.0), (13.0, 0.0), (13.0, 5.0), (7.0, 5.0)), source_drawing="e2e.dxf", source_identifiers={"handle": "HB"}),
            ],
        ).accepted
        w1.project_room_service.confirm_source_mapping(
            r_a.room_id, "hap", hap_rooms[0].room_id, source_name=hap_rooms[0].room_name,
            source_system_id="G01", actor="Reviewer", reason="Mapped primary room",
            engineering=_approved_test_engineering(hap_rooms[0]),
        )
        w1.project_room_service.confirm_source_mapping(
            r_b.room_id, "hap", "G01:zone-1:space-sub", source_name="Room B",
            source_system_id="G01", actor="Reviewer", reason="Mapped secondary room",
            engineering=RoomEngineering(
                room_id="G01:zone-1:space-sub",
                room_name="Room B",
                system_id="G01",
                validation_status="passed",
            ).to_dict(),
        )
        w1.project_room_service.approve(r_a.room_id, actor="Reviewer", reason="Approved A")
        w1.project_room_service.approve(r_b.room_id, actor="Reviewer", reason="Approved B")

        # 4-5. Select real catalog equipment (>= 995 CFM) via EquipmentSelectionService
        req = EquipmentRequirement(
            room_id=r_a.room_id,
            room_name="G01 System",
            system_id="G01",
            application="duct_split",
            required_total_capacity_btuh=25300.0,
            required_sensible_capacity_btuh=22800.0,
            required_airflow_cfm=995.0,
            required_esp_inwg=0.08,
            provenance={"required_esp": {
                "status": "SOURCE_RECORDED",
                "value_inwg": 0.08,
                "source_reference": "G01.RTF#SYS-1 ESP",
                "source_kind": "HAP_IMPORT",
            }},
        )
        outcome = w1.selection_service.candidates_for(req)
        assert outcome.acceptable
        chosen = outcome.acceptable[0]
        assert chosen.catalog_airflow_cfm >= req.required_airflow_cfm
        confirmed = w1.selection_service.confirm(req, chosen, confirmed_by="e2e")

        ctx = w1._equipment_context()
        ctx.project_key = project_key

        # 6. Negative control: unconfirmed temporary cart item cannot enter downstream
        staged = stage_cart_equipment(ctx, "G01", {
            "model": chosen.model,
            "rated_capacity": chosen.catalog_total_capacity_btuh,
            "catalog_airflow_cfm": chosen.catalog_airflow_cfm,
            "cfm": 995.0,
        })
        with pytest.raises(EquipmentCartError, match="unconfirmed temporary cart item"):
            require_confirmed_cart_item(staged)

        # 7-8. Confirm equipment + register Indoor Unit & project-level Outdoor Unit
        confirm_equipment_selection(
            ctx,
            confirmed,
            indoor_unit_id="IDU-E2E-1",
            outdoor_unit=OutdoorUnitPlacement("ODU-E2E-1", 15.0, 2.0),
            served_room_ids=(r_a.room_id, r_b.room_id),
            replace_existing=True,
        )
        w1.project_relationships = ctx.project_relationships

        # 9-10. Multi-room airflow allocation (396 + 596 = 992 <= catalog airflow)
        allocs = [
            AirflowAllocationRecord(
                confirmed.equipment_id, r_a.room_id, 396.0, "CFM",
                system_id="G01", indoor_unit_id="IDU-E2E-1", project_key=project_key,
                room_required_airflow_cfm=396.0,
            ),
            AirflowAllocationRecord(
                confirmed.equipment_id, r_b.room_id, 596.0, "CFM",
                system_id="G01", indoor_unit_id="IDU-E2E-1", project_key=project_key,
                room_required_airflow_cfm=596.0,
            ),
        ]
        # Negative control: over-capacity allocation rejected
        with pytest.raises(AirflowAllocationError, match="exceeds equipment airflow"):
            apply_room_airflow_allocations(
                ctx,
                [
                    AirflowAllocationRecord(confirmed.equipment_id, r_a.room_id, 900.0, "CFM", system_id="G01", project_key=project_key),
                    AirflowAllocationRecord(confirmed.equipment_id, r_b.room_id, 900.0, "CFM", system_id="G01", project_key=project_key),
                ],
            )
        apply_room_airflow_allocations(ctx, allocs)
        set_p4_allocations(w1._p4_state, allocs)

        # 11. Diffuser selection
        diff_a = _run_room_diffuser_selection(
            ctx, allocs[0], all_allocations=allocs, room_required_airflow_cfm=396.0,
            diffuser_placements=[{"id": "DIFF-A", "canonical_room_id": r_a.room_id, "geometry_revision": r_a.geometry_revision}],
            family="CCD-supply",
        )
        diff_b = _run_room_diffuser_selection(
            ctx, allocs[1], all_allocations=allocs, room_required_airflow_cfm=596.0,
            diffuser_placements=[{"id": "DIFF-B", "canonical_room_id": r_b.room_id, "geometry_revision": r_b.geometry_revision}],
            family="CCD-supply",
        )
        record_p4_diffuser_result(w1._p4_state, diff_a)
        record_p4_diffuser_result(w1._p4_state, diff_b)

        # 12-15. Independent Return terminals + Supply & Return Duct Networks
        sup_net = DuctNetwork(
            "SUP-E2E", NetworkType.SUPPLY,
            (DuctNode("SRC", NodeType.SOURCE), DuctNode("J", NodeType.JUNCTION), DuctNode("NA", NodeType.TERMINAL), DuctNode("NB", NodeType.TERMINAL)),
            (DuctNetworkSegment("MAIN", "SRC", "J", 20.0), DuctNetworkSegment("BR-A", "J", "NA", 12.0), DuctNetworkSegment("BR-B", "J", "NB", 14.0)),
            (DuctTerminal("TS-A", "NA", 396.0, r_a.room_id), DuctTerminal("TS-B", "NB", 596.0, r_b.room_id)),
            "SRC", source_airflow_cfm=992.0,
        )
        ret_net = DuctNetwork(
            "RET-E2E", NetworkType.RETURN,
            (DuctNode("RGA", NodeType.TERMINAL), DuctNode("RGB", NodeType.TERMINAL), DuctNode("RJ", NodeType.JUNCTION), DuctNode("AHU", NodeType.END)),
            (DuctNetworkSegment("RA-BR", "RGA", "RJ", 10.0), DuctNetworkSegment("RB-BR", "RGB", "RJ", 12.0), DuctNetworkSegment("R-MAIN", "RJ", "AHU", 15.0)),
            (DuctTerminal("TR-A", "RGA", 320.0, r_a.room_id), DuctTerminal("TR-B", "RGB", 510.0, r_b.room_id)),
            "AHU", sink_node_id="AHU",
        )
        ret_recs = (
            ReturnAirTerminalRecord("RG-A", r_a.room_id, "G01", 320.0, "CFM", terminal_id="TR-A", network_id="RET-E2E", project_key=project_key),
            ReturnAirTerminalRecord("RG-B", r_b.room_id, "G01", 510.0, "CFM", terminal_id="TR-B", network_id="RET-E2E", project_key=project_key),
        )
        set_p4_return_terminals(w1._p4_state, ret_recs)

        map_terminal_to_network(ctx, air_terminal_id="DIFF-A", air_terminal_kind=AirTerminalKind.DIFFUSER, project_room_id=r_a.room_id, system_id="G01", terminal_id="TS-A", network=sup_net, node_id="NA")
        map_terminal_to_network(ctx, air_terminal_id="DIFF-B", air_terminal_kind=AirTerminalKind.DIFFUSER, project_room_id=r_b.room_id, system_id="G01", terminal_id="TS-B", network=sup_net, node_id="NB")
        map_terminal_to_network(ctx, air_terminal_id="RG-A", air_terminal_kind=AirTerminalKind.RETURN_GRILLE, project_room_id=r_a.room_id, system_id="G01", terminal_id="TR-A", network=ret_net, node_id="RGA")
        map_terminal_to_network(ctx, air_terminal_id="RG-B", air_terminal_kind=AirTerminalKind.RETURN_GRILLE, project_room_id=r_b.room_id, system_id="G01", terminal_id="TR-B", network=ret_net, node_id="RGB")
        w1.project_relationships = ctx.project_relationships

        all_nets = (sup_net, ret_net)
        sys_ids = {"SUP-E2E": "G01", "RET-E2E": "G01"}
        fan_boundary = FanBoundaryInput(
            "FAN-1", "in", "out", 500.0, 800.0, True, True, 1.2
        )
        out_sup = run_integrated_duct_network(
            ctx, sup_net, _options(), system_id="G01",
            fan_boundary=fan_boundary,
            allocations=allocs,
            diffuser_results_by_room={r_a.room_id: diff_a, r_b.room_id: diff_b},
            all_networks=all_nets, network_system_ids=sys_ids,
        )
        out_ret = run_integrated_duct_network(
            ctx, ret_net, _options(), system_id="G01",
            fan_boundary=fan_boundary,
            return_terminals=ret_recs,
            all_networks=all_nets, network_system_ids=sys_ids,
        )
        record_p4_network_outcome(w1._p4_state, sup_net, out_sup)
        record_p4_network_outcome(w1._p4_state, ret_net, out_ret)
        for network_id in ("SUP-E2E", "RET-E2E"):
            snapshot = w1._p4_state["networks"][network_id]["result_snapshot"]
            assert snapshot["fan_result_dependency_status"] == (
                "CURRENT" if snapshot["fan_result"] is not None else "UNAVAILABLE"
            )
        # Persist both mutable integration outputs returned through the
        # calculation context, exactly as the App recalculation handler does.
        w1.project_relationships = ctx.project_relationships
        w1._unified_dependencies = ctx.unified_dependencies
        # Keep the editor's shared fan-boundary state identical to the inputs
        # used for both persisted network snapshots. A different/default
        # boundary on reopen must invalidate fan evidence, not duct sizing.
        w1.duct_design_page.fan_boundary_input.setPlainText(
            json.dumps(to_primitive(fan_boundary), indent=2)
        )

        cad_source = tmp_path / "p4-composite.dxf"
        cad_document = ezdxf.new("R2013")
        cad_document.header["$INSUNITS"] = 1
        cad_document.layers.new("SUPPLY-DUCT")
        cad_document.layers.new("SUPPLY-DIFFUSER")
        cad_modelspace = cad_document.modelspace()
        cad_duct = cad_modelspace.add_line(
            (0, 0), (200, 0), dxfattribs={"layer": "SUPPLY-DUCT"},
        )
        cad_diffuser = cad_modelspace.add_circle(
            (200, 0), 3, dxfattribs={"layer": "SUPPLY-DIFFUSER"},
        )
        cad_document.saveas(cad_source)
        cad_page = w1.cad_page
        cad_page.unit_combo.setCurrentIndex(cad_page.unit_combo.findData("inches"))
        cad_page.import_file(str(cad_source))
        cad_mapping = json.loads(cad_page.mapping_json.toPlainText())
        cad_mapping.update(
            network_id="CAD-E2E",
            network_type="SUPPLY",
            source_or_sink_coordinate=[0, 0],
            layer_categories={
                "SUPPLY-DUCT": "supply_duct",
                "SUPPLY-DIFFUSER": "diffuser",
            },
            segment_handles=[cad_duct.dxf.handle],
            terminal_mappings=[{
                "handle": cad_diffuser.dxf.handle,
                "terminal_id": "CAD-DIFF-A",
                "airflow_cfm": 525.0,
                "node_coordinate": [200, 0],
                "category": "diffuser",
                "room_id": r_a.room_id,
                "assignment_source": "manual",
                "assignment_status": "resolved",
            }],
        )
        cad_page.mapping_json.setPlainText(json.dumps(cad_mapping, indent=2))
        cad_page.import_file(str(cad_source))
        QTest.mouseClick(cad_page.build_button, Qt.MouseButton.LeftButton)
        assert cad_page._engineering_result is not None, cad_page.status.text()
        assert cad_page._network.network_id == "CAD-E2E"
        assert cad_page._network.terminals[0].room_id == r_a.room_id
        assert cad_page._engineering_result.network_result.calculated_airflow_cfm == 525.0

        w1.systems = [{
            "name": "G01", "system_id": "G01", "total_btu": 25300.0,
            "sensible_btu": 22800.0, "cfm": 995.0, "heating_btu": 9300.0,
            "esp": 0.08, "status": "Added", "model": chosen.model,
        }]
        # Keep the application and calculation contexts on the same canonical
        # relationship registry. The CAD-only network is separate and must not
        # recreate the existing Supply terminal mapping.
        ctx.project_relationships = w1.project_relationships
        ctx.project_key = str(project_path.resolve())
        w1.project_room_service.rebind_project_context(ctx.project_key)

        # Save project via real App
        assert w1.save_project(str(project_path)) is True
        before_report_document = load_project(project_path)
        saved_relationships = before_report_document["engineering_data"]["project_relationships"]["relationships"]
        saved_ts_b_links = [
            row for row in saved_relationships
            if row.get("relationship_type") == "terminal_network"
            and row.get("terminal_id") == "TS-B"
        ]
        assert len(saved_ts_b_links) == 1, (
            "Exactly one canonical TS-B terminal-to-network relationship must be persisted."
        )
        assert saved_ts_b_links[0].get("network_id") == "SUP-E2E"
        assert saved_ts_b_links[0].get("node_id") == "NB"
        before_report_headers, before_report_rows, before_report_summary = (
            project_report_table(before_report_document)
        )
        before_report = tmp_path / "e2e-report-before-reload.md"
        export_project_report(before_report_document, before_report)
    finally:
        w1._shutdown_accepted = True
        w1.close()

    # 18-22. Reopen in a fresh App instance and verify identities, allocations, fingerprints, reports
    w2 = main.App()
    try:
        assert w2.open_project(str(project_path)) is True
        assert w2.cart["G01"]["indoor_unit_id"] == "IDU-E2E-1"
        assert w2.cart["G01"]["outdoor_component_id"] == "ODU-E2E-1"
        assert w2.cart["G01"]["selection_confirmed"] is True
        assert w2.project_components["outdoor_units"][0]["connected_indoor_unit_ids"] == ["IDU-E2E-1"]
        assert len(w2._p4_state["airflow_allocations"]) == 2
        assert len(w2._p4_state["return_terminals"]) == 2
        assert w2._p4_state["networks"]["SUP-E2E"]["result_snapshot"]["input_fingerprint"] == out_sup.input_fingerprint
        assert w2._p4_state["networks"]["RET-E2E"]["result_snapshot"]["input_fingerprint"] == out_ret.input_fingerprint
        assert w2._p4_state["networks"]["SUP-E2E"]["result_snapshot"]["dependency_status"] == "CURRENT"
        assert w2._p4_state["networks"]["RET-E2E"]["result_snapshot"]["dependency_status"] == "CURRENT"
        restored_room_ids = {
            room.project_room_id for room in w2.project_room_service.list_all_rooms()
        }
        assert {r_a.room_id, r_b.room_id}.issubset(restored_room_ids)
        restored_ts_b_links = [
            rel for rel in w2.project_relationships.relationships
            if rel.relationship_type is RelationshipType.TERMINAL_NETWORK
            and rel.terminal_id == "TS-B"
        ]
        assert len(restored_ts_b_links) == 1
        assert restored_ts_b_links[0].network_id == "SUP-E2E"
        assert restored_ts_b_links[0].node_id == "NB"
        saved_relationship_payloads = {
            row["relationship_id"]: row for row in saved_relationships
        }
        restored_relationship_payloads = {
            rel.relationship_id: rel.to_dict()
            for rel in w2.project_relationships.relationships
        }
        assert restored_relationship_payloads == saved_relationship_payloads
        assert w2.cad_page._engineering_result is not None
        assert w2.cad_page._engineering_result.input_fingerprint == (
            before_report_document["engineering_data"]["cad"]["result_snapshot"]["input_fingerprint"]
        )
        assert w2.cad_page._network.network_id == "CAD-E2E"

        # Current report export succeeds
        saved_doc = load_project(project_path)
        report_md = tmp_path / "e2e-report.md"
        export_project_report(saved_doc, report_md)
        assert "SUP-E2E" in report_md.read_text(encoding="utf-8")
        assert "CAD-E2E" in report_md.read_text(encoding="utf-8")

        assert w2.save_project(str(project_path)) is True
        after_report_document = load_project(project_path)
        after_rooms = after_report_document["engineering_data"]["unified_room_registry"].get("rooms", [])
        after_report_statuses = [
            room.get("relationship", {}).get("unified_dependencies", {}).get("report", {}).get("status")
            for room in after_rooms
        ]
        assert "STALE" in after_report_statuses, (
            "A network recalculation must invalidate the previously generated report dependency."
        )
        before_relationships = before_report_document["engineering_data"]["project_relationships"].get("relationships", [])
        after_relationships = after_report_document["engineering_data"]["project_relationships"].get("relationships", [])
        before_relationship_signature = sorted(json.dumps(item, sort_keys=True) for item in before_relationships)
        after_relationship_signature = sorted(json.dumps(item, sort_keys=True) for item in after_relationships)
        assert before_relationship_signature == after_relationship_signature, (
            "Project relationship registry changed during save/reopen: "
            f"added={sorted(set(after_relationship_signature) - set(before_relationship_signature))}, "
            f"removed={sorted(set(before_relationship_signature) - set(after_relationship_signature))}"
        )
        after_report_headers, after_report_rows, after_report_summary = (
            project_report_table(after_report_document)
        )
        def stable_report_rows(rows):
            return [
                row for row in rows
                if not (
                    row[0] == "Project Information"
                    and row[2] == "saved_at_utc"
                )
                and not (
                    row[0] == "Other Engineering Data"
                    and row[3] == "[]"
                    and row[1] in {"diagnostics", "cad_drawing_sources"}
                )
                # Room-registry dependency projections are reconstructed when
                # the canonical room service is rebound on Open. Their important
                # identities/statuses are asserted directly above; compare the
                # engineering report's stable result rows separately.
                and not (
                    row[0] == "Other Engineering Data"
                    and row[1] in {"unified_room_registry", "project_relationships"}
                )
                and not (
                    row[0] == "Other Engineering Data"
                    and row[1] == "project_relationships"
                    and row[2].startswith("relationships[")
                )
                and not (
                    row[0] == "Other Engineering Data"
                    and row[1] == "unified_room_registry"
                    and ".unified_dependencies.report." in row[2]
                )
            ]
        assert before_report_headers == after_report_headers
        assert stable_report_rows(before_report_rows) == stable_report_rows(after_report_rows)
        assert before_report_summary == after_report_summary
        after_report = tmp_path / "e2e-report-after-reload.md"
        export_project_report(after_report_document, after_report)
        assert "CAD-E2E" in after_report.read_text(encoding="utf-8")
        assert before_report.exists()

        # 23-24. Mutate upstream allocation/equipment -> verify stale & report rejection
        ctx2 = w2._equipment_context()
        ctx2.project_key = project_key
        invalidate_for_equipment_change(
            ctx2, w2._p4_state, affected_room_ids=(r_a.room_id,), reason="Upstream equipment changed",
        )
        assert w2._p4_state["diffuser_results"][r_a.room_id]["dependency_status"] == "STALE"
        assert w2._p4_state["networks"]["SUP-E2E"]["result_snapshot"]["dependency_status"] == "STALE"
        assert w2._p4_state["networks"]["RET-E2E"]["result_snapshot"]["dependency_status"] == "CURRENT"
        assert w2.save_project(str(project_path)) is True

        stale_doc = load_project(project_path)
        with pytest.raises(ValueError, match="Refusing to export project report"):
            export_project_report(stale_doc, tmp_path / "should-fail.md")
    finally:
        w2._shutdown_accepted = True
        w2.close()
