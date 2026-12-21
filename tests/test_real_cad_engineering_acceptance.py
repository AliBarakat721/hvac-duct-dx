"""Real-building CAD acceptance: import, room detection, user approval, canonical registration.

This is deliberately not a synthetic DXF. It exercises the checked-in
SchoolProjectEngineersHouse drawing through the same CADViewer adapter used by
the application, then drives the production room-detection callback and
ProjectRoomService acceptance boundary.

Equipment, diffuser, system, airflow, and duct-network assignments are NOT
fabricated here. Those require explicit user-confirmed project selections and
are covered by their own engineering integration contracts.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from integration.cadviewer_adapter import CadViewerAdapter  # noqa: E402
from integration.project_room_service import ProjectRoomService  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_school_dxf_import_room_detection_user_acceptance_and_canonical_registration(
    qapp, monkeypatch,
):
    fixture = (
        Path(__file__).parent
        / "fixtures"
        / "dxf"
        / "SchoolProjectEngineersHouse.dxf"
    )
    assert fixture.is_file(), f"Real CAD acceptance fixture is missing: {fixture}"
    digest = hashlib.sha256(fixture.read_bytes()).hexdigest()
    assert digest == "5ad7503093fe15da25a4a61772c50d7db7ff5f1fcb85ad222de16c65ed5ef7b2"

    adapter = CadViewerAdapter()
    try:
        resolved_units = adapter.import_dxf(fixture, explicit_units="m")
        assert resolved_units == "m"
        assert adapter.viewer.drawing is not None
        assert adapter.viewer.drawing.polylines, "Real school drawing imported no polylines."

        # Keep the production detect_rooms() -> _detect_done() path, while
        # executing its worker callback synchronously for deterministic pytest.
        def run_worker_inline(_message, operation, on_done, _on_error=None):
            on_done(operation())

        monkeypatch.setattr(adapter.viewer, "_run_bg", run_worker_inline)

        # Simulate the designer explicitly accepting the preview's checked
        # candidates. The actual DetectPreviewDialog and _detect_done callback
        # are retained; only the blocking modal event loop is replaced.
        main_module = adapter._cad_module
        def accept_preview(dialog):
            dialog.accept_btn.click()
            return dialog.result()

        monkeypatch.setattr(main_module.DetectPreviewDialog, "exec", accept_preview)
        adapter.viewer.detect_rooms()

        assert adapter.viewer.rooms, (
            "The real school DXF imported, but room detection produced no "
            "accepted room candidates. Inspect CAD layers, detector diagnostics, "
            "and the fixture before relaxing this acceptance gate."
        )

        # Room selection in the CADViewer table is the explicit user choice
        # consumed by CadViewerAdapter.candidates().
        adapter.viewer.table.selectRow(0)
        selected = adapter.candidates()
        assert len(selected) == 1
        candidate = selected[0]
        assert candidate.exterior_polygon_m
        assert candidate.source == "CADViewer"
        assert candidate.source_drawing == str(fixture.resolve())
        assert candidate.validation_status

        # The project service, not CADViewer, creates canonical engineering IDs.
        service = ProjectRoomService()
        acceptance = service.accept("SYS-REAL-CAD", selected)
        assert not acceptance.errors, acceptance.errors
        assert len(acceptance.accepted) == 1

        canonical_room = acceptance.accepted[0]
        assert canonical_room.project_room_id
        assert canonical_room.system_id == "SYS-REAL-CAD"
        assert canonical_room.area_m2 > 0
        assert canonical_room.perimeter_m > 0
        assert canonical_room.source_drawing == str(fixture.resolve())
        assert canonical_room.source_identifiers

        # Import/detection/acceptance must not silently invent engineering
        # assignments. A canonical room is not yet an HAP room, equipment,
        # diffuser, or network relationship.
        assert service.find_room(canonical_room.project_room_id) == canonical_room
    finally:
        adapter.close()
        qapp.processEvents()
