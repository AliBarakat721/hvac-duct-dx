"""Two-process real-App round trip for connected-network persistence/reporting.

Run from the repository root with:
  QT_QPA_PLATFORM=offscreen /tmp/hvac-validation-venv/bin/python tests/runtime_app_roundtrip.py create /tmp/hvac-rt08
  QT_QPA_PLATFORM=offscreen /tmp/hvac-validation-venv/bin/python tests/runtime_app_roundtrip.py reopen /tmp/hvac-rt08
The separate commands ensure the first QApplication process has terminated
before the second one loads the saved project.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
import ezdxf
from openpyxl import load_workbook

from main import App
from project_persistence import load_project


def main(mode: str, prefix: Path) -> None:
    app = QApplication([])
    window = App()
    project = prefix.with_suffix(".ductdx")
    pdf_path = prefix.with_suffix(".pdf")
    xlsx_path = prefix.with_suffix(".xlsx")
    evidence_path = prefix.with_suffix(".json")
    cad_pdf = prefix.with_name(prefix.name + "-cad.pdf")
    cad_xlsx = prefix.with_name(prefix.name + "-cad.xlsx")

    if mode == "create":
        page = window.duct_design_page
        workflow = json.loads(page.engineering_input.toPlainText())
        workflow["fittings"] = [{
            "fitting_id": "RT08-ELBOW", "segment_id": "MAIN",
            "fitting_type": "ELBOW_90_RECTANGULAR", "airflow_cfm": 2500,
            "air_density_kg_m3": 1.2, "reference_velocity_fpm": 1000,
            "coefficient": {
                "coefficient_id": "RT08-K05", "fitting_type": "ELBOW_90_RECTANGULAR",
                "k": 0.5, "reference_velocity": "USER_DEFINED",
                "source": "USER_SUPPLIED", "source_reference": "RT08 explicit fixture",
                "validity": "PROVISIONAL",
            },
        }]
        workflow["fan_boundary"] = {
            "fan_id": "RT08-FAN", "air_density_kg_m3": 1.2,
            "inlet_reference": "fan inlet plane", "outlet_reference": "fan outlet plane",
            "inlet_velocity_fpm": 500, "outlet_velocity_fpm": 800,
            "boundaries_defined": True, "known_components_complete": True,
        }
        component_types = [
            "FILTER", "COOLING_COIL", "HEATING_COIL", "DAMPER",
            "EQUIPMENT", "LOUVER", "ATTENUATOR", "OTHER",
        ]
        workflow["fan_boundary"]["inventory"] = {
            "fan_id": "RT08-FAN", "arrangement": "DRAW_THROUGH",
            "inlet_reference": "fan inlet plane", "outlet_reference": "fan outlet plane",
            "reviewed_component_types": component_types,
            "components": [
                {
                    "component_id": f"{kind}-NONE",
                    "component_type": kind,
                    "disposition": "NOT_INSTALLED",
                }
                for kind in component_types
            ],
        }
        page.engineering_input.setPlainText(json.dumps(workflow, indent=2))
        page.fan_boundary_input.setPlainText(json.dumps(workflow["fan_boundary"], indent=2))
        QTest.mouseClick(page.calculate_network_button, Qt.MouseButton.LeftButton)
        app.processEvents()
        result = page._engineering_result
        assert result is not None, page.engineering_status.text()
        assert result.network_result.calculated_airflow_cfm == 2500.0
        assert len(result.fitting_results) == 1
        assert result.fitting_results[0].fitting_id == "RT08-ELBOW"
        assert result.fan_result is not None and result.fan_result.fan_total_pressure_inwg is not None
        assert window.save_project(str(project))
        assert page.export_engineering_report(str(pdf_path))
        assert page.export_engineering_report(str(xlsx_path))

        cad_source = prefix.with_name(prefix.name + "-room.dxf")
        drawing = ezdxf.new("R2013")
        drawing.header["$INSUNITS"] = 1
        for layer in ("SUPPLY-DUCT", "SUPPLY-DIFFUSER", "ROOM-BOUNDARY"):
            drawing.layers.new(layer)
        modelspace = drawing.modelspace()
        modelspace.add_line((0, 0), (200, 0), dxfattribs={"layer": "SUPPLY-DUCT"})
        modelspace.add_circle((200, 0), 3, dxfattribs={"layer": "SUPPLY-DIFFUSER"})
        room_entity = modelspace.add_lwpolyline(
            [(0, 10), (100, 10), (100, 50), (50, 50), (50, 40), (0, 40)],
            close=True, dxfattribs={"layer": "ROOM-BOUNDARY"},
        )
        drawing.saveas(cad_source)
        cad_page = window.cad_page
        cad_page.unit_combo.setCurrentIndex(cad_page.unit_combo.findData("inches"))
        cad_page.import_file(str(cad_source))
        cad_entities = cad_page.cad_import.entities
        duct = next(item for item in cad_entities if item.layer == "SUPPLY-DUCT")
        terminal = next(item for item in cad_entities if item.layer == "SUPPLY-DIFFUSER")
        mapping = {
            "network_id": "CAD-RT08", "network_type": "SUPPLY",
            "layer_categories": {"SUPPLY-DUCT": "supply_duct", "SUPPLY-DIFFUSER": "diffuser"},
            "segment_handles": [duct.handle], "source_or_sink_coordinate": [0, 0], "tolerance": 0.001,
            "terminal_mappings": [{"handle": terminal.handle, "terminal_id": "CAD-T1",
                "airflow_cfm": 525, "node_coordinate": [200, 0], "category": "diffuser",
                "room_id": "ROOM-MANUAL"}],
            "rooms": [{"handle": room_entity.dxf.handle, "room_id": "ROOM-MANUAL", "height_m": 3}],
        }
        cad_page.mapping_json.setPlainText(json.dumps(mapping, indent=2))
        cad_page.import_file(str(cad_source))
        cad_mapping = json.loads(cad_page.mapping_json.toPlainText())
        assert cad_mapping["terminal_mappings"][0]["assignment_source"] == "manual"
        assert cad_mapping["segment_assignment_sources"][duct.handle] == "automatic"
        QTest.mouseClick(cad_page.build_button, Qt.MouseButton.LeftButton)
        app.processEvents()
        cad_result = cad_page._engineering_result
        assert cad_result is not None, cad_page.status.text()
        assert cad_result.network_result.calculated_airflow_cfm == 525
        assert len(cad_page._room_assignments["ROOM-MANUAL"]["vertices"]) == 6
        assert cad_page.export_report(str(cad_pdf))
        assert cad_page.export_report(str(cad_xlsx))
        cad_rows = list(load_workbook(cad_xlsx, data_only=True).active.iter_rows(values_only=True))
        cad_excel_network = next(row for row in cad_rows if row and row[0] == "Network")
        assert cad_excel_network[1] == cad_result.network_result.network_id
        assert math.isclose(cad_excel_network[2], cad_result.network_result.calculated_airflow_cfm,
                            rel_tol=0, abs_tol=1e-12)
        cad_pdf_text = subprocess.run(
            ["pdftotext", str(cad_pdf), "-"], check=True,
            capture_output=True, text=True,
        ).stdout
        assert cad_result.network_result.network_id in cad_pdf_text
        assert f"{cad_result.network_result.calculated_airflow_cfm:g}" in cad_pdf_text
        assert window.save_project(str(project))
        expected_critical = result.critical_path.critical_path_pressure_loss_inwg
        workbook_rows = list(load_workbook(xlsx_path, data_only=True).active.iter_rows(values_only=True))
        excel_critical = next(row[5] for row in workbook_rows if row and row[0] == "Critical path")
        excel_fitting = next(row[4] for row in workbook_rows if row and row[0] == "Typed fitting")
        excel_fan = next(row[5] for row in workbook_rows if row and row[0] == "Fan pressure")
        assert math.isclose(excel_critical, expected_critical, rel_tol=0, abs_tol=1e-12)
        assert math.isclose(excel_fitting, result.fitting_results[0].pressure_loss_inwg, rel_tol=0, abs_tol=1e-12)
        assert math.isclose(excel_fan, result.fan_result.fan_total_pressure_inwg, rel_tol=0, abs_tol=1e-12)
        pdf_text = subprocess.run(
            ["pdftotext", str(pdf_path), "-"], check=True,
            capture_output=True, text=True,
        ).stdout
        assert f"{expected_critical}" in pdf_text
        assert "RT08-ELBOW" in pdf_text and f"{result.fan_result.fan_total_pressure_inwg}" in pdf_text
        saved = load_project(project)
        saved_data = saved["engineering_data"]["duct_design"]
        assert saved_data["result_snapshot"]["input_fingerprint"] == result.input_fingerprint
        evidence = {
            "process_mode": mode,
            "project": str(project),
            "input_fingerprint": result.input_fingerprint,
            "input_fingerprint_schema": result.input_fingerprint_schema,
            "result_fingerprint": result.result_fingerprint,
            "result_fingerprint_schema": result.result_fingerprint_schema,
            "network_type": result.network_result.network_type.value,
            "network_id": result.network_result.network_id,
            "calculated_airflow_cfm": result.network_result.calculated_airflow_cfm,
            "segments": [
                {"segment_id": segment.segment_id,
                 "calculated_airflow_cfm": segment.calculated_airflow_cfm}
                for segment in result.network_result.segments
            ],
            "critical_terminal_id": result.critical_path.critical_terminal_id,
            "critical_path_loss_inwg": expected_critical,
            "xlsx_critical_path_loss_inwg": excel_critical,
            "xlsx_fitting_loss_inwg": excel_fitting,
            "xlsx_fan_total_pressure_inwg": excel_fan,
            "pdf_contains_critical_path_loss": True,
            "fitting_id": result.fitting_results[0].fitting_id,
            "fitting_loss_pa": result.fitting_results[0].pressure_loss_pa,
            "fan_total_pressure_inwg": result.fan_result.fan_total_pressure_inwg,
            "cad_network_id": cad_result.network_result.network_id,
            "cad_airflow_cfm": cad_result.network_result.calculated_airflow_cfm,
            "cad_input_fingerprint": cad_result.input_fingerprint,
            "cad_result_fingerprint": cad_result.result_fingerprint,
            "cad_manual_room_id": "ROOM-MANUAL",
            "cad_terminal_assignment_source": cad_mapping["terminal_mappings"][0]["assignment_source"],
            "cad_segment_assignment_source": cad_mapping["segment_assignment_sources"][duct.handle],
            "cad_room_vertex_count": len(cad_page._room_assignments["ROOM-MANUAL"]["vertices"]),
            "cad_pdf_bytes": cad_pdf.stat().st_size,
            "cad_xlsx_bytes": cad_xlsx.stat().st_size,
            "cad_xlsx_network_id": cad_excel_network[1],
            "cad_xlsx_airflow_cfm": cad_excel_network[2],
            "cad_pdf_contains_network_id": True,
            "cad_pdf_contains_airflow": True,
            "fan_status": result.fan_result.status.value if result.fan_result else None,
            "pdf": {"path": str(pdf_path), "bytes": pdf_path.stat().st_size},
            "xlsx": {"path": str(xlsx_path), "bytes": xlsx_path.stat().st_size},
        }
        evidence_path.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        window.close()
        app.processEvents()
        assert window._shutdown_accepted
        window.conn.close()
        print(json.dumps(evidence, sort_keys=True))
        return

    if mode != "reopen":
        raise ValueError(f"Unsupported mode: {mode}")
    assert project.is_file(), f"Missing project from create process: {project}"
    assert window.open_project(str(project))
    app.processEvents()
    page = window.duct_design_page
    restored = page._engineering_result
    assert restored is not None, "No recalculated result on project reopen"
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    assert restored.input_fingerprint == evidence["input_fingerprint"]
    assert restored.result_fingerprint == evidence["result_fingerprint"]
    assert restored.network_result.calculated_airflow_cfm == evidence["calculated_airflow_cfm"]
    assert math.isclose(
        restored.critical_path.critical_path_pressure_loss_inwg,
        evidence["critical_path_loss_inwg"], rel_tol=0, abs_tol=1e-12,
    )
    assert len(restored.fitting_results) == 1
    assert restored.fitting_results[0].fitting_id == evidence["fitting_id"]
    assert math.isclose(
        restored.fitting_results[0].pressure_loss_pa,
        evidence["fitting_loss_pa"], rel_tol=0, abs_tol=1e-12,
    )
    assert math.isclose(
        restored.fan_result.fan_total_pressure_inwg,
        evidence["fan_total_pressure_inwg"], rel_tol=0, abs_tol=1e-12,
    )
    assert page.engineering_input.toPlainText() == load_project(project)[
        "engineering_data"]["duct_design"]["input_json"]
    cad_page = window.cad_page
    cad_saved = load_project(project)["engineering_data"]["cad"]
    assert cad_page._engineering_result is not None
    assert cad_page._engineering_result.input_fingerprint == evidence["cad_input_fingerprint"]
    assert cad_page._engineering_result.result_fingerprint == evidence["cad_result_fingerprint"]
    assert cad_page._network.network_id == evidence["cad_network_id"]
    assert cad_page._engineering_result.network_result.calculated_airflow_cfm == evidence["cad_airflow_cfm"]
    cad_snapshot = cad_page._engineering_result
    assert cad_page._room_assignments["ROOM-MANUAL"]["handle"]
    assert cad_saved["room_assignments"]["ROOM-MANUAL"]["room_id"] == "ROOM-MANUAL"
    reopened_cad_mapping = json.loads(cad_saved["mapping_json"])
    assert reopened_cad_mapping["terminal_mappings"][0]["assignment_source"] == evidence[
        "cad_terminal_assignment_source"
    ] == "manual"
    saved_duct_handle = reopened_cad_mapping["segment_handles"][0]
    assert reopened_cad_mapping["segment_assignment_sources"][saved_duct_handle] == evidence[
        "cad_segment_assignment_source"
    ] == "automatic"
    QTest.mouseClick(page.calculate_network_button, Qt.MouseButton.LeftButton)
    app.processEvents()
    recalculated = page._engineering_result
    assert recalculated is not None
    assert recalculated.input_fingerprint == restored.input_fingerprint
    assert math.isclose(
        recalculated.critical_path.critical_path_pressure_loss_inwg,
        evidence["critical_path_loss_inwg"], rel_tol=0, abs_tol=1e-12,
    )
    assert page.export_engineering_report(str(prefix.with_name(prefix.name + "-reopened.pdf")))
    assert page.export_engineering_report(str(prefix.with_name(prefix.name + "-reopened.xlsx")))
    assert cad_page.export_report(str(prefix.with_name(prefix.name + "-cad-reopened.pdf")))
    assert cad_page.export_report(str(prefix.with_name(prefix.name + "-cad-reopened.xlsx")))
    cad_reopened_xlsx = prefix.with_name(prefix.name + "-cad-reopened.xlsx")
    cad_reopened_pdf = prefix.with_name(prefix.name + "-cad-reopened.pdf")
    reopened_pdf = prefix.with_name(prefix.name + "-reopened.pdf")
    reopened_xlsx = prefix.with_name(prefix.name + "-reopened.xlsx")
    cad_reopened_rows = list(load_workbook(cad_reopened_xlsx, data_only=True).active.iter_rows(values_only=True))
    cad_reopened_network = next(row for row in cad_reopened_rows if row and row[0] == "Network")
    assert cad_reopened_network[1] == evidence["cad_xlsx_network_id"]
    assert math.isclose(cad_reopened_network[2], evidence["cad_xlsx_airflow_cfm"],
                        rel_tol=0, abs_tol=1e-12)
    cad_reopened_pdf_text = subprocess.run(
        ["pdftotext", str(cad_reopened_pdf), "-"], check=True,
        capture_output=True, text=True,
    ).stdout
    assert evidence["cad_network_id"] in cad_reopened_pdf_text
    assert f"{evidence['cad_airflow_cfm']:g}" in cad_reopened_pdf_text
    reopened_rows = list(load_workbook(reopened_xlsx, data_only=True).active.iter_rows(values_only=True))
    assert math.isclose(
        next(row[4] for row in reopened_rows if row and row[0] == "Typed fitting"),
        evidence["xlsx_fitting_loss_inwg"], rel_tol=0, abs_tol=1e-12,
    )
    assert math.isclose(
        next(row[5] for row in reopened_rows if row and row[0] == "Fan pressure"),
        evidence["xlsx_fan_total_pressure_inwg"], rel_tol=0, abs_tol=1e-12,
    )
    reopened_pdf_text = subprocess.run(
        ["pdftotext", str(reopened_pdf), "-"], check=True,
        capture_output=True, text=True,
    ).stdout
    assert "RT08-ELBOW" in reopened_pdf_text
    assert f"{evidence['fan_total_pressure_inwg']}" in reopened_pdf_text
    evidence.update({
        "reopen_process_mode": mode,
        "reopened_input_fingerprint": restored.input_fingerprint,
        "recalculated_input_fingerprint": recalculated.input_fingerprint,
        "reopened_airflow_cfm": restored.network_result.calculated_airflow_cfm,
        "cad_reopened_input_fingerprint": cad_snapshot.input_fingerprint,
        "cad_reopened_result_fingerprint": cad_snapshot.result_fingerprint,
        "cad_reopened_report_network_id": cad_reopened_network[1],
        "cad_reopened_report_airflow_cfm": cad_reopened_network[2],
        "reopened_report_pdf_bytes": prefix.with_name(prefix.name + "-reopened.pdf").stat().st_size,
        "reopened_report_xlsx_bytes": prefix.with_name(prefix.name + "-reopened.xlsx").stat().st_size,
    })
    evidence_path.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    window._project_dirty = False
    window.close()
    app.processEvents()
    assert window._shutdown_accepted
    window.conn.close()
    print(json.dumps(evidence, sort_keys=True))


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
