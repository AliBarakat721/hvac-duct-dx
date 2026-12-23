import os
from pathlib import Path

import pytest

from duct_design.fitting.manual_entry import build_manual_fitting_input
from duct_design.fitting.models import (
    FittingGeometry,
    FittingType,
    ReferenceVelocity,
)


@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app



def _save_gui_artifact(qapp, widget, filename):
    directory = os.environ.get("DUCT_DX_GUI_ARTIFACT_DIR")
    if not directory:
        return
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    widget.show()
    qapp.processEvents()
    image = widget.grab()
    assert not image.isNull(), f"Could not render GUI artifact {filename}"
    assert image.save(str(target / filename)), f"Could not save GUI artifact {filename}"


def _network():
    return {
        "segments": [
            {"segment_id": "SEG-UI", "airflow_cfm": 500.0, "fitting_k": 0.0}
        ]
    }


def _manual_fitting():
    return build_manual_fitting_input(
        _network(),
        fitting_id="FIT-UI",
        segment_id="SEG-UI",
        fitting_type=FittingType.ELBOW_90_RECTANGULAR,
        reference_velocity=ReferenceVelocity.INLET,
        coefficient_k=0.5,
        air_density_kg_m3=1.204,
        geometry=FittingGeometry(
            inlet_width_in=12.0,
            inlet_height_in=12.0,
            angle_deg=90.0,
        ),
        manufacturer="Example Manufacturer",
        model_number="ELB-UI",
        source_document="Technical Catalog",
        source_page="Page 12, Table 3",
    )


def test_manual_fitting_dialog_builds_provisional_record(qapp):
    from duct_design.fitting.qt_dialog import ManualFittingInputDialog

    dialog = ManualFittingInputDialog(_network())
    dialog.fitting_id_edit.setText("FIT-UI")
    dialog.segment_combo.setCurrentIndex(
        dialog.segment_combo.findData("SEG-UI")
    )
    dialog.fitting_type_combo.setCurrentIndex(
        dialog.fitting_type_combo.findData(FittingType.ELBOW_90_RECTANGULAR.value)
    )
    dialog.reference_combo.setCurrentIndex(
        dialog.reference_combo.findData(ReferenceVelocity.INLET.value)
    )
    dialog.density_edit.setText("1.204")
    dialog.manufacturer_edit.setText("Example Manufacturer")
    dialog.model_edit.setText("ELB-UI")
    dialog.k_edit.setText("0.5")
    dialog.document_edit.setText("Technical Catalog")
    dialog.page_edit.setText("Page 12, Table 3")
    dialog.geometry_edits["inlet_width_in"].setText("12")
    dialog.geometry_edits["inlet_height_in"].setText("12")
    dialog.geometry_edits["angle_deg"].setText("90")
    _save_gui_artifact(qapp, dialog, "manual-fitting-entry-dialog.png")

    dialog._accept_input()

    assert dialog.result_input is not None
    assert dialog.result_input.coefficient.k == pytest.approx(0.5)
    assert dialog.result_input.coefficient.manufacturer == "Example Manufacturer"
    assert dialog.result_input.coefficient.validity.value == "PROVISIONAL"
    from PySide6.QtWidgets import QDialog

    assert dialog.result() == QDialog.Accepted


def test_network_fitting_editor_wires_manual_authoring_action(qapp, monkeypatch):
    from PySide6.QtWidgets import QDialog

    import duct_design.fitting.qt_dialog as fitting_dialog

    fitting = _manual_fitting()

    class AcceptedManualDialog:
        def __init__(self, network, *, parent=None):
            self.result_input = fitting

        def exec(self):
            return QDialog.Accepted

    monkeypatch.setattr(
        fitting_dialog, "ManualFittingInputDialog", AcceptedManualDialog
    )
    editor = fitting_dialog.FittingInputEditorDialog(_network())

    assert editor.add_manual_button.text() == "Add Manufacturer / Manual"
    editor._add_manual_fitting()
    _save_gui_artifact(qapp, editor, "fitting-input-editor.png")

    assert editor.fittings == (fitting,)
    assert editor.fitting_list.count() == 1
    assert "MANUFACTURER/PROVISIONAL" in editor.fitting_list.item(0).text()
