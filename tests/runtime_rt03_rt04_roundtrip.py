"""Independent-process application round trips for the exact RT-03 and RT-04 fixtures.

Usage:
  QT_QPA_PLATFORM=offscreen python tests/runtime_rt03_rt04_roundtrip.py create return /tmp/rt03
  QT_QPA_PLATFORM=offscreen python tests/runtime_rt03_rt04_roundtrip.py reopen return /tmp/rt03
  QT_QPA_PLATFORM=offscreen python tests/runtime_rt03_rt04_roundtrip.py create fitting /tmp/rt04
  QT_QPA_PLATFORM=offscreen python tests/runtime_rt03_rt04_roundtrip.py reopen fitting /tmp/rt04
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from openpyxl import load_workbook

from main import App


def fixture(kind: str) -> dict:
    if kind == "return":
        return {
            "network": {
                "network_id": "RET-RT03", "network_type": "RETURN",
                "nodes": [
                    {"node_id": "G-A", "node_type": "TERMINAL"},
                    {"node_id": "G-B", "node_type": "TERMINAL"},
                    {"node_id": "J", "node_type": "JUNCTION"},
                    {"node_id": "AHU", "node_type": "END"},
                ],
                "segments": [
                    {"segment_id": "RET-A", "start_node_id": "G-A", "end_node_id": "J", "length_ft": 10},
                    {"segment_id": "RET-B", "start_node_id": "G-B", "end_node_id": "J", "length_ft": 12},
                    {"segment_id": "RET-MAIN", "start_node_id": "J", "end_node_id": "AHU", "length_ft": 15},
                ],
                "terminals": [
                    {"terminal_id": "RA", "node_id": "G-A", "required_airflow_cfm": 400},
                    {"terminal_id": "RB", "node_id": "G-B", "required_airflow_cfm": 600},
                ],
                "source_node_id": "AHU", "sink_node_id": "AHU",
            },
            "options": {"max_velocity_fpm": 100000, "max_friction_inwg_100ft": 10,
                        "min_width_in": 8, "max_width_in": 48,
                        "min_height_in": 8, "max_height_in": 24},
            "fittings": [], "fan_boundary": {"fan_id": "RET-FAN", "air_density_kg_m3": 1.2},
        }
    if kind == "fitting":
        return {
            "network": {
                "network_id": "FIT-RT04-500", "network_type": "SUPPLY",
                "nodes": [{"node_id": "SRC", "node_type": "SOURCE"},
                          {"node_id": "TERM", "node_type": "TERMINAL"}],
                "segments": [{"segment_id": "S1", "start_node_id": "SRC",
                              "end_node_id": "TERM", "length_ft": 30}],
                "terminals": [{"terminal_id": "T1", "node_id": "TERM",
                               "required_airflow_cfm": 500}],
                "source_node_id": "SRC", "source_airflow_cfm": 500,
            },
            "options": {"max_velocity_fpm": 100000, "max_friction_inwg_100ft": 10,
                        "min_width_in": 8, "max_width_in": 48,
                        "min_height_in": 8, "max_height_in": 24},
            "fittings": [{
                "fitting_id": "RT04-ELBOW-500", "segment_id": "S1",
                "fitting_type": "OTHER", "airflow_cfm": 500,
                "air_density_kg_m3": 1.2, "reference_velocity_fpm": 1000,
                "coefficient": {
                    "coefficient_id": "RT04-K05", "fitting_type": "OTHER", "k": 0.5,
                    "reference_velocity": "USER_DEFINED", "source": "USER_SUPPLIED",
                    "source_reference": "Exact RT-04 roundtrip fixture",
                    "validity": "PROVISIONAL",
                },
            }],
            "fan_boundary": {"fan_id": "RT04-FAN", "air_density_kg_m3": 1.2},
        }
    raise ValueError(kind)


def flow_map(result) -> dict[str, float]:
    return {item.segment_id: item.calculated_airflow_cfm
            for item in result.network_result.segments}


def run(mode: str, kind: str, prefix: Path) -> None:
    app = QApplication([])
    window = App()
    page = window.duct_design_page
    project = prefix.with_suffix(".ductdx")
    evidence_path = prefix.with_suffix(".json")
    pdf_path = prefix.with_suffix(".pdf")
    xlsx_path = prefix.with_suffix(".xlsx")
    if mode == "create":
        page.engineering_input.setPlainText(json.dumps(fixture(kind), indent=2))
        QTest.mouseClick(page.calculate_network_button, Qt.MouseButton.LeftButton)
        app.processEvents()
        result = page._engineering_result
        assert result is not None, page.engineering_status.text()
        if kind == "return":
            assert result.network_result.network_type.value == "RETURN"
            assert flow_map(result) == {"RET-A": 400, "RET-B": 600, "RET-MAIN": 1000}
            assert result.network_result.calculated_airflow_cfm == 1000
            assert result.critical_path is None and result.fan_result is None
            expected_loss = None
        else:
            assert result.network_result.calculated_airflow_cfm == 500
            assert len(result.fitting_results) == 1
            loss = result.fitting_results[0]
            assert math.isclose(loss.pressure_loss_pa, 7.74192, rel_tol=0, abs_tol=0.002)
            sizing = result.network_result.segments[0].sizing_result
            assert math.isclose(sizing.fitting_loss_inwg, loss.pressure_loss_inwg, abs_tol=1e-12)
            assert math.isclose(sizing.total_modeled_loss_inwg,
                                sizing.straight_friction_loss_inwg + loss.pressure_loss_inwg,
                                abs_tol=1e-12)
            expected_loss = loss.pressure_loss_inwg
        assert window.save_project(str(project))
        assert page.export_engineering_report(str(pdf_path))
        assert page.export_engineering_report(str(xlsx_path))
        rows = list(load_workbook(xlsx_path, data_only=True).active.iter_rows(values_only=True))
        if kind == "return":
            excel_flows = {row[1]: row[2] for row in rows if row and row[0] == "Duct segment"}
            assert excel_flows == flow_map(result)
        else:
            excel_loss = next(row[4] for row in rows if row and row[0] == "Typed fitting")
            assert math.isclose(excel_loss, expected_loss, rel_tol=0, abs_tol=1e-12)
        pdf_text = subprocess.run(["pdftotext", str(pdf_path), "-"],
                                  check=True, capture_output=True, text=True).stdout
        if kind == "return":
            for segment_id in ("RET-A", "RET-B", "RET-MAIN"):
                assert segment_id in pdf_text
            assert "1000" in pdf_text
        else:
            assert "RT04-ELBOW-500" in pdf_text
            assert f"{expected_loss}" in pdf_text
        evidence = {
            "kind": kind, "project": str(project),
            "input_fingerprint": result.input_fingerprint,
            "input_fingerprint_schema": result.input_fingerprint_schema,
            "result_fingerprint": result.result_fingerprint,
            "result_fingerprint_schema": result.result_fingerprint_schema,
            "network_id": result.network_result.network_id,
            "network_type": result.network_result.network_type.value,
            "airflow_cfm": result.network_result.calculated_airflow_cfm,
            "segment_flows_cfm": flow_map(result),
            "fitting_loss_pa": result.fitting_results[0].pressure_loss_pa if result.fitting_results else None,
            "fitting_loss_inwg": expected_loss,
            "pdf": str(pdf_path), "xlsx": str(xlsx_path),
            "excel_rows": [list(row) for row in rows],
        }
        evidence_path.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    elif mode == "reopen":
        assert project.is_file() and evidence_path.is_file()
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        assert window.open_project(str(project))
        app.processEvents()
        result = page._engineering_result
        assert result is not None, page.engineering_status.text()
        assert result.input_fingerprint == evidence["input_fingerprint"]
        assert result.result_fingerprint == evidence["result_fingerprint"]
        assert result.network_result.network_id == evidence["network_id"]
        assert result.network_result.network_type.value == evidence["network_type"]
        assert result.network_result.calculated_airflow_cfm == evidence["airflow_cfm"]
        assert flow_map(result) == evidence["segment_flows_cfm"]
        QTest.mouseClick(page.calculate_network_button, Qt.MouseButton.LeftButton)
        app.processEvents()
        recalculated = page._engineering_result
        assert recalculated is not None
        assert recalculated.input_fingerprint == evidence["input_fingerprint"]
        assert recalculated.result_fingerprint == evidence["result_fingerprint"]
        reopened_pdf = prefix.with_name(prefix.name + "-reopened.pdf")
        reopened_xlsx = prefix.with_name(prefix.name + "-reopened.xlsx")
        assert page.export_engineering_report(str(reopened_pdf))
        assert page.export_engineering_report(str(reopened_xlsx))
        rows = list(load_workbook(reopened_xlsx, data_only=True).active.iter_rows(values_only=True))
        if kind == "return":
            excel_flows = {row[1]: row[2] for row in rows if row and row[0] == "Duct segment"}
            assert excel_flows == evidence["segment_flows_cfm"]
        else:
            excel_loss = next(row[4] for row in rows if row and row[0] == "Typed fitting")
            assert math.isclose(excel_loss, evidence["fitting_loss_inwg"], abs_tol=1e-12)
        pdf_text = subprocess.run(["pdftotext", str(reopened_pdf), "-"],
                                  check=True, capture_output=True, text=True).stdout
        assert evidence["network_id"] in pdf_text
        if kind == "fitting":
            assert f"{evidence['fitting_loss_inwg']}" in pdf_text
        evidence.update({"reopen_mode": mode,
                         "reopened_input_fingerprint": result.input_fingerprint,
                         "reopened_result_fingerprint": result.result_fingerprint,
                         "reopened_report_pdf": str(reopened_pdf),
                         "reopened_report_xlsx": str(reopened_xlsx)})
        evidence_path.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    else:
        raise ValueError(mode)
    window._project_dirty = False
    window.close()
    app.processEvents()
    window.conn.close()
    print(json.dumps(evidence, sort_keys=True))


if __name__ == "__main__":
    run(sys.argv[1], sys.argv[2], Path(sys.argv[3]))
