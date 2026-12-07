import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication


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
    assert window.stack.currentWidget() is window.cad_page
    assert window.cad_page.layers.count() == 0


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
