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
