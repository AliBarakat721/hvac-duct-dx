"""Modal CAD room capture dialog for the production HVAC application."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QLabel, QMessageBox,
    QVBoxLayout,
)

from .cadviewer_adapter import CadViewerAdapter, UNIT_SCALES
from .project_room_service import RoomCandidate


@dataclass(frozen=True)
class CADWorkspaceResult:
    accepted_candidates: tuple[RoomCandidate, ...]
    source_drawing: str
    resolved_units: str | None
    acceptance_status: str


class CADWorkspaceDialog(QDialog):
    """Capture-only wrapper; it never mutates application room state."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("CAD Room Workspace")
        self.resize(1350, 850)
        # Keep QDialog.result() callable; the captured payload has its own name.
        self.workspace_result: Optional[CADWorkspaceResult] = None
        self._close_pending = False
        self._importing = False
        self._closed = False
        self.adapter = CadViewerAdapter(self)

        layout = QVBoxLayout(self)
        self.unit_status = QLabel(
            "DXF units are resolved from metadata when reliable. If metadata is missing, "
            "choose the drawing units explicitly before accepting rooms."
        )
        self.unit_status.setWordWrap(True)
        layout.addWidget(self.unit_status)
        self.unit_override = QComboBox()
        self.unit_override.addItem("Choose units for unitless/ambiguous DXF…", None)
        for unit in UNIT_SCALES:
            self.unit_override.addItem(unit, unit)
        self.unit_override.setToolTip("Used only when the DXF does not contain reliable unit metadata.")
        layout.addWidget(self.unit_override)
        self.import_button = QDialogButtonBox()
        self.import_button.addButton("Import DXF", QDialogButtonBox.ActionRole)
        self.import_button.clicked.connect(self.import_dxf)
        layout.addWidget(self.import_button)
        layout.addWidget(self.adapter.viewer, 1)
        self.adapter.viewer.table.itemSelectionChanged.connect(self._update_selection_status)
        self.selection_status = QLabel("No drawing loaded. Select room rows in the CADViewer table.")
        self.selection_status.setWordWrap(True)
        layout.addWidget(self.selection_status)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.accept_button = self.buttons.addButton("Accept selected rooms", QDialogButtonBox.AcceptRole)
        self.accept_button.setEnabled(False)
        self.buttons.rejected.connect(self.reject)
        self.accept_button.clicked.connect(self.accept_workspace)
        layout.addWidget(self.buttons)
        self.unit_override.currentIndexChanged.connect(self._update_unit_status)
        # The embedded viewer has its own File->Open action.  React to a
        # drawing loaded that way instead of waiting for our own button.
        self.adapter.add_listener(self._refresh_import_state)

    def import_dxf(self):
        if not self.adapter.is_alive():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Import DXF", "", "DXF files (*.dxf)")
        if not path:
            return

        self.import_button.setEnabled(False)
        self.accept_button.setEnabled(False)
        self._importing = True

        def imported(resolved):
            # A raise in here is swallowed by Qt's slot wrapper, which would
            # leave the Import button disabled and the Accept button dead.
            # Route any failure through ``failed`` so the user always sees it.
            self._importing = False
            try:
                self.import_button.setEnabled(True)
                self._refresh_import_state()
            except Exception as exc:      # noqa: BLE001 - surfaced to the user
                failed(f"Could not finish importing the drawing: {exc}")

        def failed(message):
            self._importing = False
            self.import_button.setEnabled(True)
            self.accept_button.setEnabled(False)
            QMessageBox.warning(self, "DXF import", message)

        try:
            self.adapter.import_dxf_async(
                path, self.unit_override.currentData(), imported, failed)
        except Exception as exc:          # noqa: BLE001 - surfaced to the user
            # A synchronous failure (closed workspace, missing reader) must not
            # leave the Import button disabled forever.
            failed(str(exc) or exc.__class__.__name__)

    def _refresh_import_state(self):
        """Sync the dialog with whatever drawing the viewer currently holds.

        Called both from our own import callback and from the adapter when a
        drawing is loaded through the viewer's own File\u2192Open action.
        """
        if not self.adapter.source_path or not self.adapter.is_alive():
            return
        chosen = self.unit_override.currentData()
        if chosen is None and self.adapter.preferred_units is not None:
            # The user went back to "Choose units…": drop the override so the
            # drawing's own metadata applies again.
            try:
                self.adapter.clear_preferred_units()
            except Exception as exc:      # noqa: BLE001 - surfaced to the user
                QMessageBox.warning(self, "DXF units", str(exc))
                return
        elif chosen and (
            chosen != self.adapter.resolved_units
            or getattr(getattr(self.adapter.viewer, "drawing", None), "unit_scale", None)
            != UNIT_SCALES[chosen]
        ):
            # An explicit choice always wins: it is the only way to correct a
            # drawing whose metadata is missing *or* wrong. Check the viewer's
            # actual scale too: drawingApplied fires before the adapter's
            # post-apply unit synchronization.
            try:
                self.adapter.resolve_units(chosen)
            except Exception as exc:      # noqa: BLE001 - surfaced to the user
                QMessageBox.warning(self, "DXF units", str(exc))
                return
        resolved = self.adapter.resolved_units
        if resolved is None:
            self.unit_status.setText(
                "This drawing has no reliable unit metadata. Choose the drawing units "
                "above before accepting rooms.")
        else:
            self.unit_status.setText(
                f"Resolved units: {resolved} ({UNIT_SCALES[resolved]} m per drawing unit). "
                "Conversion to metres occurs once when rooms are accepted.")
        self._update_selection_status()

    def _update_unit_status(self):
        if self.adapter.source_path and self.adapter.is_alive():
            self._refresh_import_state()
            return
        selected = self.unit_override.currentData()
        self.unit_status.setText(
            "Explicit override selected: " + str(selected)
            if selected else
            "DXF units are resolved from metadata when reliable. If metadata is missing, "
            "choose the drawing units explicitly before accepting rooms."
        )

    def _update_selection_status(self):
        # Qt may deliver a selection change while the viewer is being torn
        # down; touching a deleted C++ object raises inside a slot, where
        # PySide6 swallows the traceback.
        if not self.adapter.is_alive():
            return
        rows = sorted({index.row() for index in self.adapter.viewer.table.selectedIndexes()})
        # Derive the Accept state from what is true right now rather than from
        # a one-shot import callback: if that callback ever failed to run, the
        # button stayed disabled forever even with a room selected.
        ready = (not self._importing) and self.adapter.resolved_units is not None
        self.accept_button.setEnabled(ready and bool(rows))
        self.selection_status.setText(
            f"{len(rows)} room(s) selected. Review geometry, holes, and measurements in CADViewer."
            if rows else "No rooms selected. Select one or more room rows before accepting."
        )

    def accept_workspace(self):
        if not self.adapter.is_alive():
            return
        try:
            candidates = self.adapter.candidates()
        except Exception as exc:          # noqa: BLE001 - reported to the user
            QMessageBox.warning(self, "Cannot accept rooms",
                                str(exc) or exc.__class__.__name__)
            return
        if not candidates:
            QMessageBox.information(self, "No rooms selected", "Select at least one room to accept.")
            return
        self.workspace_result = CADWorkspaceResult(
            accepted_candidates=candidates,
            source_drawing=self.adapter.source_path,
            resolved_units=self.adapter.resolved_units,
            acceptance_status="accepted",
        )
        self.accept()

    def _busy_worker(self):
        """Return the CADViewer worker if a CAD operation is still running."""
        if not self.adapter.is_alive():
            return None
        worker = getattr(self.adapter.viewer, "_worker", None)
        return worker if worker is not None and worker.isRunning() else None

    def _defer_until_idle(self, action, attempts=100):
        """Request cancellation and retry closing without blocking the GUI thread.

        A QThread must never be destroyed while it is still running. If the
        worker does not stop within the bounded polling window, leave the
        workspace open with an explicit status message; the user can retry
        after the operation finishes.
        """
        worker = self._busy_worker()
        if worker is None:
            self._close_pending = False
            action()
            return
        worker.requestInterruption()
        if not self._close_pending:
            self._close_pending = True
            self.selection_status.setText(
                "Cancelling the current CAD operation before closing the workspace…")
        if attempts <= 0:
            self._close_pending = False
            self.selection_status.setText(
                "The CAD operation is still running. The workspace was kept open "
                "to avoid destroying an active worker. Try closing again when it finishes.")
            return
        QTimer.singleShot(50, lambda: self._defer_until_idle(action, attempts - 1))

    def _teardown(self) -> bool:
        """Close the embedded viewer exactly once.

        Returns ``False`` while a CAD worker is still running, in which case
        the caller must keep the workspace open: destroying a ``QThread``
        that is still running aborts the process.
        """
        if self._closed:
            return True
        if not self.adapter.close():
            return False
        self._closed = True
        return True

    def reject(self):
        if self._busy_worker() is not None:
            self._defer_until_idle(self.reject)
            return
        self._close_pending = False
        self.workspace_result = None
        if not self._teardown():
            self._defer_until_idle(self.reject)
            return
        super().reject()

    def accept(self):
        if self._busy_worker() is not None:
            QMessageBox.information(
                self, "CAD operation in progress",
                "Wait for the CAD operation to finish before accepting rooms.")
            return
        if not self._teardown():
            QMessageBox.information(
                self, "CAD operation in progress",
                "Wait for the CAD operation to finish before accepting rooms.")
            return
        super().accept()

    def closeEvent(self, event):
        if self._busy_worker() is not None:
            event.ignore()
            self._defer_until_idle(self.close)
            return
        self._close_pending = False
        if not self._teardown():
            event.ignore()
            self._defer_until_idle(self.close)
            return
        event.accept()
