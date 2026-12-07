import json
from pathlib import Path
from types import SimpleNamespace

from project_persistence import (
    PROJECT_SCHEMA_VERSION, create_project_document, load_project, save_project,
)
from project_reporting import export_project_report, project_report_table


def _settings():
    return {
        "diffuser_application": "office_priv",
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


def _persisted_project(tmp_path: Path) -> dict:
    equipment = {
        "model": "DX-18",
        "catalog": "sample_catalog",
        "class_kbtu": 18.0,
        "total_btu": 18000.0,
        "sensible_btu": 15000.0,
        "cfm": 600.0,
        "esp": 0.1,
        "outdoor": 43.0,
        "fan": "High",
        "status": "SUITABLE",
        "equipment_served_systems": ["ROOM-1"],
        "room_airflow_allocations": {"ROOM-1": 600.0},
    }
    document = create_project_document(
        {"SYS-1": equipment}, _settings(),
        systems=[{"system_id": "SYS-1", "rooms": [{"room_id": "ROOM-1"}]}],
        project_name="Report Fixture",
        engineering_data={
            "duct_design": {
                "input_json": "{\"network_id\":\"NET-1\"}",
                "result_snapshot": {
                    "network_result": {"calculated_airflow_cfm": 600.0},
                    "critical_path": {
                        "critical_terminal_id": "T-1",
                        "critical_path_pressure_loss_inwg": 0.42,
                    },
                },
            },
            "cad": {
                "room_assignments": {"ROOM-1": "G01"},
                "manual_assignments": [{"room_id": "ROOM-1", "handle": "H-19"}],
                "result_snapshot": {"input_fingerprint": "cad-fingerprint"},
            },
        },
    )
    path = tmp_path / "report-fixture.ductdx"
    save_project(path, document)
    return load_project(path)


def test_project_report_includes_saved_data_and_provenance(tmp_path):
    document = _persisted_project(tmp_path)

    headers, rows, summary = project_report_table(document)

    assert headers == ("Section", "Record", "Field", "Value", "Source")
    assert "no engineering calculations" in summary
    indexed_rows = {(row[0], row[2], row[4]): row[3] for row in rows}
    assert indexed_rows[("Equipment & Airflow", "model", "project.cart[0].equipment")] == "DX-18"
    assert indexed_rows[(
        "Equipment & Airflow", "room_airflow_allocations.ROOM-1",
        "project.cart[0].equipment",
    )] == 600.0
    assert indexed_rows[(
        "Duct Network Calculations", "critical_path.critical_path_pressure_loss_inwg",
        "project.engineering_data.duct_design.result_snapshot",
    )] == 0.42
    assert indexed_rows[(
        "CAD Geometry & Assignments", "manual_assignments[0].handle",
        "project.engineering_data.cad",
    )] == "H-19"


def test_export_project_report_writes_project_markdown(tmp_path):
    document = _persisted_project(tmp_path)
    path = export_project_report(document, tmp_path / "project-report.md")

    contents = path.read_text(encoding="utf-8")
    assert contents.startswith("# Duct DX Unified Engineering Project Report")
    assert "Report Fixture" in contents
    assert "DX-18" in contents
    assert "critical_path_pressure_loss_inwg" in contents
    assert "project.engineering_data.duct_design.result_snapshot" in contents
    assert json.loads(json.dumps(document))["schema_version"] == PROJECT_SCHEMA_VERSION


def test_project_report_exports_excel_and_word_with_unified_title(tmp_path):
    from docx import Document
    from openpyxl import load_workbook

    document = _persisted_project(tmp_path)
    spreadsheet = export_project_report(document, tmp_path / "project-report.xlsx")
    workbook = load_workbook(spreadsheet, read_only=True, data_only=True)
    worksheet = workbook["Selection"]
    assert worksheet["A1"].value == "Duct DX Unified Engineering Project Report"
    assert any("DX-18" in str(cell.value)
               for row in worksheet.iter_rows() for cell in row)
    workbook.close()

    word = export_project_report(document, tmp_path / "project-report.docx")
    report = Document(word)
    assert report.paragraphs[0].text == "Duct DX Unified Engineering Project Report"
    assert any("DX-18" in cell.text
               for row in report.tables[0].rows for cell in row.cells)


def test_reports_page_exports_the_saved_project_model(tmp_path, monkeypatch):
    from ui_shell import _generate_project_report
    import ui_shell

    _persisted_project(tmp_path)
    target = tmp_path / "from-ui.md"
    monkeypatch.setattr(
        ui_shell.QFileDialog, "getSaveFileName",
        lambda *_args, **_kwargs: (str(target), "Markdown Files (*.md)"),
    )
    status = SimpleNamespace(setText=lambda value: setattr(status, "text", value))
    app = SimpleNamespace(
        _project_path=str(tmp_path / "report-fixture.ductdx"),
        _project_dirty=False,
        export_format=SimpleNamespace(currentText=lambda: "Markdown (.md)"),
        rep_status=status,
    )

    _generate_project_report(app)

    assert "DX-18" in target.read_text(encoding="utf-8")
    assert "exported" in status.text
