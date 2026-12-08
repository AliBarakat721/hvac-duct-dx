import json
import shutil

from PySide6.QtWidgets import QApplication, QMessageBox

from integration import RoomCandidate


def test_project_room_session_tracks_saved_path_and_isolates_other_projects(
        tmp_path, monkeypatch):
    import main

    qapp = QApplication.instance() or QApplication([])
    window = main.App()
    window._project_dirty = False
    window._confirm_project_discard = lambda: True
    monkeypatch.setattr(
        QMessageBox, "critical",
        staticmethod(lambda *args, **kwargs: QMessageBox.Ok),
    )

    project_a = tmp_path / "project-a.ductdx"
    project_b = tmp_path / "project-b.ductdx"
    project_c = tmp_path / "project-c.ductdx"
    invalid_project = tmp_path / "invalid.ductdx"
    invalid_dependencies_project = tmp_path / "invalid-dependencies.ductdx"
    invalid_project.write_text("not a project document", encoding="utf-8")

    candidate = RoomCandidate(
        candidate_id="room-1", name="Office",
        exterior_polygon_m=((0, 0), (4, 0), (4, 4), (0, 4)),
        interior_holes_m=(), source_drawing="plan.dxf",
    )

    try:
        accepted = window.project_room_service.accept("SYS-1", [candidate]).accepted[0]

        # Saving an untitled active project assigns its path without discarding
        # session-only rooms; reopening that same project retains them.
        assert window.save_project(str(project_a))
        saved_document = json.loads(project_a.read_text(encoding="utf-8"))
        assert "unified_dependencies" in saved_document["engineering_data"]
        assert window.project_room_service.list_rooms("SYS-1") == (accepted,)
        assert window.open_project(str(project_a))
        assert window.project_room_service.list_rooms("SYS-1") == (accepted,)

        # Save As rebinds the same in-memory project before a later reopen.
        assert window.save_project(str(project_b), save_as=True)
        assert window.project_room_service.list_rooms("SYS-1") == (accepted,)
        assert window.open_project(str(project_b))
        assert window.project_room_service.list_rooms("SYS-1") == (accepted,)

        # A failed open leaves both the current valid context and its rooms intact.
        assert not window.open_project(str(invalid_project))
        assert window.project_room_service.list_rooms("SYS-1") == (accepted,)

        invalid_document = json.loads(project_a.read_text(encoding="utf-8"))
        invalid_document["engineering_data"]["unified_dependencies"].pop("report")
        invalid_dependencies_project.write_text(
            json.dumps(invalid_document), encoding="utf-8")
        previous_dependencies = window._unified_dependencies
        assert not window.open_project(str(invalid_dependencies_project))
        assert window.project_room_service.list_rooms("SYS-1") == (accepted,)
        assert window._unified_dependencies == previous_dependencies

        # A copied project carries its own persisted room records and identity.
        shutil.copyfile(project_b, project_c)
        assert window.open_project(str(project_c))
        assert window.project_room_service.list_rooms("SYS-1") == (accepted,)
    finally:
        window._shutdown_accepted = True
        window.close()
        qapp.processEvents()
