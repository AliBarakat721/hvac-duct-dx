"""Two-process real-App round trip for complete P4 + RT-01 persistence and reporting.

Run from repository root:
  QT_QPA_PLATFORM=offscreen python tests/runtime_p4_e2e_roundtrip.py create /tmp/hvac-p4-e2e
  QT_QPA_PLATFORM=offscreen python tests/runtime_p4_e2e_roundtrip.py reopen /tmp/hvac-p4-e2e
"""
from __future__ import annotations

import json
from hashlib import sha256
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))

from PySide6.QtWidgets import QApplication

from duct_design.engine import DuctDesignOptions
from duct_design.network import (
    DuctNetwork,
    DuctNetworkSegment,
    DuctNode,
    DuctTerminal,
    NetworkType,
    NodeType,
)
from duct_design.orchestrator import FanBoundaryInput
from extractors import RTFNativeText
from equipment_selection.requirements import EquipmentRequirement
from integration.airflow_allocation import AirflowAllocationRecord, apply_room_airflow_allocations
from integration.duct_network_integration import (
    ReturnAirTerminalRecord,
    map_terminal_to_network,
    run_integrated_duct_network,
    run_room_diffuser_selection,
)
from integration.equipment_cart_integration import confirm_equipment_selection
from tests.diffuser_test_support import approved_test_diffuser_service
from integration.p4_dependency_coordinator import (
    invalidate_for_equipment_change,
    record_p4_diffuser_result,
    record_p4_network_outcome,
    set_p4_allocations,
    set_p4_return_terminals,
)
from integration.project_relationships import AirTerminalKind
from integration.project_room_service import RoomCandidate
from main import App
from project_components import OutdoorUnitPlacement
from project_persistence import load_project
from project_reporting import export_project_report, project_report_table
from room_engineering.models import RoomEngineering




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


def _options() -> DuctDesignOptions:
    return DuctDesignOptions(
        max_velocity_fpm=1500.0,
        max_friction_inwg_100ft=0.5,
        min_width_in=8.0,
        max_width_in=48.0,
        min_height_in=8.0,
        max_height_in=24.0,
    )


def _report_signature(document: dict) -> tuple[str, int, str]:
    headers, rows, summary = project_report_table(document)
    payload = json.dumps(
        {"headers": headers, "rows": rows, "summary": summary},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return sha256(payload.encode("utf-8")).hexdigest(), len(rows), summary


def main(mode: str, prefix: Path) -> None:
    app = QApplication([])
    window = App()
    project = prefix.with_suffix(".ductdx")
    evidence_path = prefix.with_suffix(".json")
    report_pdf = prefix.with_name(prefix.name + "-project.pdf")
    report_xlsx = prefix.with_name(prefix.name + "-project.xlsx")
    project_key = str(project.resolve())

    if mode == "create":
        hap_text = RTFNativeText().extract(REPOSITORY_ROOT / "tests" / "hap" / "fixtures" / "G01.RTF")
        window._record_hap_import(hap_text)
        hap_rooms = window._p3_phase2_rooms()
        window.project_room_service.set_project_context(project_key)
        room_a, room_b = window.project_room_service.accept(
            "G01",
            [
                RoomCandidate("CAD-A", "Room 396", ((0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)), source_drawing="rt01.dxf", source_identifiers={"handle": "HA"}),
                RoomCandidate("CAD-B", "Room 596", ((6.0, 0.0), (12.0, 0.0), (12.0, 5.0), (6.0, 5.0)), source_drawing="rt01.dxf", source_identifiers={"handle": "HB"}),
            ],
        ).accepted
        window.project_room_service.confirm_source_mapping(
            room_a.room_id, "hap", hap_rooms[0].room_id, source_name=hap_rooms[0].room_name,
            source_system_id="G01", actor="Reviewer", reason="RT01 primary",
            engineering=_approved_test_engineering(hap_rooms[0]),
        )
        window.project_room_service.confirm_source_mapping(
            room_b.room_id, "hap", "G01:zone-1:space-sub", source_name="Room 596",
            source_system_id="G01", actor="Reviewer", reason="RT01 secondary",
            engineering=RoomEngineering(
                room_id="G01:zone-1:space-sub",
                room_name="Room 596",
                system_id="G01",
                validation_status="passed",
            ).to_dict(),
        )
        window.project_room_service.approve(room_a.room_id, actor="Reviewer", reason="Approved A")
        window.project_room_service.approve(room_b.room_id, actor="Reviewer", reason="Approved B")

        # Real catalog 992 CFM (53QDMT60-518 Medium @ 0.04 in.wg)
        req = EquipmentRequirement(
            room_id=room_a.room_id,
            room_name="Room 396",
            system_id="G01",
            application="duct_split",
            required_total_capacity_btuh=42000.0,
            required_sensible_capacity_btuh=33000.0,
            required_airflow_cfm=992.0,
            required_esp_inwg=0.04,
            provenance={"required_esp": {
                "status": "SOURCE_RECORDED",
                "value_inwg": 0.04,
                "source_reference": "G01.RTF#SYS-1 ESP",
                "source_kind": "HAP_IMPORT",
            }},
        )
        outcome = window.selection_service.candidates_for(req, fan_speed="Medium")
        chosen = next(c for c in outcome.acceptable if c.model == "53QDMT60-518")
        confirmed = window.selection_service.confirm(req, chosen, confirmed_by="runtime-p4")

        ctx = window._equipment_context()
        ctx.project_key = project_key
        confirm_equipment_selection(
            ctx, confirmed, indoor_unit_id="IDU-RT01",
            outdoor_unit=OutdoorUnitPlacement("ODU-RT01", 12.0, 3.0),
            served_room_ids=(room_a.room_id, room_b.room_id),
        )
        window.project_relationships = ctx.project_relationships

        allocs = [
            AirflowAllocationRecord(
                confirmed.equipment_id, room_a.room_id, 396.0, "CFM",
                system_id="G01", indoor_unit_id="IDU-RT01", project_key=project_key,
                room_required_airflow_cfm=396.0,
            ),
            AirflowAllocationRecord(
                confirmed.equipment_id, room_b.room_id, 596.0, "CFM",
                system_id="G01", indoor_unit_id="IDU-RT01", project_key=project_key,
                room_required_airflow_cfm=596.0,
            ),
        ]
        apply_room_airflow_allocations(ctx, allocs)
        set_p4_allocations(window._p4_state, allocs)

        diff_a = run_room_diffuser_selection(
            ctx, allocs[0], all_allocations=allocs, room_required_airflow_cfm=396.0,
            diffuser_placements=[{"id": "DIFF-A", "canonical_room_id": room_a.room_id, "geometry_revision": room_a.geometry_revision}],
            family="CCD-supply", diffuser_service=approved_test_diffuser_service(),
        )
        diff_b = run_room_diffuser_selection(
            ctx, allocs[1], all_allocations=allocs, room_required_airflow_cfm=596.0,
            diffuser_placements=[{"id": "DIFF-B", "canonical_room_id": room_b.room_id, "geometry_revision": room_b.geometry_revision}],
            family="CCD-supply", diffuser_service=approved_test_diffuser_service(),
        )
        record_p4_diffuser_result(window._p4_state, diff_a)
        record_p4_diffuser_result(window._p4_state, diff_b)

        sup_net = DuctNetwork(
            "SUP-P4", NetworkType.SUPPLY,
            (DuctNode("SRC", NodeType.SOURCE), DuctNode("J", NodeType.JUNCTION), DuctNode("NA", NodeType.TERMINAL), DuctNode("NB", NodeType.TERMINAL)),
            (DuctNetworkSegment("MAIN", "SRC", "J", 20.0), DuctNetworkSegment("BR-A", "J", "NA", 12.0), DuctNetworkSegment("BR-B", "J", "NB", 14.0)),
            (DuctTerminal("TS-A", "NA", 396.0, room_a.room_id), DuctTerminal("TS-B", "NB", 596.0, room_b.room_id)),
            "SRC", source_airflow_cfm=992.0,
        )
        ret_net = DuctNetwork(
            "RET-P4", NetworkType.RETURN,
            (DuctNode("RGA", NodeType.TERMINAL), DuctNode("RGB", NodeType.TERMINAL), DuctNode("RJ", NodeType.JUNCTION), DuctNode("AHU", NodeType.END)),
            (DuctNetworkSegment("RA", "RGA", "RJ", 10.0), DuctNetworkSegment("RB", "RGB", "RJ", 12.0), DuctNetworkSegment("RMAIN", "RJ", "AHU", 15.0)),
            (DuctTerminal("TR-A", "RGA", 320.0, room_a.room_id), DuctTerminal("TR-B", "RGB", 510.0, room_b.room_id)),
            "AHU", sink_node_id="AHU",
        )
        ret_recs = (
            ReturnAirTerminalRecord("RG-A", room_a.room_id, "G01", 320.0, "CFM", terminal_id="TR-A", network_id="RET-P4", project_key=project_key),
            ReturnAirTerminalRecord("RG-B", room_b.room_id, "G01", 510.0, "CFM", terminal_id="TR-B", network_id="RET-P4", project_key=project_key),
        )
        set_p4_return_terminals(window._p4_state, ret_recs)
        map_terminal_to_network(ctx, air_terminal_id="DIFF-A", air_terminal_kind=AirTerminalKind.DIFFUSER, project_room_id=room_a.room_id, system_id="G01", terminal_id="TS-A", network=sup_net, node_id="NA")
        map_terminal_to_network(ctx, air_terminal_id="DIFF-B", air_terminal_kind=AirTerminalKind.DIFFUSER, project_room_id=room_b.room_id, system_id="G01", terminal_id="TS-B", network=sup_net, node_id="NB")
        map_terminal_to_network(ctx, air_terminal_id="RG-A", air_terminal_kind=AirTerminalKind.RETURN_GRILLE, project_room_id=room_a.room_id, system_id="G01", terminal_id="TR-A", network=ret_net, node_id="RGA")
        map_terminal_to_network(ctx, air_terminal_id="RG-B", air_terminal_kind=AirTerminalKind.RETURN_GRILLE, project_room_id=room_b.room_id, system_id="G01", terminal_id="TR-B", network=ret_net, node_id="RGB")
        window.project_relationships = ctx.project_relationships

        all_nets = (sup_net, ret_net)
        sys_ids = {"SUP-P4": "G01", "RET-P4": "G01"}
        out_sup = run_integrated_duct_network(
            ctx, sup_net, _options(), system_id="G01",
            fan_boundary=FanBoundaryInput("FAN-1", "in", "out", 500.0, 800.0, True, True, 1.2),
            allocations=allocs,
            diffuser_results_by_room={room_a.room_id: diff_a, room_b.room_id: diff_b},
            all_networks=all_nets, network_system_ids=sys_ids,
        )
        out_ret = run_integrated_duct_network(
            ctx, ret_net, _options(), system_id="G01",
            return_terminals=ret_recs,
            all_networks=all_nets, network_system_ids=sys_ids,
        )
        record_p4_network_outcome(window._p4_state, sup_net, out_sup)
        record_p4_network_outcome(window._p4_state, ret_net, out_ret)

        window.systems = [{
            "name": "G01", "system_id": "G01", "total_btu": 42000.0,
            "sensible_btu": 33000.0, "cfm": 992.0, "heating_btu": 0.0,
            "esp": 0.04, "status": "Added", "model": chosen.model,
        }]
        assert window.save_project(str(project))
        doc = load_project(project)
        report_signature, report_row_count, report_summary = _report_signature(doc)
        export_project_report(doc, report_pdf)
        export_project_report(doc, report_xlsx)

        evidence = {
            "mode": "create",
            "room_a_id": room_a.room_id,
            "room_b_id": room_b.room_id,
            "equipment_model": chosen.model,
            "catalog_airflow_cfm": chosen.catalog_airflow_cfm,
            "room_a_allocated_cfm": 396.0,
            "room_b_allocated_cfm": 596.0,
            "supply_total_cfm": out_sup.engineering_result.network_result.calculated_airflow_cfm,
            "return_total_cfm": out_ret.engineering_result.network_result.calculated_airflow_cfm,
            "sup_input_fingerprint": out_sup.input_fingerprint,
            "sup_result_fingerprint": out_sup.result_fingerprint,
            "ret_input_fingerprint": out_ret.input_fingerprint,
            "ret_result_fingerprint": out_ret.result_fingerprint,
            "report_signature": report_signature,
            "report_row_count": report_row_count,
            "report_summary": report_summary,
            "pdf_bytes": report_pdf.stat().st_size,
            "xlsx_bytes": report_xlsx.stat().st_size,
        }
        evidence_path.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        window._shutdown_accepted = True
        window.close()
        app.processEvents()
        window.conn.close()
        print(json.dumps(evidence, sort_keys=True))
        return

    assert mode == "reopen"
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    assert window.open_project(str(project))
    assert window.cart["G01"]["catalog_airflow_cfm"] == 992.0
    assert window.cart["G01"]["indoor_unit_id"] == "IDU-RT01"
    assert window.cart["G01"]["outdoor_component_id"] == "ODU-RT01"
    assert window._p4_state["networks"]["SUP-P4"]["result_snapshot"]["input_fingerprint"] == evidence["sup_input_fingerprint"]
    assert window._p4_state["networks"]["RET-P4"]["result_snapshot"]["input_fingerprint"] == evidence["ret_input_fingerprint"]
    reopened_doc = load_project(project)
    report_signature, report_row_count, report_summary = _report_signature(reopened_doc)
    assert report_signature == evidence["report_signature"]
    assert report_row_count == evidence["report_row_count"]
    assert report_summary == evidence["report_summary"]

    # Mutate upstream -> verify stale & report blocking
    ctx2 = window._equipment_context()
    ctx2.project_key = project_key
    invalidate_for_equipment_change(
        ctx2, window._p4_state, affected_room_ids=(evidence["room_a_id"],), reason="Equipment modified in reopen check",
    )
    assert window.save_project(str(project))
    stale_doc = load_project(project)
    blocked = False
    try:
        export_project_report(stale_doc, prefix.with_name(prefix.name + "-blocked.pdf"))
    except ValueError:
        blocked = True
    assert blocked, "Stale project report export should have been rejected"
    evidence["reopen_verified"] = True
    evidence["report_parity"] = True
    evidence["stale_export_blocked"] = True
    evidence_path.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    window._shutdown_accepted = True
    window.close()
    app.processEvents()
    window.conn.close()
    print(json.dumps(evidence, sort_keys=True))


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
