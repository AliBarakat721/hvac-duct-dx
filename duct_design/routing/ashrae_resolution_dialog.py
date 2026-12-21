"""Engineering review dialog for the currently reviewed ASHRAE routed-elbow rule."""
from __future__ import annotations

import math
from dataclasses import replace
from typing import Mapping, Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from duct_design.fitting.ashrae_database.auto_resolver import (
    reviewed_rectangular_90_elbow_rule,
    resolve_fitting_schedule,
)
from duct_design.fitting.ashrae_database.repository import AshraeFittingDatabase
from duct_design.routing.cad_package import RoutedCadPackage


class AshraeFittingResolutionDialog(QDialog):
    """Resolve only source-pinned fittings for which measured construction is supplied."""

    def __init__(
        self,
        package: RoutedCadPackage,
        networks: Sequence[object],
        parent: QWidget | None = None,
        *,
        air_density_by_network: Mapping[str, float] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("ASHRAE Fitting Review & Resolution")
        self.resize(1120, 700)
        self.package = package
        self.networks = tuple(networks)
        self._database: AshraeFittingDatabase | None = None
        self._radius_edits: dict[str, QLineEdit] = {}
        self._density_edits: dict[str, QLineEdit] = {}
        self._results_by_id: dict[str, object] = {}

        root = QVBoxLayout(self)
        intro = QLabel(
            "Review each routed fitting against the source database. The current automatic "
            "rule is deliberately limited to ASHRAE CR3-1 rectangular 90° elbows without "
            "turning vanes. Physical centerline radius must be read from the actual fitting "
            "detail; it is never inferred from the 2D route. Tee and transition losses remain "
            "unresolved until their separate engineering contracts are implemented."
        )
        intro.setWordWrap(True)
        root.addWidget(intro)

        self.source_label = QLabel("Loading pinned ASHRAE source…")
        self.source_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.source_label.setWordWrap(True)
        root.addWidget(self.source_label)

        settings = QFormLayout()
        network_ids = tuple(dict.fromkeys(item.network_id for item in package.fitting_schedule))
        for network_id in network_ids:
            density_edit = QLineEdit()
            density_edit.setPlaceholderText("Required; match this network's P4 Fan Boundary")
            saved_density = (air_density_by_network or {}).get(network_id)
            if saved_density is not None:
                saved_density = float(saved_density)
                if not math.isfinite(saved_density) or saved_density <= 0:
                    raise ValueError(f"Saved P4 Fan Boundary density for {network_id} is invalid.")
                density_edit.setText(f"{saved_density:.9g}")
                density_edit.setReadOnly(True)
                density_edit.setToolTip("Loaded from this network's saved P4 Fan Boundary and converted to kg/m³.")
            self._density_edits[network_id] = density_edit
            settings.addRow(f"{network_id} air density (kg/m³)", density_edit)
        root.addLayout(settings)

        self.radius_confirmation = QCheckBox(
            "I verified each entered centerline radius against the actual fitting/construction detail."
        )
        root.addWidget(self.radius_confirmation)

        self.table = QTableWidget(0, 10, self)
        self.table.setHorizontalHeaderLabels((
            "Fitting ID", "Topology", "Reference segment", "Inlet W × H (in)",
            "Measured radius (in)", "Resolver status", "K", "ΔP (Pa)",
            "Evaluated ASHRAE inputs", "Engineering explanation",
        ))
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.table, 1)

        self.status = QLabel("No ASHRAE resolution has been run.")
        self.status.setWordWrap(True)
        root.addWidget(self.status)

        actions = QHBoxLayout()
        self.resolve_button = QPushButton("Resolve reviewed fittings")
        self.use_button = QPushButton("Use review results")
        self.use_button.setEnabled(False)
        self.cancel_button = QPushButton("Cancel")
        actions.addWidget(self.resolve_button)
        actions.addStretch(1)
        actions.addWidget(self.use_button)
        actions.addWidget(self.cancel_button)
        root.addLayout(actions)

        self.resolve_button.clicked.connect(self.resolve)
        self.use_button.clicked.connect(self.accept)
        self.cancel_button.clicked.connect(self.reject)

        try:
            self._database = AshraeFittingDatabase()
            source = self._database.get_fitting("CR3-1")
            inputs = self._database.fitting_inputs("CR3-1")
            outputs = self._database.fitting_outputs("CR3-1")
            construction = " ".join(
                str(value or "")
                for value in (
                    getattr(source, "label", None),
                    getattr(source, "title", None),
                    getattr(source, "description", None),
                )
            )
            self.source_label.setText(
                f"ASHRAE database v{self._database.version} · SHA-256 {self._database.sha256}\n"
                f"Reviewed source: CR3-1 — {construction}\n"
                f"Inputs: {', '.join(item.variable for item in inputs)} · "
                f"Outputs: {', '.join(item.variable for item in outputs)}"
            )
            if "without vanes" not in construction.casefold():
                raise ValueError(
                    "The packaged CR3-1 record no longer identifies a no-turning-vane construction. "
                    "Automatic resolution is disabled until the source mapping is re-reviewed."
                )
        except Exception as exc:
            self.resolve_button.setEnabled(False)
            self.source_label.setText(f"ASHRAE source unavailable or incompatible: {exc}")

        self._populate_schedule()

    def _populate_schedule(self) -> None:
        self.table.setRowCount(len(self.package.fitting_schedule))
        for row, fitting in enumerate(self.package.fitting_schedule):
            width = fitting.inlet_width_in
            height = fitting.inlet_height_in
            values = (
                fitting.fitting_id,
                fitting.fitting_type,
                fitting.segment_id or "—",
                f"{width:g} × {height:g}" if width is not None and height is not None else "Incomplete",
            )
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(str(value)))
            radius = QLineEdit()
            radius.setPlaceholderText("Required from detail")
            radius.setEnabled(fitting.fitting_type == "ELBOW_90_RECTANGULAR")
            self._radius_edits[fitting.fitting_id] = radius
            self.table.setCellWidget(row, 4, radius)
            for column in range(5, 10):
                self.table.setItem(row, column, QTableWidgetItem("Not run"))

    @staticmethod
    def _numeric(text: str, label: str) -> float:
        try:
            value = float(text.strip())
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{label} must be numeric.") from exc
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{label} must be finite and greater than zero.")
        return value

    def resolve(self) -> bool:
        if self._database is None:
            QMessageBox.warning(self, "ASHRAE Source Unavailable", self.source_label.text())
            return False
        if not self.radius_confirmation.isChecked():
            QMessageBox.warning(
                self, "Physical Geometry Confirmation Required",
                "Confirm that the entered radius values were taken from actual fitting details. "
                "A 2D routed corner does not establish a physical fitting radius.",
            )
            return False
        try:
            density_by_network = {
                network_id: self._numeric(edit.text(), f"Air density for {network_id}")
                for network_id, edit in self._density_edits.items()
                if edit.text().strip()
            }
            rules = {}
            for fitting in self.package.fitting_schedule:
                if fitting.fitting_type != "ELBOW_90_RECTANGULAR":
                    continue
                raw_radius = self._radius_edits[fitting.fitting_id].text().strip()
                radius = (
                    self._numeric(raw_radius, f"{fitting.fitting_id} centerline radius")
                    if raw_radius else None
                )
                rules[fitting.fitting_id] = reviewed_rectangular_90_elbow_rule(
                    radius_in=radius,
                )
            resolutions = resolve_fitting_schedule(
                self.package.fitting_schedule,
                self.networks,
                self._database,
                rules,
                air_density_kg_m3=density_by_network,
            )
        except (ValueError, TypeError, RuntimeError) as exc:
            QMessageBox.warning(self, "ASHRAE Resolution Blocked", str(exc))
            return False

        self.package = replace(self.package, fitting_resolutions=resolutions)
        self._results_by_id = {item.fitting_id: item for item in resolutions}
        counts: dict[str, int] = {}
        for item in resolutions:
            counts[item.status] = counts.get(item.status, 0) + 1
        self.status.setText(
            "Resolution complete: " + ", ".join(f"{key}: {value}" for key, value in sorted(counts.items()))
            + ". Resolved coefficients remain provisional and are not design approval."
        )
        for row, fitting in enumerate(self.package.fitting_schedule):
            result = self._results_by_id.get(fitting.fitting_id)
            if result is None:
                continue
            input_units = dict(result.input_units)
            evaluated_inputs = "; ".join(
                f"{name}={value:g} {input_units.get(name) or ''}".strip()
                for name, value in result.input_values
            ) or "—"
            values = (
                result.status,
                f"{result.coefficient_k:.5g}" if result.coefficient_k is not None else "—",
                f"{result.pressure_loss_pa:.4f}" if result.pressure_loss_pa is not None else "—",
                evaluated_inputs,
                result.message,
            )
            for offset, value in enumerate(values, start=5):
                cell = QTableWidgetItem(str(value))
                cell.setToolTip(str(value))
                self.table.setItem(row, offset, cell)
        self.use_button.setEnabled(True)
        return True

    def done(self, result: int) -> None:
        if self._database is not None:
            self._database.close()
            self._database = None
        super().done(result)


__all__ = ["AshraeFittingResolutionDialog"]
