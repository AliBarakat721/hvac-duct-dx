import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QScrollArea


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_cad_page_is_registered_in_real_navigation(qapp):
    import main
    import ui_shell

    window = main.App()
    assert "CAD Import" in ui_shell.PAGES
    assert hasattr(window, "cad_page")
    assert window.stack.count() == len(ui_shell.PAGES)
    ui_shell.go_page(window, ui_shell.P_CAD)
    cad_container = window.stack.currentWidget()
    assert isinstance(cad_container, QScrollArea)
    assert cad_container.widget() is window.cad_page
    assert cad_container.widgetResizable()
    assert window.cad_page.layers.count() == 0
    assert not window.cad_page.export_button.isEnabled()
    assert "import a dxf" in window.cad_page.export_button.toolTip().lower()
    assert not window.cad_page.import_button.icon().isNull()
    assert not window.cad_page.build_button.icon().isNull()
    assert not window.cad_page.export_button.icon().isNull()


def test_production_cad_page_uses_typed_room_matching_and_assignment_merge(qapp):
    from types import SimpleNamespace

    from duct_design.cad.qt_page import (
        CadIntegrationPage, _entity_signature, _merge_manual_assignments,
    )

    page = CadIntegrationPage()
    page._cad = SimpleNamespace(
        target_units="meters",
        entities=[SimpleNamespace(
            handle="A1", closed=True,
            kind=SimpleNamespace(value="LWPOLYLINE"),
            geometry=((0, 0), (10, 0), (10, 8), (0, 8)),
        )],
    )
    rooms = page._build_room_assignments(
        [{"handle": "A1", "room_id": "CAD-R1", "height_m": 3.0}],
        engineering_rooms=[{"room_id": "ENG-R1", "room_name": "CAD R1"}],
    )
    assert set(rooms) == {"ENG-R1"}
    assert rooms["ENG-R1"]["cad_room_id"] == "CAD-R1"

    entity = {
        "handle": "A1", "kind": "CIRCLE", "layer": "SUPPLY-DIFFUSER",
        "closed": False, "geometry": [[1, 2, 0]],
    }
    previous = {
        "entity_signatures": {"A1": _entity_signature(entity)},
        "terminal_mappings": [{
            "handle": "A1", "terminal_id": "MANUAL-T1",
            "node_coordinate": [1, 2], "airflow_cfm": 400,
            "assignment_source": "manual", "assignment_status": "resolved",
        }],
    }
    template = {
        "terminal_mappings": [{
            "handle": "A1", "terminal_id": "AUTO-T1",
            "node_coordinate": [1, 2], "airflow_cfm": 400,
            "assignment_source": "automatic", "assignment_status": "resolved",
        }],
    }
    merged, diagnostics = _merge_manual_assignments(previous, template, [entity])
    assert not diagnostics
    assert merged["terminal_mappings"][0]["terminal_id"] == "MANUAL-T1"
    assert merged["terminal_mappings"][0]["assignment_source"] == "manual"
    page.close()


def test_cad_import_build_synchronizes_canonical_room_and_revisions(qapp, tmp_path):
    import json

    import ezdxf

    from duct_design.cad.qt_page import CadIntegrationPage
    from integration.project_room_service import ProjectRoomService

    source = tmp_path / "canonical-room.dxf"

    def write_drawing(width):
        document = ezdxf.new("R2013")
        document.header["$INSUNITS"] = 6  # metres
        document.layers.new("ROOM")
        document.layers.new("SUPPLY-DUCT")
        document.layers.new("SUPPLY-DIFFUSER")
        modelspace = document.modelspace()
        room = modelspace.add_lwpolyline(
            [(0, 0), (width, 0), (width, 5), (0, 5)],
            close=True, dxfattribs={"layer": "ROOM"},
        )
        duct = modelspace.add_line((0, 2.5), (10, 2.5), dxfattribs={"layer": "SUPPLY-DUCT"})
        diffuser = modelspace.add_circle(
            (10, 2.5), 0.1, dxfattribs={"layer": "SUPPLY-DIFFUSER"},
        )
        document.saveas(source)
        return room.dxf.handle, duct.dxf.handle, diffuser.dxf.handle

    room_handle, duct_handle, diffuser_handle = write_drawing(10)
    service = ProjectRoomService()
    page = CadIntegrationPage()
    page.set_canonical_room_context(service, system_id_provider=lambda: "SYS-1")
    page.unit_combo.setCurrentIndex(page.unit_combo.findData("meters"))
    page.import_file(str(source))
    mapping = json.loads(page.mapping_json.toPlainText())
    mapping.update({
        "network_id": "CAD-CANONICAL-1",
        "source_or_sink_coordinate": [0, 2.5],
        "segment_handles": [duct_handle],
        "terminal_mappings": [{
            "handle": diffuser_handle, "terminal_id": "T-CANONICAL-1",
            "airflow_cfm": 100, "node_coordinate": [10, 2.5],
            "category": "diffuser", "room_id": "ROOM-1",
            "assignment_source": "manual", "assignment_status": "resolved",
        }],
        "rooms": [{
            "handle": room_handle, "room_id": "ROOM-1", "cad_room_id": "ROOM-1",
            "canonical_room_id": None, "name": "Office 1", "height_m": 3.0,
            "assignment_source": "manual", "assignment_status": "resolved",
        }],
    })
    page.mapping_json.setPlainText(json.dumps(mapping))
    assert page.build_and_calculate()

    first = service.get("SYS-1", mapping["rooms"][0]["canonical_room_id"] or "")
    if first is None:
        first = service.list_rooms("SYS-1")[0]
    first_id = first.project_room_id
    assert first.geometry_revision == 0
    assert page.to_project_data()["room_assignments"][first_id]["canonical_room_id"] == first_id

    changed_document = ezdxf.readfile(source)
    changed_room = changed_document.entitydb[room_handle]
    changed_room.set_points([(0, 0), (12, 0), (12, 5), (0, 5)])
    changed_document.saveas(source)
    page.import_file(str(source))
    revised = json.loads(page.mapping_json.toPlainText())
    revised["mapping_diagnostics"] = []
    for room in revised["rooms"]:
        room["assignment_status"] = "resolved"
    page.mapping_json.setPlainText(json.dumps(revised))
    assert page.build_and_calculate(), page.status.text()
    second = service.get("SYS-1", first_id)
    assert second is not None
    assert second.project_room_id == first_id
    assert second.geometry_revision == 1
    assert service.relationship(first_id)["approval"]["state"] == "STALE"
    page.close()
