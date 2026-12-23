"""Qt authoring workflow for typed ASHRAE fitting inputs."""
from __future__ import annotations

import math
from dataclasses import replace
from typing import Any, Mapping

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .ashrae_database import (
    AshraeDatabaseError,
    AshraeEvaluation,
    AshraeFittingDatabase,
    fitting_input_from_evaluation,
)
from .ashrae_database.bridge import is_dimensionless_coefficient_output
from .manual_entry import ManualFittingEntryError, build_manual_fitting_input
from .engine import evaluate_fitting_applicability
from .models import FittingGeometry, FittingInput, FittingType, ReferenceVelocity


def _optional_float(edit: QLineEdit, label: str) -> float | None:
    raw = edit.text().strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{label} must be numeric.") from exc
    if not math.isfinite(value):
        raise ValueError(f"{label} must be finite.")
    return value


class AddFittingInputDialog(QDialog):
    """Evaluate one source fitting and create one explicit typed FittingInput."""

    _GEOMETRY_FIELDS = (
        ("inlet_width_in", "Inlet width (in)"),
        ("inlet_height_in", "Inlet height (in)"),
        ("inlet_diameter_in", "Inlet diameter (in)"),
        ("outlet_width_in", "Outlet width (in)"),
        ("outlet_height_in", "Outlet height (in)"),
        ("outlet_diameter_in", "Outlet diameter (in)"),
        ("branch_width_in", "Branch width (in)"),
        ("branch_height_in", "Branch height (in)"),
        ("branch_diameter_in", "Branch diameter (in)"),
        ("angle_deg", "Fitting angle (deg)"),
        ("radius_in", "Centerline radius (in)"),
        ("transition_length_in", "Transition length (in)"),
    )

    def __init__(
        self,
        network: Mapping[str, Any],
        *,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add Fitting Input")
        self.resize(760, 760)
        self.network = network
        self.result_input: FittingInput | None = None
        self._evaluation: AshraeEvaluation | None = None
        self._selected_key: str | None = None
        self._input_edits: dict[str, QLineEdit] = {}
        self._input_binding_combos: dict[str, QComboBox] = {}
        self._geometry_edits: dict[str, QLineEdit] = {}
        self._database: AshraeFittingDatabase | None = None

        root = QVBoxLayout(self)
        root.addWidget(QLabel(
            "Select an ASHRAE fitting, enter its required source inputs, evaluate the "
            "coefficient, then explicitly classify the fitting and reference-velocity basis. "
            "Catalog coefficients remain PROVISIONAL."
        ))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        form_container = QWidget()
        content = QVBoxLayout(form_container)
        scroll.setWidget(form_container)
        root.addWidget(scroll, 1)

        search_row = QHBoxLayout()
        search_row.addWidget(QLabel("Search fitting"))
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Fitting key, label, or description")
        search_row.addWidget(self.search_edit, 1)
        content.addLayout(search_row)
        self.fitting_list = QListWidget()
        self.fitting_list.setMaximumHeight(150)
        content.addWidget(self.fitting_list)

        self.input_group = QGroupBox("ASHRAE source inputs")
        self.input_form = QFormLayout(self.input_group)
        content.addWidget(self.input_group)
        unit_group = QGroupBox("ASHRAE Evaluation Unit System")
        unit_form = QFormLayout(unit_group)
        self.unit_system_combo = QComboBox()
        self.unit_system_combo.addItem("IP — Imperial", "IP")
        self.unit_system_combo.addItem("SI — Metric", "SI")
        unit_form.addRow("Evaluate source equations in", self.unit_system_combo)
        content.addWidget(unit_group)
        self._last_unit_system_index = self.unit_system_combo.currentIndex()

        self.evaluate_button = QPushButton("Evaluate coefficient")
        self.evaluate_button.setEnabled(False)
        content.addWidget(self.evaluate_button)
        self.output_combo = QComboBox()
        self.output_combo.setPlaceholderText("Select coefficient output")
        output_form = QFormLayout()
        output_form.addRow("Coefficient output", self.output_combo)
        content.addLayout(output_form)

        identity_group = QGroupBox("Project network assignment")
        identity_form = QFormLayout(identity_group)
        self.fitting_id_edit = QLineEdit()
        self.fitting_id_edit.setPlaceholderText("Unique fitting ID, e.g. ELBOW-SUP-01")
        identity_form.addRow("Fitting ID", self.fitting_id_edit)
        self.segment_combo = QComboBox()
        self.segment_combo.addItem("Select network segment", "")
        segments = network.get("segments") or ()
        for segment in segments:
            if not isinstance(segment, Mapping) or not segment.get("segment_id"):
                continue
            try:
                legacy_k = float(segment.get("fitting_k") or 0.0)
            except (TypeError, ValueError):
                continue
            if math.isfinite(legacy_k) and legacy_k == 0.0:
                self.segment_combo.addItem(str(segment["segment_id"]), str(segment["segment_id"]))
        if self.segment_combo.count() == 1:
            self.segment_combo.setEnabled(False)
            self.segment_combo.setToolTip(
                "Typed fittings cannot be combined with a non-zero legacy aggregate fitting K."
            )
        identity_form.addRow("Network segment (legacy ΣK must be zero)", self.segment_combo)
        self.fitting_type_combo = QComboBox()
        self.fitting_type_combo.addItem("Select fitting type", "")
        for item in FittingType:
            self.fitting_type_combo.addItem(item.value.replace("_", " ").title(), item.value)
        identity_form.addRow("Engineering fitting type", self.fitting_type_combo)
        self.reference_combo = QComboBox()
        self.reference_combo.addItem("Select reference velocity", "")
        for item in ReferenceVelocity:
            self.reference_combo.addItem(item.value.replace("_", " ").title(), item.value)
        identity_form.addRow("Reference velocity basis", self.reference_combo)
        self.density_edit = QLineEdit()
        self.density_edit.setPlaceholderText("Required; kg/m³")
        identity_form.addRow("Air density (kg/m³; match fan boundary)", self.density_edit)
        self.velocity_edit = QLineEdit()
        self.velocity_edit.setPlaceholderText("Required only for USER_DEFINED (FPM)")
        identity_form.addRow("Explicit reference velocity (FPM)", self.velocity_edit)
        content.addWidget(identity_group)

        geometry_group = QGroupBox("Actual fitting geometry (inches)")
        geometry_form = QFormLayout(geometry_group)
        geometry_form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        geometry_form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        for key, label in self._GEOMETRY_FIELDS:
            edit = QLineEdit()
            edit.setPlaceholderText("Required when selected reference basis uses it")
            self._geometry_edits[key] = edit
            geometry_form.addRow(label, edit)
        self.turning_vane_count_edit = QLineEdit()
        self.turning_vane_count_edit.setPlaceholderText("Optional integer")
        geometry_form.addRow("Turning vane count", self.turning_vane_count_edit)
        self.flow_direction_combo = QComboBox()
        self.flow_direction_combo.addItem("Not specified", "")
        for direction in ("CONVERGING", "DIVERGING", "STRAIGHT", "BRANCH"):
            self.flow_direction_combo.addItem(direction.title(), direction)
        geometry_form.addRow("Flow direction", self.flow_direction_combo)
        self.geometry_consistency_checkbox = QCheckBox(
            "Manual review required: confirm source inputs match the actual fitting geometry."
        )
        self.geometry_consistency_checkbox.setToolTip(
            "This is a human review step, not an automated CAD geometry verification or coefficient approval."
        )
        geometry_form.addRow(self.geometry_consistency_checkbox)
        content.addWidget(geometry_group)

        advanced_group = QGroupBox("Advanced engineering inputs (optional)")
        advanced_form = QFormLayout(advanced_group)
        self.viscosity_edit = QLineEdit()
        self.viscosity_edit.setPlaceholderText("Pa·s")
        advanced_form.addRow("Dynamic viscosity (Pa·s)", self.viscosity_edit)
        self.distance_edit = QLineEdit()
        self.distance_edit.setPlaceholderText("Distance from segment start (in)")
        advanced_form.addRow("Distance along segment (in)", self.distance_edit)
        self.k_uncertainty_edit = QLineEdit()
        advanced_form.addRow("Standard uncertainty of K", self.k_uncertainty_edit)
        self.density_uncertainty_edit = QLineEdit()
        advanced_form.addRow("Air-density standard uncertainty (kg/m³)", self.density_uncertainty_edit)
        self.velocity_uncertainty_edit = QLineEdit()
        advanced_form.addRow("Reference-velocity standard uncertainty (FPM)", self.velocity_uncertainty_edit)
        self.uncertainties_independent_checkbox = QCheckBox(
            "Declare supplied uncertainties statistically independent"
        )
        advanced_form.addRow(self.uncertainties_independent_checkbox)
        content.addWidget(advanced_group)

        self.flow_note = QLabel(
            "Fitting airflow is taken from the calculated network segment during P4 "
            "recalculation; it is not manually split or assumed here."
        )
        self.flow_note.setWordWrap(True)
        content.addWidget(self.flow_note)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept_input)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self._database = AshraeFittingDatabase()

        self.search_edit.textChanged.connect(self._refresh_search)
        self.fitting_list.currentItemChanged.connect(self._select_fitting)
        self.unit_system_combo.currentIndexChanged.connect(self._on_unit_system_changed)
        self.evaluate_button.clicked.connect(self._evaluate)
        self.reference_combo.currentIndexChanged.connect(self._update_velocity_hint)
        self._update_velocity_hint()
        self._refresh_search()

    def _close_database(self) -> None:
        if self._database is not None:
            self._database.close()
            self._database = None

    def done(self, result: int) -> None:
        self._close_database()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._close_database()
        super().closeEvent(event)

    def _refresh_search(self) -> None:
        if self._database is None:
            return
        self._selected_key = None
        self._evaluation = None
        self.evaluate_button.setEnabled(False)
        self.output_combo.clear()
        try:
            matches = self._database.search(self.search_edit.text(), limit=100)
        except (AshraeDatabaseError, ValueError) as exc:
            self.fitting_list.clear()
            self.fitting_list.addItem(f"Search failed: {exc}")
            return
        self.fitting_list.clear()
        for fitting in matches:
            item = QListWidgetItem(f"{fitting.key} — {fitting.label}")
            item.setData(Qt.UserRole, fitting.key)
            item.setToolTip(" / ".join(fitting.path))
            self.fitting_list.addItem(item)
        if matches:
            self.fitting_list.setCurrentRow(0)

    def _select_fitting(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if current is None:
            self._selected_key = None
            self._evaluation = None
            self.evaluate_button.setEnabled(False)
            self.output_combo.clear()
            return
        if self._database is None:
            return
        key = str(current.data(Qt.UserRole) or "")
        if not key:
            return
        try:
            fitting = self._database.get_fitting(key)
            specs = self._database.fitting_inputs(key)
        except (AshraeDatabaseError, KeyError, ValueError) as exc:
            QMessageBox.warning(self, "Fitting Selection Failed", str(exc))
            return
        self._selected_key = key
        self._evaluation = None
        self.evaluate_button.setEnabled(True)
        self.output_combo.clear()
        self.fitting_id_edit.clear()
        self.density_edit.clear()
        self.velocity_edit.clear()
        self.fitting_type_combo.setCurrentIndex(0)
        self.reference_combo.setCurrentIndex(0)
        for edit in self._geometry_edits.values():
            edit.clear()
        self.turning_vane_count_edit.clear()
        self.flow_direction_combo.setCurrentIndex(0)
        self.geometry_consistency_checkbox.setChecked(False)
        for edit in (
            self.viscosity_edit,
            self.distance_edit,
            self.k_uncertainty_edit,
            self.density_uncertainty_edit,
            self.velocity_uncertainty_edit,
        ):
            edit.clear()
        self.uncertainties_independent_checkbox.setChecked(False)
        while self.input_form.rowCount():
            self.input_form.removeRow(0)
        self._input_edits.clear()
        self._input_binding_combos.clear()
        self.input_form.addRow(
            "Source",
            QLabel(f"ASHRAE Duct Fitting Database v{self._database.version}"),
        )
        self.input_form.addRow("Source path", QLabel(" / ".join(fitting.path)))
        imperial = self.unit_system_combo.currentData() == "IP"
        self._last_unit_system_index = self.unit_system_combo.currentIndex()
        for spec in specs:
            edit = QLineEdit()
            default = spec.ip_default if imperial else spec.si_default
            edit.setText("" if default is None else str(default))
            edit.setPlaceholderText("Required input" if default is None else "ASHRAE database default")
            unit = (spec.ip_unit if imperial else spec.si_unit) or "source units"
            lower = spec.ip_minimum if imperial else spec.si_minimum
            upper = spec.ip_maximum if imperial else spec.si_maximum
            edit.setToolTip(
                f"Database range: {lower if lower is not None else '—'} "
                f"to {upper if upper is not None else '—'} {unit}"
            )
            self.input_form.addRow(f"{spec.prompt or spec.variable} [{spec.variable}] ({unit})", edit)
            edit.textChanged.connect(self._invalidate_evaluation)
            self._input_edits[spec.variable] = edit
            binding = QComboBox()
            binding.addItem("Unmapped — cannot accept", "")
            binding.addItem("Derived / operating input — not geometry-verified", "__non_geometry__")
            for field_name, field_label in self._GEOMETRY_FIELDS:
                binding.addItem(f"{field_label} [{field_name}]", field_name)
            self.input_form.addRow(f"Network geometry binding for {spec.variable}", binding)
            self._input_binding_combos[spec.variable] = binding

    def _on_unit_system_changed(self, index: int) -> None:
        current = self.fitting_list.currentItem()
        if current is None:
            self._last_unit_system_index = index
            return
        has_values = any(edit.text().strip() for edit in self._input_edits.values())
        if has_values:
            answer = QMessageBox.question(
                self,
                "Change Evaluation Units",
                "Changing IP/SI reloads the selected fitting's defaults and clears its current source inputs. Continue?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                self.unit_system_combo.blockSignals(True)
                self.unit_system_combo.setCurrentIndex(self._last_unit_system_index)
                self.unit_system_combo.blockSignals(False)
                return
        self._last_unit_system_index = index
        self._select_fitting(current, None)

    def _invalidate_evaluation(self) -> None:
        self._evaluation = None
        self.output_combo.clear()

    def _evaluate(self) -> None:
        if self._database is None or not self._selected_key:
            return
        values: dict[str, float] = {}
        try:
            for name, edit in self._input_edits.items():
                value = _optional_float(edit, f"ASHRAE input {name}")
                if value is not None:
                    values[name] = value
            evaluation = self._database.evaluate(
                self._selected_key, values,
                imperial=self.unit_system_combo.currentData() == "IP",
            )
        except (AshraeDatabaseError, ValueError, TypeError) as exc:
            self._evaluation = None
            self.output_combo.clear()
            QMessageBox.warning(self, "Coefficient Evaluation Failed", str(exc))
            return
        self._evaluation = evaluation
        self.output_combo.clear()
        self.output_combo.addItem("Select coefficient output", "")
        coefficient_names = [
            name for name in evaluation.outputs
            if is_dimensionless_coefficient_output(
                str(name), (evaluation.units or {}).get(name)
            )
        ]
        output_prompts = {
            item.variable: item.prompt
            for item in self._database.fitting_outputs(self._selected_key)
        }
        for name in coefficient_names:
            value = evaluation.outputs[name]
            unit = evaluation.units.get(name) or "source units"
            prompt = output_prompts.get(name) or "Coefficient output"
            self.output_combo.addItem(
                f"{name} — {prompt}: {value:g} ({unit})", name
            )
        if not coefficient_names:
            QMessageBox.warning(
                self,
                "No Coefficient Output",
                "This fitting exposes no supported coefficient output distinct from its pressure-loss output.",
            )
    def _update_velocity_hint(self) -> None:
        reference = self.reference_combo.currentData()
        hints = {
            "INLET": "Provide inlet width + height, or inlet diameter.",
            "STRAIGHT_THROUGH": "Provide inlet width + height, or inlet diameter.",
            "OUTLET": "Provide outlet width + height, or outlet diameter.",
            "BRANCH": "Provide branch width + height, or branch diameter.",
            "USER_DEFINED": "Enter an explicit reference velocity in FPM.",
        }
        self.velocity_edit.setPlaceholderText(hints.get(
            str(reference or ""), "Required only for USER_DEFINED (FPM)"
        ))
        is_user_defined = reference == ReferenceVelocity.USER_DEFINED.value
        self.velocity_edit.setEnabled(is_user_defined)
        if not is_user_defined:
            self.velocity_edit.clear()

    def _accept_input(self) -> None:
        if self._database is None or self._evaluation is None:
            QMessageBox.warning(self, "Fitting Input Incomplete", "Evaluate a fitting coefficient first.")
            return
        fitting_id = self.fitting_id_edit.text().strip()
        segment_id = str(self.segment_combo.currentData() or "").strip()
        fitting_type_value = self.fitting_type_combo.currentData()
        reference_value = self.reference_combo.currentData()
        if not fitting_id or not segment_id or not fitting_type_value or not reference_value:
            QMessageBox.warning(
                self, "Fitting Input Incomplete",
                "Fitting ID, network segment, fitting type, and reference-velocity basis are required.",
            )
            return
        if not self.geometry_consistency_checkbox.isChecked():
            QMessageBox.warning(
                self,
                "Fitting Geometry Confirmation Required",
                "Confirm that the ASHRAE source inputs describe the actual fitting geometry. This confirmation does not verify the coefficient.",
            )
            return
        try:
            density = _optional_float(self.density_edit, "Air density")
            if density is None or density <= 0:
                raise ValueError("Air density must be entered as a positive kg/m³ value.")
            geometry_values = {
                key: _optional_float(self._geometry_edits[key], label)
                for key, label in self._GEOMETRY_FIELDS
            }
            turning_vane_raw = self.turning_vane_count_edit.text().strip()
            turning_vane_count = int(turning_vane_raw) if turning_vane_raw else None
            if turning_vane_count is not None and turning_vane_count < 0:
                raise ValueError("Turning vane count must be a non-negative integer.")
            geometry_values["turning_vane_count"] = turning_vane_count
            geometry_values["flow_direction"] = self.flow_direction_combo.currentData() or None
            geometry = FittingGeometry(**geometry_values)
            fitting_type = FittingType(str(fitting_type_value))
            reference = ReferenceVelocity(str(reference_value))
            velocity = _optional_float(self.velocity_edit, "Reference velocity")
            viscosity = _optional_float(self.viscosity_edit, "Dynamic viscosity")
            distance = _optional_float(self.distance_edit, "Distance along segment")
            k_uncertainty = _optional_float(self.k_uncertainty_edit, "K standard uncertainty")
            density_uncertainty = _optional_float(
                self.density_uncertainty_edit, "Air-density standard uncertainty"
            )
            velocity_uncertainty = _optional_float(
                self.velocity_uncertainty_edit, "Reference-velocity standard uncertainty"
            )
            if viscosity is not None and viscosity <= 0:
                raise ValueError("Dynamic viscosity must be positive.")
            if distance is not None and distance < 0:
                raise ValueError("Distance along the segment cannot be negative.")
            for label, value in (
                ("K standard uncertainty", k_uncertainty),
                ("Air-density standard uncertainty", density_uncertainty),
                ("Reference-velocity standard uncertainty", velocity_uncertainty),
            ):
                if value is not None and value < 0:
                    raise ValueError(f"{label} cannot be negative.")
            independent = self.uncertainties_independent_checkbox.isChecked()
            if independent and any(
                value is None
                for value in (k_uncertainty, density_uncertainty, velocity_uncertainty)
            ):
                raise ValueError(
                    "To declare uncertainties independent, enter K, air-density, "
                    "and reference-velocity standard uncertainties."
                )
            if reference is ReferenceVelocity.USER_DEFINED:
                if velocity is None or velocity <= 0:
                    raise ValueError("USER_DEFINED requires a positive explicit reference velocity (FPM).")
            else:
                basis = {
                    ReferenceVelocity.INLET: ("inlet_width_in", "inlet_height_in", "inlet_diameter_in"),
                    ReferenceVelocity.STRAIGHT_THROUGH: ("inlet_width_in", "inlet_height_in", "inlet_diameter_in"),
                    ReferenceVelocity.OUTLET: ("outlet_width_in", "outlet_height_in", "outlet_diameter_in"),
                    ReferenceVelocity.BRANCH: ("branch_width_in", "branch_height_in", "branch_diameter_in"),
                }[reference]
                width, height, diameter = (geometry_values[name] for name in basis)
                if diameter is None and (width is None or height is None):
                    raise ValueError(
                        f"{reference.value} reference velocity requires a diameter or both rectangular dimensions."
                    )
                if any(value is not None and value <= 0 for value in (width, height, diameter)):
                    raise ValueError("Reference geometry dimensions must be positive.")
            coefficient_variable = self.output_combo.currentData()
            if not coefficient_variable:
                raise ValueError("Select a valid coefficient output variable.")
            selected_segment = next(
                (
                    segment for segment in (self.network.get("segments") or ())
                    if isinstance(segment, Mapping)
                    and str(segment.get("segment_id") or "") == segment_id
                ),
                {},
            )
            segment_flow = _optional_float(
                QLineEdit(str(selected_segment.get("airflow_cfm") or "")),
                "Segment airflow",
            )
            if segment_flow is not None and segment_flow < 0:
                raise ValueError("Calculated segment airflow cannot be negative.")
            if segment_flow is None:
                segment_flow = 0.0
            geometry_bindings = []
            for variable, combo in self._input_binding_combos.items():
                geometry_field = combo.currentData()
                if not geometry_field:
                    raise ValueError(f"Equation input {variable!r} has no explicit network geometry binding.")
                source_unit = (self._evaluation.input_units or {}).get(variable)
                if not source_unit:
                    raise ValueError(f"Equation input {variable!r} has no recorded source unit; geometry equivalence cannot be proven.")
                geometry_bindings.append(GeometryBinding(str(variable), str(geometry_field), str(source_unit)))
            self.result_input = fitting_input_from_evaluation(
                self._evaluation,
                fitting_id=fitting_id,
                segment_id=segment_id,
                airflow_cfm=segment_flow,
                air_density_kg_m3=density,
                fitting_type=fitting_type,
                reference_velocity=reference,
                geometry=geometry,
                coefficient_variable=str(coefficient_variable),
                geometry_bindings=tuple(geometry_bindings),
            )
            coefficient = replace(
                self.result_input.coefficient,
                standard_uncertainty_k=k_uncertainty,
            )
            self.result_input = replace(
                self.result_input,
                coefficient=coefficient,
                air_dynamic_viscosity_pa_s=viscosity,
                air_density_standard_uncertainty_kg_m3=density_uncertainty,
                reference_velocity_standard_uncertainty_fpm=velocity_uncertainty,
                uncertainties_independent=True if independent else None,
                distance_along_segment_in=distance,
                reference_velocity_fpm=(
                    velocity if reference is ReferenceVelocity.USER_DEFINED else None
                ),
            )
            applicability = evaluate_fitting_applicability(self.result_input)
            if applicability.status.value in {"NOT_APPLICABLE", "INSUFFICIENT_DATA"}:
                raise ValueError(
                    f"Fitting applicability check failed ({applicability.status.value}): "
                    + "; ".join(applicability.reasons)
                )
        except (ValueError, TypeError, AshraeDatabaseError) as exc:
            QMessageBox.warning(self, "Fitting Input Invalid", str(exc))
            return
        self.accept()


class ManualFittingInputDialog(QDialog):
    """Author one manufacturer/manual coefficient with traceable provisional provenance."""

    _RANGE_FIELDS = (
        ("airflow_min", "Minimum airflow", "CFM", "m³/s"),
        ("airflow_max", "Maximum airflow", "CFM", "m³/s"),
        ("velocity_min", "Minimum reference velocity", "FPM", "m/s"),
        ("velocity_max", "Maximum reference velocity", "FPM", "m/s"),
        ("aspect_ratio_min", "Minimum aspect ratio", "—", "—"),
        ("aspect_ratio_max", "Maximum aspect ratio", "—", "—"),
        ("angle_min_deg", "Minimum fitting angle", "deg", "deg"),
        ("angle_max_deg", "Maximum fitting angle", "deg", "deg"),
        ("radius_min", "Minimum radius", "in", "mm"),
        ("radius_max", "Maximum radius", "in", "mm"),
        ("transition_length_min", "Minimum transition length", "in", "mm"),
        ("transition_length_max", "Maximum transition length", "in", "mm"),
    )

    def __init__(self, network: Mapping[str, Any], *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add Manufacturer / Manual Fitting")
        self.resize(820, 760)
        self.network = network
        self.result_input: FittingInput | None = None
        root = QVBoxLayout(self)
        warning = QLabel(
            "Manual and manufacturer coefficients are stored as PROVISIONAL. "
            "A manufacturer name or document citation does not by itself verify the coefficient."
        )
        warning.setWordWrap(True)
        root.addWidget(warning)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        layout = QVBoxLayout(body)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        identity = QGroupBox("Network assignment")
        form = QFormLayout(identity)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        self.fitting_id_edit = QLineEdit()
        self.segment_combo = QComboBox()
        self.segment_combo.addItem("Select network segment", "")
        for segment in network.get("segments") or ():
            if not isinstance(segment, Mapping) or not segment.get("segment_id"):
                continue
            try:
                legacy_k = float(segment.get("fitting_k") or 0.0)
            except (TypeError, ValueError):
                continue
            if math.isfinite(legacy_k) and legacy_k == 0.0:
                self.segment_combo.addItem(
                    str(segment["segment_id"]), str(segment["segment_id"])
                )
        self.fitting_type_combo = QComboBox()
        self.fitting_type_combo.addItem("Select fitting type", "")
        for item in FittingType:
            self.fitting_type_combo.addItem(item.value.replace("_", " ").title(), item.value)
        self.reference_combo = QComboBox()
        self.reference_combo.addItem("Select reference-velocity basis", "")
        for item in ReferenceVelocity:
            self.reference_combo.addItem(item.value.replace("_", " ").title(), item.value)
        self.density_edit = QLineEdit()
        self.density_edit.setPlaceholderText("kg/m³")
        self.velocity_edit = QLineEdit()
        self.velocity_edit.setPlaceholderText("Only for USER_DEFINED; FPM")
        form.addRow("Fitting ID", self.fitting_id_edit)
        form.addRow("Network segment (legacy ΣK must be zero)", self.segment_combo)
        form.addRow("Fitting type", self.fitting_type_combo)
        form.addRow("Reference velocity basis", self.reference_combo)
        form.addRow("Air density (kg/m³)", self.density_edit)
        form.addRow("Explicit reference velocity (FPM)", self.velocity_edit)
        layout.addWidget(identity)

        source = QGroupBox("Manufacturer / source provenance")
        source_form = QFormLayout(source)
        source_form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        source_form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        self.manufacturer_edit = QLineEdit()
        self.model_edit = QLineEdit()
        self.k_edit = QLineEdit()
        self.document_edit = QLineEdit()
        self.page_edit = QLineEdit()
        self.standard_edit = QLineEdit()
        self.unit_system_combo = QComboBox()
        self.unit_system_combo.addItem("IP — Imperial", "IP")
        self.unit_system_combo.addItem("SI — Metric", "SI")
        self.restrictions_edit = QLineEdit()
        source_form.addRow("Manufacturer / publisher", self.manufacturer_edit)
        source_form.addRow("Model / part number", self.model_edit)
        source_form.addRow("Coefficient K (dimensionless)", self.k_edit)
        source_form.addRow("Source document / catalog", self.document_edit)
        source_form.addRow("Page / table / figure", self.page_edit)
        source_form.addRow("Test standard (if stated)", self.standard_edit)
        source_form.addRow("Source unit system (applicability limits only)", self.unit_system_combo)
        source_form.addRow("Applicability restrictions", self.restrictions_edit)
        layout.addWidget(source)
        geometry_note = QLabel(
            "Geometry is entered in inches/degrees, air density in kg/m³, and explicit "
            "reference velocity in FPM. The source unit selector only converts "
            "applicability limits from the cited catalog."
        )
        geometry_note.setWordWrap(True)
        layout.addWidget(geometry_note)

        geometry_group = QGroupBox("Actual network fitting geometry (canonical inches / degrees)")
        geometry_form = QFormLayout(geometry_group)
        self.geometry_edits: dict[str, QLineEdit] = {}
        for key, label in AddFittingInputDialog._GEOMETRY_FIELDS:
            edit = QLineEdit()
            self.geometry_edits[key] = edit
            geometry_form.addRow(label, edit)
        self.turning_vane_edit = QLineEdit()
        self.flow_direction_combo = QComboBox()
        self.flow_direction_combo.addItem("Not specified", "")
        for direction in ("CONVERGING", "DIVERGING", "STRAIGHT", "BRANCH"):
            self.flow_direction_combo.addItem(direction.title(), direction)
        geometry_form.addRow("Turning vane count", self.turning_vane_edit)
        geometry_form.addRow("Flow direction", self.flow_direction_combo)
        layout.addWidget(geometry_group)

        applicability = QGroupBox("Optional source applicability limits")
        self.applicability_form = QFormLayout(applicability)
        self.applicability_form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.applicability_form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        self.range_edits: dict[str, QLineEdit] = {}
        for key, label, ip_unit, si_unit in self._RANGE_FIELDS:
            edit = QLineEdit()
            edit.setPlaceholderText("Leave blank if not specified by the source")
            self.range_edits[key] = edit
            self.applicability_form.addRow(f"{label} ({ip_unit} / {si_unit})", edit)
        layout.addWidget(applicability)
        self.unit_system_combo.currentIndexChanged.connect(self._refresh_range_labels)
        self.reference_combo.currentIndexChanged.connect(self._update_velocity_enabled)
        self._refresh_range_labels()
        self._update_velocity_enabled()

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept_input)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _refresh_range_labels(self) -> None:
        si = self.unit_system_combo.currentData() == "SI"
        for key, label, ip_unit, si_unit in self._RANGE_FIELDS:
            label_widget = self.applicability_form.labelForField(self.range_edits[key])
            if label_widget is not None:
                label_widget.setText(f"{label} ({si_unit if si else ip_unit})")

    def _update_velocity_enabled(self) -> None:
        self.velocity_edit.setEnabled(
            self.reference_combo.currentData() == ReferenceVelocity.USER_DEFINED.value
        )

    def _accept_input(self) -> None:
        try:
            geometry_values = {
                key: _optional_float(edit, label)
                for (key, label), edit in zip(
                    AddFittingInputDialog._GEOMETRY_FIELDS, self.geometry_edits.values()
                )
            }
            vane_text = self.turning_vane_edit.text().strip()
            if vane_text:
                try:
                    vane_count = int(vane_text)
                except ValueError as exc:
                    raise ManualFittingEntryError("Turning-vane count must be an integer.") from exc
                if vane_count < 0:
                    raise ManualFittingEntryError("Turning-vane count cannot be negative.")
            else:
                vane_count = None
            geometry_values["turning_vane_count"] = vane_count
            geometry_values["flow_direction"] = self.flow_direction_combo.currentData() or None
            geometry = FittingGeometry(**geometry_values)
            ranges = {
                key: _optional_float(self.range_edits[key], label)
                for key, label, _ip, _si in self._RANGE_FIELDS
            }
            self.result_input = build_manual_fitting_input(
                self.network,
                fitting_id=self.fitting_id_edit.text().strip(),
                segment_id=str(self.segment_combo.currentData() or ""),
                fitting_type=FittingType(str(self.fitting_type_combo.currentData() or "")),
                reference_velocity=ReferenceVelocity(str(self.reference_combo.currentData() or "")),
                coefficient_k=_optional_float(self.k_edit, "Coefficient K"),
                air_density_kg_m3=_optional_float(self.density_edit, "Air density"),
                geometry=geometry,
                manufacturer=self.manufacturer_edit.text().strip(),
                model_number=self.model_edit.text().strip(),
                source_document=self.document_edit.text().strip(),
                source_page=self.page_edit.text().strip(),
                unit_system=str(self.unit_system_combo.currentData()),
                explicit_reference_velocity_fpm=_optional_float(
                    self.velocity_edit, "Explicit reference velocity"
                ),
                restrictions=self.restrictions_edit.text().strip(),
                test_standard=self.standard_edit.text().strip(),
                **ranges,
            )
        except (ManualFittingEntryError, ValueError, TypeError) as exc:
            QMessageBox.warning(self, "Manual Fitting Input Invalid", str(exc))
            return
        self.accept()


class FittingInputEditorDialog(QDialog):
    """Review, add, and remove typed fitting inputs for one canonical network."""

    def __init__(
        self,
        network: Mapping[str, Any],
        fittings: tuple[FittingInput, ...] = (),
        *,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Network Fitting Inputs")
        self.resize(700, 480)
        self.network = network
        self._fittings = list(fittings)
        root = QVBoxLayout(self)
        root.addWidget(QLabel(
            "These typed inputs are saved with the network calculation snapshot. "
            "Every coefficient remains subject to applicability review; provisional catalog "
            "values are not verified design values."
        ))
        self.fitting_list = QListWidget()
        root.addWidget(self.fitting_list, 1)
        actions = QHBoxLayout()
        self.add_button = QPushButton("Add ASHRAE Fitting")
        self.add_manual_button = QPushButton("Add Manufacturer / Manual")
        self.remove_button = QPushButton("Remove Selected")
        actions.addWidget(self.add_button)
        actions.addWidget(self.add_manual_button)
        actions.addWidget(self.remove_button)
        actions.addStretch()
        root.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("Save & Recalculate")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.add_button.clicked.connect(self._add_fitting)
        self.add_manual_button.clicked.connect(self._add_manual_fitting)
        self.remove_button.clicked.connect(self._remove_selected)
        self._refresh()

    @property
    def fittings(self) -> tuple[FittingInput, ...]:
        return tuple(self._fittings)

    def _refresh(self) -> None:
        self.fitting_list.clear()
        for fitting in self._fittings:
            item = QListWidgetItem(
                f"{fitting.fitting_id} · {fitting.segment_id} · "
                f"{fitting.fitting_type.value} · K={fitting.coefficient.k:g} · "
                f"{fitting.coefficient.source.value}/{fitting.coefficient.validity.value}"
            )
            item.setToolTip(
                f"Source: {fitting.coefficient.source_reference}\n"
                f"Source version: {fitting.coefficient.source_version or 'Not recorded'}\n"
                f"Reference velocity: {fitting.coefficient.reference_velocity.value}"
            )
            self.fitting_list.addItem(item)
        self.remove_button.setEnabled(bool(self._fittings))

    def _add_fitting(self) -> None:
        try:
            dialog = AddFittingInputDialog(self.network, parent=self)
        except AshraeDatabaseError as exc:
            QMessageBox.warning(self, "ASHRAE Database Unavailable", str(exc))
            return
        if dialog.exec() != QDialog.Accepted or dialog.result_input is None:
            return
        fitting = dialog.result_input
        if any(item.fitting_id == fitting.fitting_id for item in self._fittings):
            QMessageBox.warning(
                self, "Duplicate Fitting ID",
                f"Fitting ID {fitting.fitting_id!r} is already used in this network.",
            )
            return
        self._fittings.append(fitting)
        self._refresh()

    def _add_manual_fitting(self) -> None:
        dialog = ManualFittingInputDialog(self.network, parent=self)
        if dialog.exec() != QDialog.Accepted or dialog.result_input is None:
            return
        fitting = dialog.result_input
        if any(item.fitting_id == fitting.fitting_id for item in self._fittings):
            QMessageBox.warning(
                self, "Duplicate Fitting ID",
                f"Fitting ID {fitting.fitting_id!r} is already used in this network.",
            )
            return
        self._fittings.append(fitting)
        self._refresh()

    def _remove_selected(self) -> None:
        row = self.fitting_list.currentRow()
        if 0 <= row < len(self._fittings):
            self._fittings.pop(row)
            self._refresh()
