from __future__ import annotations

import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import ezdxf
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from duct_design.cad.qt_page import (
    CadIntegrationPage, _entity_signature, _merge_manual_assignments,
)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def entity(handle="A1", *, x=0, layer="SUPPLY-DIFFUSER", kind="CIRCLE"):
    return {"handle": handle, "kind": kind, "layer": layer, "closed": False,
            "geometry": [[x, 0, 0]], "category_suggestion": "diffuser"}


def template(handle="A1"):
    return {
        "network_id": "NET-AUTO", "network_type": "SUPPLY",
        "layer_categories": {"SUPPLY-DIFFUSER": "diffuser"},
        "layer_assignment_sources": {"SUPPLY-DIFFUSER": "automatic"},
        "segment_handles": [], "segment_assignment_sources": {},
        "terminal_mappings": [{"handle": handle, "terminal_id": "AUTO-T",
                                "airflow_cfm": 100, "node_coordinate": [0, 0],
                                "category": "diffuser", "room_id": None,
                                "assignment_source": "automatic",
                                "assignment_status": "resolved"}],
        "rooms": [], "tolerance": 0.001,
    }


def previous_manual(entity_row):
    current, _ = _merge_manual_assignments({}, template(entity_row["handle"]), [entity_row])
    current["network_id"] = "NET-MANUAL"
    current["terminal_mappings"] = [{
        "handle": entity_row["handle"], "terminal_id": "MANUAL-T",
        "airflow_cfm": 525, "node_coordinate": [0, 0], "category": "diffuser",
        "room_id": "ROOM-M", "assignment_source": "manual",
        "assignment_status": "resolved",
    }]
    return current


def test_unchanged_entity_preserves_manual_assignment_and_auto_suggestions():
    old = entity()
    previous = previous_manual(old)
    merged, diagnostics = _merge_manual_assignments(previous, template(), [old])
    assert diagnostics == []
    assert merged["network_id"] == "NET-MANUAL"
    rows = merged["terminal_mappings"]
    assert len(rows) == 1
    assert rows[0]["assignment_source"] == "manual"
    assert rows[0]["airflow_cfm"] == 525
    assert rows[0]["room_id"] == "ROOM-M"


def test_modified_geometry_keeps_manual_assignment_and_requires_review():
    old = entity()
    previous = previous_manual(old)
    changed = entity(x=1)
    merged, diagnostics = _merge_manual_assignments(previous, template(), [changed])
    assert any("geometry or identity changed" in item for item in diagnostics)
    manual = next(row for row in merged["terminal_mappings"]
                  if row["assignment_source"] == "manual")
    assert manual["airflow_cfm"] == 525
    assert manual["assignment_status"] == "review_geometry_changed"


def test_deleted_manual_entity_is_retained_as_unresolved_not_replaced():
    old = entity()
    previous = previous_manual(old)
    merged, diagnostics = _merge_manual_assignments(previous, template("NEW"), [])
    assert any("references missing entity A1" in item for item in diagnostics)
    assert merged["terminal_mappings"][0]["handle"] == "A1"
    assert merged["terminal_mappings"][0]["assignment_status"] == "unresolved_missing_entity"


def test_reidentified_entity_does_not_silently_retarget_manual_assignment():
    old = entity("OLD")
    previous = previous_manual(old)
    replacement = entity("NEW")
    merged, diagnostics = _merge_manual_assignments(previous, template("NEW"), [replacement])
    assert any("entity OLD is missing" in item for item in diagnostics)
    assert {row["handle"] for row in merged["terminal_mappings"]} == {"OLD", "NEW"}
    old_assignment = next(row for row in merged["terminal_mappings"] if row["handle"] == "OLD")
    assert old_assignment["assignment_source"] == "manual"
    assert old_assignment["assignment_status"] == "unresolved_missing_entity"
    assert next(row for row in merged["terminal_mappings"] if row["handle"] == "NEW")["assignment_source"] == "automatic"


def test_manual_assignment_wins_conflict_with_automatic_candidate():
    old = entity()
    previous = previous_manual(old)
    merged, _ = _merge_manual_assignments(previous, template(), [old])
    assert len(merged["terminal_mappings"]) == 1
    assert merged["terminal_mappings"][0]["assignment_source"] == "manual"
    assert merged["terminal_mappings"][0]["terminal_id"] == "MANUAL-T"


def test_entity_signature_changes_when_text_or_block_identity_changes():
    base = entity(kind="INSERT")
    base["text"] = "DIFFUSER-A"
    base["block_name"] = "DIFFUSER_BLOCK_A"
    text_changed = dict(base, text="DIFFUSER-B")
    block_changed = dict(base, block_name="DIFFUSER_BLOCK_B")

    assert _entity_signature(base) != _entity_signature(text_changed)
    assert _entity_signature(base) != _entity_signature(block_changed)


def test_selected_indoor_unit_room_allocation_is_authoritative_for_cad_terminal():
    raw = {
        "equipment_diffuser": {
            "equipment_allocations": [{
                "equipment_id": "AHU-1", "room_id": "ROOM-1",
                "available_airflow_cfm": 995, "allocated_airflow_cfm": 396,
            }],
        },
    }
    terminal = {"terminal_id": "T1", "room_id": "ROOM-1", "airflow_cfm": 500}

    assert CadIntegrationPage._allocated_terminal_airflow(raw, terminal) == pytest.approx(396)


def test_automatic_cad_terminal_has_no_fabricated_airflow(qapp, tmp_path):
    source = tmp_path / "no_default_airflow.dxf"
    doc = ezdxf.new("R2013")
    doc.header["$INSUNITS"] = 1
    doc.layers.new("SUPPLY-DIFFUSER")
    doc.modelspace().add_circle((0, 0), 3, dxfattribs={"layer": "SUPPLY-DIFFUSER"})
    doc.saveas(source)

    page = CadIntegrationPage()
    page.unit_combo.setCurrentIndex(page.unit_combo.findData("inches"))
    page.import_file(str(source))
    mapping = json.loads(page.mapping_json.toPlainText())
    assert mapping["terminal_mappings"][0]["airflow_cfm"] is None
    page.close()


def test_mixed_assignment_types_survive_cad_project_save_restore(qapp, tmp_path):
    source = tmp_path / "mixed.dxf"
    doc = ezdxf.new("R2013")
    doc.header["$INSUNITS"] = 1
    doc.layers.new("SUPPLY-DUCT")
    doc.layers.new("SUPPLY-DIFFUSER")
    msp = doc.modelspace()
    msp.add_line((0, 0), (200, 0), dxfattribs={"layer": "SUPPLY-DUCT"})
    msp.add_circle((200, 0), 3, dxfattribs={"layer": "SUPPLY-DIFFUSER"})
    doc.saveas(source)
    page = CadIntegrationPage()
    page.unit_combo.setCurrentIndex(page.unit_combo.findData("inches"))
    page.import_file(str(source))
    mapping = json.loads(page.mapping_json.toPlainText())
    auto_terminal = mapping["terminal_mappings"][0]
    auto_terminal["assignment_source"] = "automatic"
    auto_terminal["airflow_cfm"] = 500
    mapping["network_id"] = "MIXED-PROJECT"
    mapping["segment_assignment_sources"][mapping["segment_handles"][0]] = "automatic"
    mapping["terminal_mappings"].append({
        "handle": auto_terminal["handle"], "terminal_id": "MANUAL-OVERRIDE",
        "airflow_cfm": 525, "node_coordinate": auto_terminal["node_coordinate"],
        "category": "diffuser", "room_id": "ROOM-M",
        "assignment_source": "manual", "assignment_status": "resolved",
    })
    # On conflict the explicit manual row is authoritative; remove the stale auto row.
    mapping["terminal_mappings"] = [mapping["terminal_mappings"][-1]]
    page.mapping_json.setPlainText(json.dumps(mapping))
    page.import_file(str(source))
    remapped = json.loads(page.mapping_json.toPlainText())
    assert remapped["terminal_mappings"][0]["assignment_source"] == "manual"
    assert remapped["segment_assignment_sources"][remapped["segment_handles"][0]] == "automatic"
    saved = page.to_project_data()
    restored = CadIntegrationPage()
    assert restored.restore_project_data(saved)
    loaded = json.loads(restored.mapping_json.toPlainText())
    assert loaded["network_id"] == "MIXED-PROJECT"
    assert loaded["terminal_mappings"][0]["assignment_source"] == "manual"
    assert loaded["terminal_mappings"][0]["airflow_cfm"] == 525
    assert {loaded["terminal_mappings"][0]["assignment_source"],
            *loaded["segment_assignment_sources"].values()} == {"manual", "automatic"}
    page.close()
    restored.close()


def test_real_dxf_reimport_preserves_and_blocks_changed_or_missing_manual_assignment(qapp, tmp_path):
    source = tmp_path / "reimport_edges.dxf"
    doc = ezdxf.new("R2013")
    doc.header["$INSUNITS"] = 1
    doc.layers.new("SUPPLY-DUCT")
    doc.layers.new("SUPPLY-DIFFUSER")
    msp = doc.modelspace()
    duct = msp.add_line((0, 0), (100, 0), dxfattribs={"layer": "SUPPLY-DUCT"})
    diffuser = msp.add_circle((100, 0), 3, dxfattribs={"layer": "SUPPLY-DIFFUSER"})
    duct_handle, diffuser_handle = duct.dxf.handle, diffuser.dxf.handle
    doc.saveas(source)

    page = CadIntegrationPage()
    page.unit_combo.setCurrentIndex(page.unit_combo.findData("inches"))
    page.import_file(str(source))
    mapping = json.loads(page.mapping_json.toPlainText())
    terminal = mapping["terminal_mappings"][0]
    terminal.update(terminal_id="MANUAL-T", airflow_cfm=500, node_coordinate=[100, 0],
                    room_id="ROOM-M")
    mapping["network_id"] = "CAD-REIMPORT"
    mapping["source_or_sink_coordinate"] = [0, 0]
    page.mapping_json.setPlainText(json.dumps(mapping))
    page.import_file(str(source))
    preserved = json.loads(page.mapping_json.toPlainText())
    assert preserved["terminal_mappings"][0]["assignment_source"] == "manual"
    assert preserved["terminal_mappings"][0]["terminal_id"] == "MANUAL-T"
    assert preserved["mapping_diagnostics"] == []

    edited = ezdxf.readfile(source)
    edited.modelspace().query(f"LINE[handle=='{duct_handle}']").first.dxf.end = (105, 0, 0)
    edited.modelspace().query(f"CIRCLE[handle=='{diffuser_handle}']").first.dxf.center = (105, 0, 0)
    edited.saveas(source)
    page.import_file(str(source))
    changed = json.loads(page.mapping_json.toPlainText())
    assert changed["terminal_mappings"][0]["handle"] == diffuser_handle
    assert changed["terminal_mappings"][0]["assignment_status"] == "review_geometry_changed"
    assert changed["mapping_diagnostics"]
    QTest.mouseClick(page.build_button, Qt.MouseButton.LeftButton)
    assert page._engineering_result is None
    assert "resolve cad re-import diagnostics" in page.status.text().lower()

    # Explicit acknowledgement and remapping to the changed geometry enables calculation.
    changed["mapping_diagnostics"] = []
    changed["terminal_mappings"][0]["assignment_status"] = "resolved"
    changed["terminal_mappings"][0]["node_coordinate"] = [105, 0]
    page.mapping_json.setPlainText(json.dumps(changed))
    QTest.mouseClick(page.build_button, Qt.MouseButton.LeftButton)
    assert page._engineering_result is not None, page.status.text()
    assert page._network.terminals[0].room_id == "ROOM-M"

    edited = ezdxf.readfile(source)
    edited.modelspace().query(f"CIRCLE[handle=='{diffuser_handle}']").first.destroy()
    replacement = edited.modelspace().add_circle(
        (105, 0), 3, dxfattribs={"layer": "SUPPLY-DIFFUSER"},
    )
    replacement_handle = replacement.dxf.handle
    edited.saveas(source)
    page.import_file(str(source))
    reidentified = json.loads(page.mapping_json.toPlainText())
    assert reidentified["terminal_mappings"][0]["handle"] == diffuser_handle
    assert reidentified["terminal_mappings"][0]["assignment_source"] == "manual"
    assert reidentified["terminal_mappings"][0]["assignment_status"] == "unresolved_missing_entity"
    assert any(row["handle"] == replacement_handle
               and row["assignment_source"] == "automatic"
               for row in reidentified["terminal_mappings"])
    assert reidentified["mapping_diagnostics"]
    QTest.mouseClick(page.build_button, Qt.MouseButton.LeftButton)
    assert page._engineering_result is None
    page.close()


def test_real_dxf_mapping_rejects_disconnected_and_unsupported_entity(qapp, tmp_path):
    source = tmp_path / "invalid_mapping.dxf"
    doc = ezdxf.new("R2013")
    doc.header["$INSUNITS"] = 1
    doc.layers.new("SUPPLY-DUCT")
    doc.layers.new("SUPPLY-DIFFUSER")
    doc.layers.new("NOT-SUPPORTED")
    msp = doc.modelspace()
    msp.add_line((0, 0), (100, 0), dxfattribs={"layer": "SUPPLY-DUCT"})
    msp.add_circle((100, 0), 3, dxfattribs={"layer": "SUPPLY-DIFFUSER"})
    unsupported = msp.add_text("not a duct terminal", dxfattribs={"layer": "NOT-SUPPORTED"})
    doc.saveas(source)
    page = CadIntegrationPage()
    page.unit_combo.setCurrentIndex(page.unit_combo.findData("inches"))
    page.import_file(str(source))
    raw = json.loads(page.mapping_json.toPlainText())
    raw["terminal_mappings"][0]["airflow_cfm"] = 100
    raw["source_or_sink_coordinate"] = [500, 500]
    page.mapping_json.setPlainText(json.dumps(raw))
    QTest.mouseClick(page.build_button, Qt.MouseButton.LeftButton)
    assert page._engineering_result is None
    assert "rejected" in page.status.text().lower() or "disconnected" in page.status.text().lower()

    # An unsupported text entity may not be relabelled as a diffuser by fiat.
    raw["source_or_sink_coordinate"] = [0, 0]
    raw["terminal_mappings"][0]["handle"] = unsupported.dxf.handle
    page.mapping_json.setPlainText(json.dumps(raw))
    QTest.mouseClick(page.build_button, Qt.MouseButton.LeftButton)
    assert page._engineering_result is None
    assert "not completed" in page.status.text().lower()
    page.close()
