from __future__ import annotations

import json
import os

import ezdxf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_rt05_invalid_critical_path_is_blocked_visibly_by_qt_action(
    qapp, monkeypatch,
):
    from duct_design.qt_page import DuctDesignTab

    warnings = []
    monkeypatch.setattr(
        QMessageBox, "warning",
        staticmethod(lambda *args, **kwargs: warnings.append(args[2])),
    )
    page = DuctDesignTab()
    QTest.mouseClick(page.calculate_network_button, Qt.MouseButton.LeftButton)
    assert page._engineering_result is not None
    assert page.export_engineering_button.isEnabled()

    invalid = json.loads(page.engineering_input.toPlainText())
    invalid["network"]["segments"] = [
        row for row in invalid["network"]["segments"]
        if row["segment_id"] != "BR-B"
    ]
    page.engineering_input.setPlainText(json.dumps(invalid))
    QTest.mouseClick(page.calculate_network_button, Qt.MouseButton.LeftButton)
    qapp.processEvents()

    assert page._engineering_result is None
    assert not page.export_engineering_button.isEnabled()
    assert "not completed" in page.engineering_status.text().lower()
    assert page.engineering_status.text().strip()
    assert warnings and warnings[-1].strip()
    assert warnings[-1] in page.engineering_status.text()
    assert "not connected to source" in page.engineering_status.text().lower()
    assert "0 cfm" not in page.engineering_status.text().lower()
    assert "pass" not in page.engineering_status.text().lower()
    page.close()


def _settings():
    return {
        "diffuser_application": "Office (Private)",
        "diffuser_type": "Circular (CCD)",
        "diffuser_max_nc": 35.0,
        "diffuser_max_dp_inwg": 0.2,
        "energy_hours_per_year": 2000,
        "energy_tariff": "0.20",
        "energy_currency": "USD",
        "diffuser_room_width_ft": 20.0,
        "diffuser_room_length_ft": 20.0,
        "diffuser_ceiling_height_ft": 10.0,
    }


def _write_report(page, tmp_path, name):
    from project_persistence import create_project_document, load_project, save_project
    from project_reporting import export_project_report

    project_path = tmp_path / f"{name}.ductdx"
    document = create_project_document(
        {}, _settings(), project_name=name,
        engineering_data={"cad": page.to_project_data()},
    )
    save_project(project_path, document)
    report_path = tmp_path / f"{name}.md"
    export_project_report(load_project(project_path), report_path)
    return report_path.read_text(encoding="utf-8")


def test_rt07_cad_reimport_change_delete_and_reidentify_invalidate_report(
    qapp, tmp_path,
):
    from duct_design.cad.qt_page import CadIntegrationPage

    source = tmp_path / "rt07-source.dxf"
    document = ezdxf.new("R2013")
    document.header["$INSUNITS"] = 1
    document.layers.new("SUPPLY-DUCT")
    document.layers.new("SUPPLY-DIFFUSER")
    modelspace = document.modelspace()
    duct = modelspace.add_line((0, 0), (100, 0), dxfattribs={"layer": "SUPPLY-DUCT"})
    diffuser = modelspace.add_circle(
        (100, 0), 3, dxfattribs={"layer": "SUPPLY-DIFFUSER"},
    )
    duct_handle, diffuser_handle = duct.dxf.handle, diffuser.dxf.handle
    document.saveas(source)

    page = CadIntegrationPage()
    page.unit_combo.setCurrentIndex(page.unit_combo.findData("inches"))
    page.import_file(str(source))
    mapping = json.loads(page.mapping_json.toPlainText())
    mapping["network_id"] = "CAD-RT07"
    mapping["source_or_sink_coordinate"] = [0, 0]
    terminal = mapping["terminal_mappings"][0]
    terminal.update(
        terminal_id="MANUAL-RT07", airflow_cfm=500,
        node_coordinate=[100, 0], room_id="ROOM-RT07",
        assignment_source="manual", assignment_status="resolved",
    )
    mapping["segment_handles"] = [duct_handle]
    page.mapping_json.setPlainText(json.dumps(mapping))
    page.import_file(str(source))
    QTest.mouseClick(page.build_button, Qt.MouseButton.LeftButton)
    assert page._engineering_result is not None, page.status.text()

    edited = ezdxf.readfile(source)
    edited.modelspace().query(f"LINE[handle=='{duct_handle}']").first.dxf.end = (105, 0, 0)
    edited.modelspace().query(
        f"CIRCLE[handle=='{diffuser_handle}']"
    ).first.dxf.center = (105, 0, 0)
    edited.saveas(source)
    page.import_file(str(source))
    changed = json.loads(page.mapping_json.toPlainText())
    assert changed["terminal_mappings"][0]["assignment_status"] == "review_geometry_changed"
    assert page.to_project_data()["result_snapshot"] is None
    QTest.mouseClick(page.build_button, Qt.MouseButton.LeftButton)
    assert page._engineering_result is None
    changed_report = _write_report(page, tmp_path, "rt07-changed")
    assert "review_geometry_changed" in changed_report
    assert "result_snapshot" in changed_report

    changed["mapping_diagnostics"] = []
    changed["terminal_mappings"][0]["assignment_status"] = "resolved"
    changed["terminal_mappings"][0]["node_coordinate"] = [105, 0]
    page.mapping_json.setPlainText(json.dumps(changed))
    QTest.mouseClick(page.build_button, Qt.MouseButton.LeftButton)
    assert page._engineering_result is not None, page.status.text()

    edited = ezdxf.readfile(source)
    edited.modelspace().query(
        f"CIRCLE[handle=='{diffuser_handle}']"
    ).first.destroy()
    replacement = edited.modelspace().add_circle(
        (105, 0), 3, dxfattribs={"layer": "SUPPLY-DIFFUSER"},
    )
    replacement_handle = replacement.dxf.handle
    edited.saveas(source)
    page.import_file(str(source))
    deleted = json.loads(page.mapping_json.toPlainText())
    assert deleted["terminal_mappings"][0]["assignment_status"] == "unresolved_missing_entity"
    assert deleted["terminal_mappings"][0]["handle"] == diffuser_handle
    assert any(
        row["handle"] == replacement_handle
        and row["assignment_source"] == "automatic"
        for row in deleted["terminal_mappings"]
    )
    assert page.to_project_data()["result_snapshot"] is None
    QTest.mouseClick(page.build_button, Qt.MouseButton.LeftButton)
    assert page._engineering_result is None
    deleted_report = _write_report(page, tmp_path, "rt07-deleted")
    assert "unresolved_missing_entity" in deleted_report

    deleted["mapping_diagnostics"] = []
    deleted["terminal_mappings"][0].update(
        handle=replacement_handle,
        node_coordinate=[105, 0],
        assignment_status="resolved",
    )
    deleted["terminal_mappings"] = [deleted["terminal_mappings"][0]]
    page.mapping_json.setPlainText(json.dumps(deleted))
    QTest.mouseClick(page.build_button, Qt.MouseButton.LeftButton)
    assert page._engineering_result is not None, page.status.text()

    edited = ezdxf.readfile(source)
    edited.modelspace().query(
        f"CIRCLE[handle=='{replacement_handle}']"
    ).first.destroy()
    reidentified = edited.modelspace().add_circle(
        (110, 0), 3, dxfattribs={"layer": "SUPPLY-DIFFUSER"},
    )
    reidentified_handle = reidentified.dxf.handle
    edited.saveas(source)
    page.import_file(str(source))
    reidentified_mapping = json.loads(page.mapping_json.toPlainText())
    assert (
        reidentified_mapping["terminal_mappings"][0]["assignment_status"]
        == "unresolved_missing_entity"
    )
    assert page.to_project_data()["result_snapshot"] is None
    QTest.mouseClick(page.build_button, Qt.MouseButton.LeftButton)
    assert page._engineering_result is None
    reidentified_report = _write_report(page, tmp_path, "rt07-reidentified")
    assert "unresolved_missing_entity" in reidentified_report
    assert replacement_handle in reidentified_report
    assert reidentified_handle in reidentified_report

    assert page.to_project_data()["result_snapshot"] is None
    page.close()
