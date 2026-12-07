"""Modal CAD room capture dialog for the production HVAC application."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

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
        self.result: Optional[CADWorkspaceResult] = None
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

    def import_dxf(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import DXF", "", "DXF files (*.dxf)")
        if not path:
            return

        self.import_button.setEnabled(False)
        self.accept_button.setEnabled(False)

        def imported(resolved):
            self.import_button.setEnabled(True)
            self.unit_status.setText(
                f"Resolved units: {resolved} ({UNIT_SCALES[resolved]} m per drawing unit). "
                "Conversion to metres occurs once when rooms are accepted."
            )
            self.accept_button.setEnabled(True)
            self._update_selection_status()

        def failed(message):
            self.import_button.setEnabled(True)
            self.accept_button.setEnabled(False)
            QMessageBox.warning(self, "DXF import", message)

        self.adapter.import_dxf_async(
            path, self.unit_override.currentData(), imported, failed)

    def _update_unit_status(self):
        if self.adapter.source_path:
            return
        selected = self.unit_override.currentData()
        self.unit_status.setText(
            "Explicit override selected: " + str(selected)
            if selected else
            "DXF units are resolved from metadata when reliable. If metadata is missing, "
            "choose the drawing units explicitly before accepting rooms."
        )

    def _update_selection_status(self):
        rows = sorted({index.row() for index in self.adapter.viewer.table.selectedIndexes()})
        self.selection_status.setText(
            f"{len(rows)} room(s) selected. Review geometry, holes, and measurements in CADViewer."
            if rows else "No rooms selected. Select one or more room rows before accepting."
        )

    def accept_workspace(self):
        try:
            candidates = self.adapter.candidates()
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot accept rooms", str(exc))
            return
        if not candidates:
            QMessageBox.information(self, "No rooms selected", "Select at least one room to accept.")
            return
        self.result = CADWorkspaceResult(
            accepted_candidates=candidates,
            source_drawing=self.adapter.source_path,
            resolved_units=self.adapter.resolved_units,
            acceptance_status="accepted",
        )
        self.accept()

    def reject(self):
        worker = getattr(self.adapter.viewer, "_worker", None)
        if worker is not None and worker.isRunning():
            QMessageBox.information(
                self, "CAD operation in progress",
                "Please wait for the current CAD operation to finish before closing the workspace.",
            )
            return
        self.result = None
        self.adapter.close()
        super().reject()

    def accept(self):
        worker = getattr(self.adapter.viewer, "_worker", None)
        if worker is not None and worker.isRunning():
            QMessageBox.information(self, "CAD operation in progress", "Wait for the CAD operation to finish.")
            return
        self.adapter.close()
        super().accept()

    def closeEvent(self, event):
        worker = getattr(self.adapter.viewer, "_worker", None)
        if worker is not None and worker.isRunning():
            event.ignore()
            return
        self.adapter.close()
        event.accept()
