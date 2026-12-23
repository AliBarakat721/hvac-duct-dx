import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox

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
        assert "Vertical temperature gradient: NOT EVALUATED" in label
        assert "Internal CFD: NOT IMPLEMENTED" in label

        result = dialog.get_result_data()
        assessment = result["air_distribution_assessment"]
        assert result["room_dict"]["air_distribution_assessment"] == assessment
        assert assessment["coverage_status"] == "not_calculated"
        assert assessment["geometric_coverage_status"] == "not_calculated"
        assert assessment["occupied_zone_velocity_status"] == "not_calculated"
        assert assessment["vertical_temperature_gradient_status"] == "not_calculated"
        assert assessment["adpi_status"] == "not_calculated"
        assert assessment["jet_interaction_status"] == "not_verified"
        assert result["engineering_status"] == "PRELIMINARY"
    finally:
        dialog.close()



def test_room_designer_imports_field_csv_calculates_adpi_and_invalidates_on_design_change(
    qapp, tmp_path, monkeypatch,
):
    rows = [
        "point_id,x_m,y_m,z_m,local_temperature_c,local_velocity_m_s,occupied_zone"
    ]
    for index in range(8):
        rows.append(
            f"P{index + 1},{1 + index * 0.1},1.0,1.1,24.0,0.20,true"
        )
    rows.extend((
        "P9,1.9,1.0,1.1,26.0,0.36,true",
        "P10,2.0,1.0,1.1,24.0,0.36,true",
    ))
    csv_path = tmp_path / "occupied_zone_field.csv"
    csv_path.write_text("\n".join(rows) + "\n", encoding="utf-8")

    monkeypatch.setattr(
        QFileDialog, "getOpenFileName",
        lambda *args, **kwargs: (str(csv_path), "CSV files (*.csv)"),
    )
    monkeypatch.setattr(
        QInputDialog, "getDouble",
        lambda *args, **kwargs: (24.0, True),
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.Yes)

    dialog = RoomDesignerDialog(system_name="ADPI import test", system_cfm=800.0)
    try:
        dialog._import_adpi_samples_csv()
        result = dialog.get_result_data()
        assessment = result["air_distribution_assessment"]
        assert assessment["adpi_status"] == "meets_target"
        assert assessment["adpi_percent"] == pytest.approx(80.0)
        assert assessment["occupied_zone_velocity_below_0_25_m_s_percent"] == pytest.approx(80.0)
        assert assessment["adpi_sample_count"] == 10
        assert len(assessment["adpi_samples"]) == 10
        assert assessment["adpi_samples"][0]["point_id"] == "P1"
        assert assessment["adpi_source"] == "occupied_zone_field.csv"
        assert "ADPI: 80.0%" in dialog.lbl_air_distribution.text()

        reopened = RoomDesignerDialog(
            room_data=result["room_dict"], system_cfm=800.0)
        try:
            reopened.refresh_metrics()
            restored = reopened.get_result_data()["air_distribution_assessment"]
            assert restored["adpi_status"] == "meets_target"
            assert restored["adpi_percent"] == pytest.approx(80.0)
            assert restored["adpi_source"] == "occupied_zone_field.csv"
        finally:
            reopened.close()

        dialog.system_cfm = 900.0
        dialog.refresh_metrics()
        stale = dialog.get_result_data()["air_distribution_assessment"]
        assert stale["adpi_status"] == "stale"
        assert "ADPI: STALE" in dialog.lbl_air_distribution.text()
    finally:
        dialog.close()


def test_room_designer_canvas_keyboard_edits_parametric_diffuser_blocks(qapp):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from room_designer import DiffuserPlacement, Room, Wall

    room = Room(
        name="Parametric block edit",
        walls=[Wall(4.0, 0.0), Wall(3.0, 90.0),
               Wall(4.0, 180.0), Wall(3.0, 270.0)],
        diffusers=[DiffuserPlacement("D1", 1.0, 1.0)],
    )
    dialog = RoomDesignerDialog(room_data=room.to_dict(), system_cfm=800.0)
    try:
        plan = dialog.plan
        plan.selected_diffuser_idx = 0

        plan.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_2, Qt.NoModifier, "2"))
        diffuser = plan.room.diffusers[0]
        assert diffuser.discharge_pattern == "2-way-opposed"
        assert diffuser.stale is True

        plan.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_R, Qt.NoModifier, "r"))
        assert diffuser.rotation_deg == pytest.approx(90.0)

        plan.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_3, Qt.NoModifier, "3"))
        assert diffuser.discharge_pattern == "3-way"
        assert diffuser.blank_side_deg == 180

        plan.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_4, Qt.NoModifier, "4"))
        assert diffuser.discharge_pattern == "4-way"
        assert diffuser.blank_side_deg is None
    finally:
        dialog.close()


def test_room_roundtrip_preserves_exact_throw_terminal_velocity(qapp):
    from room_designer import DiffuserPlacement, Room, Wall

    room = Room(
        name="SCD3 exact terminal velocity",
        walls=[Wall(4.0, 0.0), Wall(3.0, 90.0),
               Wall(4.0, 180.0), Wall(3.0, 270.0)],
        diffusers=[
            DiffuserPlacement(
                "D1", 1.0, 1.0, throw_t50_m=1.62,
                family_id="square_scd3",
                discharge_pattern="1-way",
                throw_target_velocity_fpm=49.2125984,
                face_width_m=0.60, face_height_m=0.30,
                neck_width_m=0.40, neck_height_m=0.20,
                dimensions_basis="nominal_size_proxy",
                throw_basis="owner_reviewed_preliminary",
            )
        ],
    )
    restored = Room.from_dict(room.to_dict())
    diffuser = restored.diffusers[0]
    assert diffuser.throw_m == pytest.approx(1.62)
    assert diffuser.throw_target_velocity_fpm == pytest.approx(49.2125984)
    assert diffuser.face_width_m == pytest.approx(0.60)
    assert diffuser.face_height_m == pytest.approx(0.30)
    assert diffuser.neck_width_m == pytest.approx(0.40)
    assert diffuser.neck_height_m == pytest.approx(0.20)
    assert diffuser.dimensions_basis == "nominal_size_proxy"
    assert diffuser.throw_basis == "owner_reviewed_preliminary"
