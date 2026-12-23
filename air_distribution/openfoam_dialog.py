"""Qt workflow for configuring and running an OpenFOAM room case."""
from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QGroupBox, QLabel, QMessageBox, QPushButton, QProgressBar,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from air_distribution.openfoam import (
    CFDSettings, DiffuserInlet, OpenFOAMError, ReturnOutlet, run_openfoam,
)


class _SolverThread(QThread):
    progress = Signal(str)
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, geometry, inlets, returns, settings, output_dir, parent=None):
        super().__init__(parent)
        self.args = (geometry, inlets, returns, settings, output_dir)

    def run(self):
        try:
            result = run_openfoam(*self.args, progress=self.progress.emit)
        except Exception as exc:
            self.failed.emit(str(exc))
        else:
            self.completed.emit(result)


class OpenFOAMRunDialog(QDialog):
    """Explicit per-terminal boundary inputs and non-blocking solver execution."""

    def __init__(self, room, cfm_per_diffuser: float, parent=None):
        super().__init__(parent)
        self.room = room
        self.result = None
        self.samples_path = None
        self._thread = None
        self.setWindowTitle("OpenFOAM — Air Distribution CFD")
        self.resize(850, 620)
        root = QVBoxLayout(self)
        intro = QLabel(
            "Configure physical boundary conditions. Supply airflow defaults to "
            "the selected diffuser operating point; verify each value against "
            "the approved equipment schedule before running.")
        intro.setWordWrap(True)
        root.addWidget(intro)

        settings_box = QGroupBox("Room / Solver Conditions")
        settings = QFormLayout(settings_box)
        self.supply_temp = self._spin(-10, 40, 14, 0.5, " °C")
        self.room_temp = self._spin(10, 40, 24, 0.5, " °C")
        self.mesh_size = self._spin(0.01, 0.5, 0.04, 0.005, " m", decimals=3)
        self.turbulence_intensity = self._spin(1, 30, 5, 1, " %", decimals=0)
        self.end_time = self._spin(100, 20000, 1500, 100, " iterations", decimals=0)
        settings.addRow("Supply air temperature:", self.supply_temp)
        settings.addRow("Room control temperature:", self.room_temp)
        settings.addRow("Target mesh size:", self.mesh_size)
        settings.addRow("Inlet turbulence intensity:", self.turbulence_intensity)
        settings.addRow("Solver iterations:", self.end_time)
        root.addWidget(settings_box)

        self.inlet_table = QTableWidget(len(room.diffusers), 6)
        self.inlet_table.setHorizontalHeaderLabels(
            ["Diffuser", "Airflow (CFM)", "Outlet Ø (mm)", "Direction X", "Direction Y", "Direction Z"])
        for row, diffuser in enumerate(room.diffusers):
            values = [diffuser.tag, f"{float(cfm_per_diffuser):.2f}",
                      "150", "0", "0", "-1"]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if col == 0:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.inlet_table.setItem(row, col, item)
        self.inlet_table.horizontalHeader().setStretchLastSection(True)
        inlet_box = QGroupBox("Supply Diffuser Inlet Conditions")
        inlet_layout = QVBoxLayout(inlet_box)
        inlet_layout.addWidget(QLabel(
            "Set the full X/Y/Z unit direction for each diffuser. The default "
            "is vertical down-blow; horizontal ceiling patterns need a "
            "manufacturer-informed discharge vector and are not represented "
            "as multi-way jets by this single-vector inlet model."))
        inlet_layout.addWidget(self.inlet_table)
        root.addWidget(inlet_box)

        self.return_table = QTableWidget(len(room.returns), 3)
        self.return_table.setHorizontalHeaderLabels(
            ["Return", "Airflow (CFM)", "Outlet Ø (mm)"])
        total_supply = max(0.0, float(cfm_per_diffuser)) * len(room.diffusers)
        default_return = total_supply / max(1, len(room.returns))
        for row, outlet in enumerate(room.returns):
            flow = outlet.airflow_cfm if outlet.airflow_cfm is not None else default_return
            diameter = outlet.size_in * 25.4 if outlet.size_in else 200.0
            for col, value in enumerate([outlet.tag, f"{flow:.2f}", f"{diameter:.1f}"]):
                item = QTableWidgetItem(value)
                if col == 0:
                    item.setFlags(item.flags() & ~item.flags().ItemIsEditable)
                self.return_table.setItem(row, col, item)
        self.return_table.horizontalHeader().setStretchLastSection(True)
        return_box = QGroupBox("Return Boundary Conditions")
        return_layout = QVBoxLayout(return_box)
        return_layout.addWidget(QLabel(
            "Return airflow defaults to an equal split of total supply only "
            "when no per-return airflow is stored. Verify / edit the schedule."))
        return_layout.addWidget(self.return_table)
        root.addWidget(return_box)

        self.status = QLabel("OpenFOAM and Gmsh must be installed and available in PATH.")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()
        root.addWidget(self.progress)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.run_button = QPushButton("Generate Mesh & Run CFD")
        buttons.addButton(self.run_button, QDialogButtonBox.ActionRole)
        buttons.rejected.connect(self.accept)
        buttons.accepted.connect(self.accept)
        self.run_button.clicked.connect(self._start)
        root.addWidget(buttons)

    @staticmethod
    def _spin(minimum, maximum, value, step, suffix, decimals=2):
        control = QDoubleSpinBox()
        control.setRange(minimum, maximum)
        control.setDecimals(decimals)
        control.setSingleStep(step)
        control.setValue(value)
        control.setSuffix(suffix)
        return control

    @staticmethod
    def _number(table, row, col, label):
        item = table.item(row, col)
        if item is None:
            raise OpenFOAMError(f"{label} is missing.")
        try:
            value = float(item.text())
        except ValueError as exc:
            raise OpenFOAMError(f"{label} must be numeric.") from exc
        if not math.isfinite(value):
            raise OpenFOAMError(f"{label} must be finite.")
        return value

    def _collect(self):
        inlets = []
        for row, item in enumerate(self.room.diffusers):
            q = self._number(self.inlet_table, row, 1, f"{item.tag} airflow")
            diameter = self._number(self.inlet_table, row, 2, f"{item.tag} outlet diameter") / 1000
            dx = self._number(self.inlet_table, row, 3, f"{item.tag} direction X")
            dy = self._number(self.inlet_table, row, 4, f"{item.tag} direction Y")
            dz = self._number(self.inlet_table, row, 5, f"{item.tag} direction Z")
            norm = math.sqrt(dx*dx + dy*dy + dz*dz)
            if norm <= 1e-9:
                raise OpenFOAMError(f"{item.tag} direction vector cannot be zero.")
            inlets.append(DiffuserInlet(
                item.tag, item.x_m, item.y_m, q, diameter,
                dx/norm, dy/norm, dz/norm, self.supply_temp.value()))
        returns = []
        for row, item in enumerate(self.room.returns):
            q = self._number(self.return_table, row, 1, f"{item.tag} airflow")
            diameter = self._number(self.return_table, row, 2, f"{item.tag} outlet diameter") / 1000
            returns.append(ReturnOutlet(item.tag, item.x_m, item.y_m, q, diameter))
        return tuple(inlets), tuple(returns)

    def _start(self):
        if self._thread is not None and self._thread.isRunning():
            return
        self.result = None
        self.samples_path = None
        try:
            inlets, returns = self._collect()
        except OpenFOAMError as exc:
            QMessageBox.warning(self, "Invalid CFD boundary conditions", str(exc))
            return
        output_dir = QFileDialog.getExistingDirectory(
            self, "Select OpenFOAM Case Output Directory",
            str(Path.home() / "DUCT_DX_CFD"))
        if not output_dir:
            return
        settings = CFDSettings(
            turbulence_intensity=self.turbulence_intensity.value() / 100.0,
            room_control_temperature_c=self.room_temp.value(),
            mesh_size_m=self.mesh_size.value(),
            end_time=int(self.end_time.value()),
        )
        self.run_button.setEnabled(False)
        self.progress.show()
        self.status.setText("Preparing OpenFOAM case…")
        self._thread = _SolverThread(
            self.room.geometry, inlets, returns, settings, output_dir, self)
        self._thread.progress.connect(self.status.setText)
        self._thread.completed.connect(self._completed)
        self._thread.failed.connect(self._failed)
        self._thread.start()

    def _completed(self, result):
        self.result = result
        self.samples_path = result.sample_csv
        self.progress.hide()
        self.run_button.setEnabled(True)
        self.status.setText(
            f"CFD complete: {result.mesh_cells:,} cells, "
            f"{result.sample_count:,} occupied-zone samples, "
            f"{result.elapsed_seconds:.1f} s. Results are ready for Room Designer.")
        QMessageBox.information(self, "OpenFOAM CFD Complete", self.status.text())

    def _failed(self, message):
        self.progress.hide()
        self.run_button.setEnabled(True)
        self.status.setText("CFD failed — no result was imported.")
        QMessageBox.critical(self, "OpenFOAM CFD Failed", message)

    def closeEvent(self, event):
        if self._thread is not None and self._thread.isRunning():
            QMessageBox.warning(
                self, "Solver still running",
                "Wait for the CFD process to finish before closing this window.")
            event.ignore()
            return
        if self.samples_path:
            self.setResult(QDialog.Accepted)
            event.accept()
            return
        self.setResult(QDialog.Rejected)
        event.accept()
