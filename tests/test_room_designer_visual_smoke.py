"""Visual smoke artifact for the P4 → Room Designer parametric diffuser workflow."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from room_designer import DiffuserPlacement, Room, RoomDesignerDialog, Wall
from room_designer_engineering import p4_room_designer_spec


@pytest.fixture
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_room_designer_scd3_parametric_visual_smoke(qapp):
    candidate_result = {
        "status": "selected",
        "quantity": 1,
        "airflow_per_diffuser_cfm": 250.0,
        "candidate": {
            "model_id": "AND-GI-SCD3",
            "family": "square_scd3",
            "variant": "three_way",
            "neck_size": "150 x 150 mm",
            "verification_status": "owner_reviewed",
            "throw_profile_status": "owner_reviewed",
            "throw_profile_points_m": {"0.25": 1.62, "0.10": 4.50},
            "throw_profile_review_basis": "owner_reviewed_printed_0.25m_s_and_0.10m_s_throw_points",
            "approval_status": "PRELIMINARY",
            "selection_authority": "owner_reviewed_preliminary",
            "preliminary_selection_eligible": True,
            "source_verification_status": "transcribed_pending_review",
            "source_pdf": "01  SQUARE CEILLING DIFFUSER .pdf",
            "source_pdf_page": 17,
            "source_table_id": "SCD3_THREE_WAY",
            "source_row_id": "150x150_80M3H",
        },
    }
    spec = p4_room_designer_spec(candidate_result, discharge_pattern="3-way")
    room = Room(
        name="SCD3 Parametric Visual Smoke",
        walls=[
            Wall(6.0, 0.0), Wall(4.0, 90.0),
            Wall(6.0, 180.0), Wall(4.0, 270.0),
        ],
        diffusers=[
            DiffuserPlacement(
                "D1", 1.5, 1.5, throw_t50_m=1.62,
                family_id="square_scd3",
                discharge_pattern="3-way",
                blank_side_deg=180,
                throw_target_velocity_fpm=49.2125984,
                face_width_m=0.60, face_height_m=0.30,
                neck_width_m=0.40, neck_height_m=0.20,
                dimensions_basis="nominal_size_proxy",
                throw_basis="owner_reviewed_preliminary",
            )
        ],
    )
    dialog = RoomDesignerDialog(
        room_data=room.to_dict(),
        system_name="SCD3 Owner-Reviewed Preliminary",
        system_cfm=250.0,
        n_target_provider=lambda _layout: spec,
    )
    try:
        dialog.show()
        qapp.processEvents()
        dialog.refresh_metrics()
        label = dialog.lbl_air_distribution.text()
        assert "49.21 fpm" in label
        assert "OWNER REVIEWED" in label
        assert "PRELIMINARY" in label
        assert dialog.room.engineering_status == "PRELIMINARY"

        artifact_dir = os.environ.get("DUCT_DX_GUI_ARTIFACT_DIR")
        if artifact_dir:
            output = Path(artifact_dir)
            output.mkdir(parents=True, exist_ok=True)
            screenshot = output / "room-designer-scd3-parametric.png"
            assert dialog.grab().save(str(screenshot)), "Could not save Room Designer screenshot"
            assert screenshot.is_file() and screenshot.stat().st_size > 10_000
    finally:
        dialog.close()
        qapp.processEvents()
