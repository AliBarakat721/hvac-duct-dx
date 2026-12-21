import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from duct_design.qt_page import DuctDesignTab
from main import App


def test_replacing_equipment_preserves_downstream_cart_design_state():
    window = SimpleNamespace(cart={
        "Zone A": {
            "system": "Zone A",
            "model": "OLD",
            "rated_capacity": 10000,
            "diffuser_selection": {"status": "selected", "quantity": 2},
            "cad_room_data": {"room_id": "ROOM-A", "diffusers": [{"tag": "D1"}]},
            "return_cfm": 420.0,
            "vcd_duct_width_mm": 300.0,
            "vcd_duct_height_mm": 250.0,
            "vcd_selection": {"success": True},
            "rvcd_diameter_in": 12.0,
            "rvcd_selection": {"success": True},
            "future_layout_state": {"preserve": True},
        }
    })

    App._replace_cart_record(window, "Zone A", {
        "system": "Zone A", "model": "NEW", "rated_capacity": 20000,
        "equipment_airflow_cfm": 900.0, "status": "SUITABLE",
    })

    item = window.cart["Zone A"]
    assert item["model"] == "NEW"
    assert item["rated_capacity"] == 20000
    assert item["diffuser_selection"]["quantity"] == 2
    assert item["cad_room_data"]["room_id"] == "ROOM-A"
    assert item["return_cfm"] == 420.0
    assert item["vcd_selection"]["success"] is True
    assert item["rvcd_selection"]["success"] is True
    assert item["future_layout_state"] == {"preserve": True}


def test_duct_design_calculates_from_selection_cart_not_demo_json():
    QApplication.instance() or QApplication([])
    page = DuctDesignTab()
    page.set_selection_cart({
        "Zone A": {
            "system": "Zone A",
            "indoor_model": "AHU-REAL",
            "equipment_airflow_cfm": 400.0,
            "airflow_esp_inwg": 1.0,
            "duct_length_ft": 30.0,
            "room_id": "ROOM-A",
            "diffuser_selection": {
                "status": "selected",
                "airflow_per_diffuser_cfm": 400.0,
                "quantity": 1,
            },
        },
    })

    assert page.integration_system_combo.currentText() == "Zone A"
    assert page.calculate_cart_network(show_dialog=False) is True
    assert '"equipment_id": "AHU-REAL"' in page.engineering_output.toPlainText()
    assert "Integrated Zone A" in page.engineering_status.text()
    assert "duct-path screening only" in page.engineering_status.text().lower()
    assert "complete fan/system approval" in page.engineering_status.text().lower()
    assert "DUCT-PATH SCREENING ONLY" in page._cart_result_snapshot["result"]["esp_verification"]["scope_note"]


def test_duct_design_rejects_missing_branch_length_instead_of_inventing_one():
    QApplication.instance() or QApplication([])
    page = DuctDesignTab()
    page.set_selection_cart({
        "Zone A": {
            "system": "Zone A",
            "model": "AHU-REAL",
            "equipment_airflow_cfm": 400.0,
            "diffuser_selection": {
                "status": "selected",
                "airflow_per_diffuser_cfm": 400.0,
                "quantity": 1,
            },
        },
    })

    assert page.calculate_cart_network(show_dialog=False) is False
    assert "duct_length_ft" in page.engineering_status.text()


def test_real_app_cart_replacement_preserves_design_state_and_invalidates_scoped_room():
    from integration import RoomCandidate

    app = QApplication.instance() or QApplication([])
    window = App()
    try:
        accepted = window.project_room_service.accept(
            "SYS-1",
            [
                RoomCandidate(
                    "CAD-1",
                    "Office A",
                    ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0)),
                    source_drawing="plan.dxf",
                    source_identifiers={"handle": "H1"},
                ),
                RoomCandidate(
                    "CAD-2",
                    "Office B",
                    ((6.0, 0.0), (10.0, 0.0), (10.0, 4.0), (6.0, 4.0)),
                    source_drawing="plan.dxf",
                    source_identifiers={"handle": "H2"},
                ),
            ],
        ).accepted
        target_room, sibling_room = accepted
        other_room = window.project_room_service.accept(
            "SYS-2",
            [
                RoomCandidate(
                    "CAD-3",
                    "Lobby",
                    ((12.0, 0.0), (16.0, 0.0), (16.0, 4.0), (12.0, 4.0)),
                    source_drawing="plan.dxf",
                    source_identifiers={"handle": "H3"},
                ),
            ],
        ).accepted[0]

        for room in (target_room, sibling_room, other_room):
            window.project_room_service.record_dependency(
                room.project_room_id,
                "equipment",
                revision=1,
                input_value={"room": room.project_room_id},
                result_value={"model": "OLD"},
            )
            window.project_room_service.record_dependency(
                room.project_room_id,
                "diffuser",
                revision=1,
                input_value={"room": room.project_room_id},
                result_value={"qty": 2},
                upstream={"equipment": 1},
            )
            window.project_room_service.record_dependency(
                room.project_room_id,
                "duct",
                revision=1,
                input_value={"room": room.project_room_id},
                result_value={"loss": 0.1},
                upstream={"diffuser": 1},
            )

        window.cart["SYS-1"] = {
            "system": "SYS-1",
            "model": "OLD",
            "rated_capacity": 12000,
            "diffuser_selection": {"status": "selected", "quantity": 2},
            "cad_room_data": {
                "canonical_room_id": target_room.project_room_id,
                "diffusers": [{"tag": "D1"}],
            },
            "return_cfm": 420.0,
            "vcd_duct_width_mm": 300.0,
            "vcd_duct_height_mm": 250.0,
            "vcd_selection": {"success": True},
            "rvcd_diameter_in": 12.0,
            "rvcd_selection": {"success": True},
        }

        replaced = window._replace_cart_record(
            "SYS-1",
            {
                "system": "SYS-1",
                "model": "NEW",
                "rated_capacity": 24000,
                "equipment_airflow_cfm": 900.0,
                "status": "SUITABLE",
            },
        )

        assert replaced["model"] == "NEW"
        assert replaced["rated_capacity"] == 24000
        assert replaced["diffuser_selection"] == {"status": "selected", "quantity": 2}
        assert replaced["cad_room_data"]["canonical_room_id"] == target_room.project_room_id
        assert replaced["return_cfm"] == 420.0
        assert replaced["vcd_selection"] == {"success": True}
        assert replaced["rvcd_selection"] == {"success": True}

        assert window._unified_dependencies["equipment"]["status"] == "CURRENT"
        assert window._unified_dependencies["equipment"]["revision"] == 1
        assert window._unified_dependencies["diffuser"]["status"] == "STALE"
        assert window._unified_dependencies["duct"]["status"] == "STALE"
        assert window._unified_dependencies["report"]["status"] == "STALE"

        target_graph = window.project_room_service.dependency_state(target_room.project_room_id)
        assert target_graph["equipment"]["status"] == "CURRENT"
        assert target_graph["equipment"]["revision"] == 2
        assert target_graph["diffuser"]["status"] == "STALE"
        assert target_graph["duct"]["status"] == "STALE"
        assert target_graph["report"]["status"] == "STALE"

        for untouched in (sibling_room, other_room):
            untouched_graph = window.project_room_service.dependency_state(
                untouched.project_room_id
            )
            assert untouched_graph["equipment"]["status"] == "CURRENT"
            assert untouched_graph["equipment"]["revision"] == 1
            assert untouched_graph["diffuser"]["status"] == "CURRENT"
            assert untouched_graph["duct"]["status"] == "CURRENT"
    finally:
        window._shutdown_accepted = True
        window.close()
        app.processEvents()


def test_cart_replacement_handles_missing_optional_state_on_test_double():
    window = SimpleNamespace(cart={
        "Zone A": {
            "system": "Zone A",
            "model": "OLD",
            "cad_room_data": None,
        }
    })

    replaced = App._replace_cart_record(window, "Zone A", {
        "system": "Zone A",
        "model": "NEW",
    })

    assert replaced["model"] == "NEW"
    assert window.cart["Zone A"]["cad_room_data"] is None
