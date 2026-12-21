import pytest
from PySide6.QtWidgets import QApplication

from integration import ProjectRoomService, RoomCandidate
from integration.room_registry_dialog import RoomRegistryDialog
from room_engineering import RoomEngineering


SQUARE = ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0))


def make_service():
    service = ProjectRoomService()
    accepted = service.accept("SYS-1", [RoomCandidate(
        candidate_id="CAD-1", name="Main Office",
        exterior_polygon_m=SQUARE, source="CAD",
        source_drawing="plan.dxf", source_identifiers={"handle": "H1"},
    )])
    assert accepted.ok
    return service, accepted.accepted[0]


def make_hap(room_id="HAP-1", name="Main Office"):
    return RoomEngineering(
        room_id=room_id, room_name=name, system_id="SYS-1",
        validation_status="passed",
        extraction_metadata={"original_room_name": name},
    )


def test_registry_mapping_approval_and_project_system_gate():
    service, room = make_service()
    hap = make_hap()
    service.confirm_source_mapping(
        room.room_id, "hap", hap.room_id, source_name=hap.room_name,
        source_system_id=hap.system_id, actor="Reviewer", reason="Verified plan match",
        confidence=0.9, reasons=("english_normalized_exact_name",),
        engineering=hap.to_dict(),
    )
    approval = service.approve(
        room.room_id, actor="Reviewer", reason="Reviewed loads and geometry")
    assert approval["state"] == "APPROVED"
    assert service.is_ready_for_calculation(room.room_id)
    assert service.require_ready_for_calculation(
        room.room_id, expected_system_id="SYS-1") is room
    with pytest.raises(ValueError, match="belongs to system"):
        service.require_ready_for_calculation(
            room.room_id, expected_system_id="SYS-2")
    with pytest.raises(ValueError, match="different or unsaved project"):
        service.require_ready_for_calculation(
            room.room_id, expected_project_key="project-b")
    with pytest.raises(ValueError, match="Duplicate canonical"):
        service.require_rooms_ready_for_calculation(
            [room.room_id, room.room_id], expected_system_id="SYS-1")


def test_geometry_change_invalidates_and_requires_current_mapping_and_engineering():
    service, room = make_service()
    hap = make_hap()
    service.confirm_source_mapping(
        room.room_id, "hap", hap.room_id, source_name=hap.room_name,
        source_system_id=hap.system_id, actor="Reviewer", reason="Verified mapping",
        engineering=hap.to_dict())
    service.approve(room.room_id, actor="Reviewer", reason="Initial approval")

    changed = service.update_geometry(
        "SYS-1", room.room_id, ((0, 0), (5, 0), (5, 4), (0, 4)))
    assert changed.geometry_revision == 1
    assert not service.is_ready_for_calculation(room.room_id)
    with pytest.raises(ValueError, match="reconfirmed"):
        service.validate_current(
            room.room_id, actor="Reviewer", reason="Reviewed current geometry")

    service.confirm_source_mapping(
        room.room_id, "hap", hap.room_id, source_name=hap.room_name,
        source_system_id=hap.system_id, actor="Reviewer",
        reason="Reconfirmed against updated geometry", engineering=hap.to_dict())
    service.validate_current(
        room.room_id, actor="Reviewer", reason="Revalidated current inputs")
    service.approve(room.room_id, actor="Reviewer", reason="Approved revised room")
    assert service.is_ready_for_calculation(room.room_id)
    assert service.relationship(room.room_id)["stale_reasons"] == []


def test_registry_dialog_exposes_provenance_and_requires_explicit_actions():
    app = QApplication.instance() or QApplication([])
    service, room = make_service()
    hap = make_hap()
    dialog = RoomRegistryDialog(
        None, service, [hap],
        source_identity="report.RTF#digest", source_revision=1,
    )
    try:
        assert dialog.table.rowCount() == 1
        assert dialog.table.columnCount() == len(dialog.HEADERS)
        assert dialog.table.item(0, 6).text() == "Missing"
        assert "Missing ceiling height: 1" in dialog.counts.text()
        assert room.room_id in dialog.details.toPlainText()
        assert "plan.dxf" in dialog.details.toPlainText()

        dialog.table.selectRow(0)
        dialog.hap_combo.setCurrentIndex(1)
        assert "Suggestion only" in dialog.match_hint.text()
        assert not service.is_ready_for_calculation(room.room_id)
        assert service.relationship(room.room_id)["source_mappings"].get("hap") is None

        dialog.actor.setText("Reviewer")
        dialog.reason.setText("Reviewed matching candidate")
        dialog._confirm_hap()
        assert (service.relationship(room.room_id)["source_mappings"]
                ["hap"]["status"] == "confirmed")
        hap_mapping = service.relationship(room.room_id)["source_mappings"]["hap"]
        assert hap_mapping["source_identity"] == "report.RTF#digest"
        assert hap_mapping["source_revision"] == 1
        assert not service.is_ready_for_calculation(room.room_id)

        dialog.reason.setText("Reviewed load values and current geometry")
        dialog._approve()
        assert service.is_ready_for_calculation(room.room_id)
        assert "APPROVED" in dialog.details.toPlainText()
    finally:
        dialog.close()
        app.processEvents()


def test_invalid_hap_name_cannot_be_confirmed():
    app = QApplication.instance() or QApplication([])
    service, room = make_service()
    hap = make_hap(name="Room " + chr(0x0627))
    dialog = RoomRegistryDialog(
        None, service, [hap],
        source_identity="report.RTF#digest", source_revision=1,
    )
    try:
        dialog.table.selectRow(0)
        dialog.hap_combo.setCurrentIndex(1)
        assert "INVALID_NAME" in dialog.match_hint.text()
        assert service.relationship(room.room_id)["source_mappings"].get("hap") is None
    finally:
        dialog.close()
        app.processEvents()


def test_room_designer_round_trips_canonical_and_diffuser_revision_links():
    from room_designer import DiffuserPlacement, Room, Wall

    room = Room(
        name="Main Office", canonical_room_id="canonical-1",
        geometry_revision=7, walls=[Wall(4.0, 0.0), Wall(4.0, 90.0),
                                    Wall(4.0, 180.0), Wall(4.0, 270.0)],
        diffusers=[DiffuserPlacement("D1", 1.0, 1.0)],
    )
    saved = room.to_dict()
    assert saved["canonical_room_id"] == "canonical-1"
    assert saved["geometry_revision"] == 7
    assert saved["diffusers"][0]["canonical_room_id"] == "canonical-1"
    assert saved["diffusers"][0]["geometry_revision"] == 7

    restored = Room.from_dict(saved)
    assert restored.canonical_room_id == "canonical-1"
    assert restored.geometry_revision == 7
    assert restored.diffusers[0].canonical_room_id == "canonical-1"
    assert restored.diffusers[0].geometry_revision == 7


def test_app_equipment_and_diffuser_calculation_paths_require_registry_approval():
    import main

    app = QApplication.instance() or QApplication([])
    window = main.App()
    try:
        canonical = window.project_room_service.accept(
            "SYS-1", [RoomCandidate(
                candidate_id="CAD-1", name="Main Office",
                exterior_polygon_m=SQUARE, source="CAD")]).accepted[0]
        hap = make_hap()
        record = {
            "room_id": canonical.room_id, "room_name": "Main Office",
            "system_id": "SYS-1", "phase2_room": hap,
        }
        with pytest.raises(ValueError, match="not approved"):
            window._p3_requirement_for_room(record)
        with pytest.raises(ValueError, match="not approved"):
            window._require_project_room_for_calculation(
                "SYS-1", {"canonical_room_id": canonical.room_id})

        window.project_room_service.confirm_source_mapping(
            canonical.room_id, "hap", hap.room_id, source_name=hap.room_name,
            source_system_id=hap.system_id, actor="Reviewer", reason="Confirmed",
            engineering=hap.to_dict())
        window.project_room_service.approve(
            canonical.room_id, actor="Reviewer", reason="Reviewed")
        window.esp.setText("0.15")
        window.esp_source.setText("HAP test fixture / system schedule")
        requirement = window._p3_requirement_for_room(record)
        assert requirement.room_id == canonical.room_id
        assert window._require_project_room_for_calculation(
            "SYS-1", {"canonical_room_id": canonical.room_id}) is canonical
        with pytest.raises(ValueError, match="belongs to system"):
            window._require_project_room_for_calculation(
                "SYS-2", {"canonical_room_id": canonical.room_id})

        updated = window.project_room_service.update_geometry(
            "SYS-1", canonical.room_id,
            ((0, 0), (5, 0), (5, 4), (0, 4)))
        assert updated.geometry_revision == 1
        with pytest.raises(ValueError, match="not approved and current"):
            window._require_project_room_for_calculation(
                "SYS-1", {"canonical_room_id": canonical.room_id})
    finally:
        window._shutdown_accepted = True
        window.close()
        app.processEvents()


def test_approved_registry_and_provenance_survive_project_save_and_reopen(tmp_path):
    import main

    app = QApplication.instance() or QApplication([])
    window = main.App()
    path = tmp_path / "registry-round-trip.ductdx"
    try:
        canonical = window.project_room_service.accept(
            "SYS-1", [RoomCandidate(
                candidate_id="CAD-1", name="Main Office",
                exterior_polygon_m=SQUARE, source="CAD",
                source_drawing="plan.dxf", source_identifiers={"handle": "H1"},
            )]).accepted[0]
        hap = make_hap()
        window.project_room_service.confirm_source_mapping(
            canonical.room_id, "hap", hap.room_id, source_name=hap.room_name,
            source_system_id=hap.system_id, actor="Reviewer",
            reason="Confirmed matching report and drawing",
            confidence=1.0, reasons=("english_normalized_exact_name",),
            engineering=hap.to_dict(),
        )
        window.project_room_service.approve(
            canonical.room_id, actor="Reviewer", reason="Validated current HAP inputs")
        assert window.save_project(str(path))
        assert window.open_project(str(path))

        restored = window.project_room_service.get("SYS-1", canonical.room_id)
        relationship = window.project_room_service.relationship(canonical.room_id)
        assert restored.room_id == canonical.room_id
        assert relationship["source_mappings"]["hap"]["source_id"] == hap.room_id
        assert relationship["approval"]["state"] == "APPROVED"
        assert relationship["approval"]["history"][-1]["reason"] == (
            "Validated current HAP inputs")
        assert window.project_room_service.require_ready_for_calculation(
            canonical.room_id, expected_system_id="SYS-1",
            expected_project_key=str(path.resolve())) is restored
    finally:
        window._shutdown_accepted = True
        window.close()
        app.processEvents()
