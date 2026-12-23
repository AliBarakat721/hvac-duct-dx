import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from room_designer import RoomDesignerDialog


@pytest.fixture
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_room_designer_exposes_unverified_air_distribution_states(qapp):
    dialog = RoomDesignerDialog(system_name="ADPI UI test", system_cfm=800.0)
    try:
        dialog.refresh_metrics()
        label = dialog.lbl_air_distribution.text()
        assert "Geometric coverage: NOT CALCULATED" in label
        assert "Occupied-zone velocity: NOT CALCULATED" in label
        assert "ADPI: NOT CALCULATED" in label
        assert "Jet interaction: NOT VERIFIED" in label

        result = dialog.get_result_data()
        assessment = result["air_distribution_assessment"]
        assert result["room_dict"]["air_distribution_assessment"] == assessment
        assert assessment["geometric_coverage_status"] == "not_calculated"
        assert assessment["occupied_zone_velocity_status"] == "not_calculated"
        assert assessment["adpi_status"] == "not_calculated"
        assert assessment["jet_interaction_status"] == "not_verified"
        assert result["engineering_status"] == "PRELIMINARY"
    finally:
        dialog.close()
