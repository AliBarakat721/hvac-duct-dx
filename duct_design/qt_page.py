"""Qt tab for preliminary rectangular duct sizing."""
from __future__ import annotations

import logging
import json
import math
from copy import deepcopy
from dataclasses import asdict

from PySide6.QtCore import Qt, Signal
from hvac_icons import icons
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .catalog import DuctCatalogRepository
from .project_network_workspace import ProjectNetworkWorkspace
from .engine import (
    DuctDesignCalculationError,
    DuctDesignOptions,
    DuctSegmentInput,
    run_design,
)
from .target_friction import (
    TargetFrictionSearchRequest,
    TargetFrictionSearchResult,
    search_target_friction,
)
from .orchestrator import (
    EngineeringCalculationResult,
    EngineeringWorkflowController,
    FanBoundaryInput,
    EngineeringWorkflowError,
    to_primitive,
)
from .integration import NetworkTerminalInput, calculate_integrated_network
from .reporting import export_engineering_report

logger = logging.getLogger(__name__)


class DuctDesignTab(QWidget):
    """Main-window page for independent sizing and connected-network engineering."""

    SIZE_BY_CONSTRAINTS = "Size by Constraints"
    TARGET_FRICTION = "Target Friction"

    project_changed = Signal()
    return_airflow_edit_requested = Signal(str, str, float)
    network_recalculation_requested = Signal(str)
    relationship_resolution_requested = Signal(str)
    relationship_removal_requested = Signal(str)
    return_mapping_requested = Signal(str, str, str, str)
    fitting_inputs_edit_requested = Signal(str, object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("page")
        self.engineering_controller = EngineeringWorkflowController()
        self._engineering_result: EngineeringCalculationResult | None = None
        self._cart_result_snapshot: dict | None = None
        self._complete_fan_result_snapshot: dict | None = None
        self._project_p4_state: dict = {}
        self._project_relationships = None
        self._selection_cart: dict = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 22)
        root.setSpacing(12)

        self.workspace_tabs = QTabWidget()
        self.workspace_tabs.setObjectName("ductDesignWorkspaceTabs")
        self.network_workspace = QWidget()
        self.network_workspace.setObjectName("ductNetworkWorkspace")
        self.network_workspace_layout = QVBoxLayout(self.network_workspace)
        self.network_workspace_layout.setContentsMargins(4, 8, 4, 4)
        self.network_workspace_layout.setSpacing(12)
        self.sizing_workspace = QWidget()
        self.sizing_workspace.setObjectName("independentSizingWorkspace")
        self.sizing_workspace_layout = QVBoxLayout(self.sizing_workspace)
        self.sizing_workspace_layout.setContentsMargins(4, 8, 4, 4)
        self.sizing_workspace_layout.setSpacing(12)
        self.project_network_workspace = ProjectNetworkWorkspace()
        self.complete_fan_status = self.project_network_workspace.complete_fan_status
        self.complete_fan_output = self.project_network_workspace.complete_fan_output
        self.project_network_workspace.return_airflow_edit_requested.connect(
            self.return_airflow_edit_requested
        )
        self.project_network_workspace.network_recalculation_requested.connect(
            self.network_recalculation_requested
        )
        self.project_network_workspace.relationship_resolution_requested.connect(
            self.relationship_resolution_requested
        )
        self.project_network_workspace.relationship_removal_requested.connect(
            self.relationship_removal_requested
        )
        self.project_network_workspace.return_mapping_requested.connect(
            self.return_mapping_requested
        )
        self.project_network_workspace.fitting_inputs_edit_requested.connect(
            self.fitting_inputs_edit_requested
        )
        self.project_network_workspace.complete_fan_calculation_requested.connect(
            self.calculate_complete_fan_circuit
        )

        def _scroll_workspace(workspace: QWidget) -> QScrollArea:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            scroll.setWidget(workspace)
            return scroll

        self.workspace_tabs.addTab(
            _scroll_workspace(self.project_network_workspace), "Project Networks")
        self.workspace_tabs.addTab(
            _scroll_workspace(self.network_workspace), "Manual Network (Advanced)")
        self.workspace_tabs.addTab(
            _scroll_workspace(self.sizing_workspace), "Independent Sizing")
        title = QLabel("Duct Design Workspace")
        title.setObjectName("pageTitle")
        root.addWidget(title)
        subtitle = QLabel(
            "Preliminary sizing for independent constant-flow sections using an "
            "equal-friction round equivalent and Darcy–Weisbach losses."
        )
        subtitle.setObjectName("pageSub")
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)
        root.addWidget(self.workspace_tabs, 1)

        network_group = QGroupBox("Manual Network Engineering — Advanced")
        network_layout = QVBoxLayout(network_group)
        network_help = QLabel(
            "This workspace currently calculates a manually authored network. The Selection Cart "
            "action below creates a review-only preview; it is not the authoritative multi-branch "
            "project network. The JSON editor and template are manual inputs, not saved P4 network data. "
            "Per segment, use duct_shape='ROUND' with diameter_in, or "
            "duct_shape='RECTANGULAR' with width_in and height_in; omitted dimensions "
            "are automatically sized from calculated downstream airflow. For P6 CAD routing, "
            "a round segment also needs an initial diameter_in as a conservative route seed; "
            "the iterative workflow then reselects its final diameter and reroutes."
        )
        network_help.setWordWrap(True)
        network_layout.addWidget(network_help)
        self.engineering_input = QPlainTextEdit()
        self.engineering_input.setObjectName("engineeringNetworkInput")
        self.engineering_input.setTabChangesFocus(False)
        self.engineering_input.setMinimumHeight(180)
        self.engineering_input.setPlainText(self._default_network_json())
        network_layout.addWidget(self.engineering_input)
        integration_actions = QHBoxLayout()
        integration_actions.addWidget(QLabel("Selection Cart system"))
        self.integration_system_combo = QComboBox()
        self.integration_system_combo.setObjectName("integrationSystemCombo")
        integration_actions.addWidget(self.integration_system_combo, 1)
        self.load_cart_network_button = QPushButton("Preview Selection Cart")
        icons.set_button(self.load_cart_network_button, "load", role="default")
        self.load_cart_network_button.setObjectName("secondary")
        self.load_cart_network_button.clicked.connect(
            lambda checked=False: self.calculate_cart_network()
        )
        integration_actions.addWidget(self.load_cart_network_button)
        network_layout.addLayout(integration_actions)
        workflow_actions = QHBoxLayout()
        self.calculate_network_button = QPushButton("Calculate Manual Network")
        icons.set_button(self.calculate_network_button, "calculate", role="on_primary")
        self.calculate_network_button.setObjectName("success")
        self.calculate_network_button.clicked.connect(self.calculate_connected_network)
        workflow_actions.addWidget(self.calculate_network_button)
        self.export_engineering_button = QPushButton("Export Manual Network Report")
        icons.set_button(self.export_engineering_button, "export", role="default")
        self.export_engineering_button.setObjectName("secondary")
        self._set_export_available(
            False, "Calculate a current manual-network result before exporting its report."
        )
        # ``clicked`` emits ``checked: bool``; discard it so it can never be
        # mistaken for the optional ``path`` argument.
        self.export_engineering_button.clicked.connect(
            lambda checked=False: self.export_engineering_report()
        )
        workflow_actions.addWidget(self.export_engineering_button)
        self.engineering_status = QLabel("Network not yet calculated.")
        self.engineering_status.setObjectName("hint")
        self.engineering_status.setWordWrap(True)
        workflow_actions.addWidget(self.engineering_status, 1)
        network_layout.addLayout(workflow_actions)
        self.engineering_output = QPlainTextEdit()
        self.engineering_output.setObjectName("engineeringNetworkResults")
        self.engineering_output.setReadOnly(True)
        self.engineering_output.setMaximumHeight(210)
        network_layout.addWidget(self.engineering_output)
        self.network_workspace_layout.addWidget(network_group)

        notice = QLabel(
            "Independent sizing only: these rows are separate constant-flow sections, not a "
            "connected project network. ΣK is an aggregate user input; fitting-specific "
            "applicability, system balancing, fan boundary completeness, and SMACNA construction "
            "compliance are not established by this screening workflow. Engineer review is required."
        )
        notice.setObjectName("warn")
        notice.setWordWrap(True)
        notice.setFrameShape(QFrame.StyledPanel)
        notice.setContentsMargins(10, 8, 10, 8)
        self.sizing_workspace_layout.addWidget(notice)

        content = QHBoxLayout()
        content.setSpacing(14)
        self.sizing_workspace_layout.addLayout(content, 1)

        left = QVBoxLayout()
        left.setSpacing(10)
        content.addLayout(left, 3)

        segment_group = QGroupBox("Duct segments — one row per independent section")
        segment_layout = QVBoxLayout(segment_group)
        self.segment_table = QTableWidget(0, 4)
        self.segment_table.setObjectName("ductSegmentTable")
        self.segment_table.setHorizontalHeaderLabels(
            ["Tag", "Airflow (CFM)", "Length (ft)", "ΣK"]
        )
        self.segment_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        for column in range(1, 4):
            self.segment_table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.Stretch
            )
        self.segment_table.verticalHeader().setVisible(False)
        self.segment_table.setMinimumHeight(140)
        segment_layout.addWidget(self.segment_table)
        row_actions = QHBoxLayout()
        self.add_segment_button = QPushButton("Add segment")
        self.add_segment_button.setObjectName("secondary")
        self.add_segment_button.clicked.connect(self._add_segment_row)
        self.remove_segment_button = QPushButton("Remove selected")
        self.remove_segment_button.setObjectName("secondary")
        self.remove_segment_button.clicked.connect(self._remove_selected_rows)
        row_actions.addWidget(self.add_segment_button)
        row_actions.addWidget(self.remove_segment_button)
        row_actions.addStretch(1)
        segment_layout.addLayout(row_actions)
        left.addWidget(segment_group)
        self._add_segment_row(tag="S1", airflow=1000.0, length=50.0, fitting_k=0.0)

        criteria_group = QGroupBox("Sizing criteria and air properties")
        criteria = QGridLayout(criteria_group)
        criteria.setHorizontalSpacing(12)
        criteria.setVerticalSpacing(7)
        self.sizing_mode = QComboBox()
        self.sizing_mode.setObjectName("sizingMode")
        self.sizing_mode.addItems([self.SIZE_BY_CONSTRAINTS, self.TARGET_FRICTION])
        self.sizing_mode.setToolTip(
            "Choose the independent-segment sizing objective. The default preserves the existing constraint workflow."
        )
        criteria.addWidget(QLabel("Sizing mode"), 0, 0)
        criteria.addWidget(self.sizing_mode, 0, 1)
        self.sizing_mode_help = QLabel(
            "Size by Constraints enforces maximum friction; Target Friction selects the closest valid straight-friction result."
        )
        self.sizing_mode_help.setWordWrap(True)
        self.sizing_mode_help.setObjectName("hint")
        criteria.addWidget(self.sizing_mode_help, 0, 2, 1, 3)
        self.target_friction_label = QLabel("Target friction rate")
        self.target_friction_rate = self._number(
            0.0001, 10, 4, 0.08, " in.w.g./100 ft"
        )
        self.target_friction_rate.setObjectName("targetFrictionRate")
        self.target_friction_rate.setToolTip(
            "Optimization objective for straight-duct friction, not a maximum allowable friction constraint."
        )
        criteria.addWidget(self.target_friction_label, 1, 0)
        criteria.addWidget(self.target_friction_rate, 1, 1)
        self.max_velocity = self._number(100, 8000, 0, 1500, " fpm")
        self.max_friction = self._number(0.001, 10, 3, 0.08, " in.w.g./100 ft")
        self.min_height = self._number(2, 100, 1, 8, " in")
        self.max_height = self._number(2, 100, 1, 24, " in")
        self.min_width = self._number(2, 200, 1, 8, " in")
        self.max_width = self._number(2, 200, 1, 48, " in")
        self.size_step = self._number(0.25, 12, 2, 1, " in")
        self.max_aspect = self._number(1, 20, 2, 4, " : 1")
        self.temperature = self._number(10, 60, 1, 20, " °C")
        self.pressure = self._number(50, 120, 3, 101.325, " kPa abs")
        self.roughness = self._number(0, 5, 3, 0.09, " mm")
        self.roughness_material_combo = QComboBox()
        self.roughness_material_combo.setObjectName("ductRoughnessMaterial")
        self.roughness_material_combo.addItem("Custom roughness (mm)")
        self.roughness_condition_combo = QComboBox()
        self.roughness_condition_combo.setObjectName("ductRoughnessCondition")
        self.roughness_condition_combo.addItem("Select condition")
        self._roughness_catalog = DuctCatalogRepository()
        self._roughness_records = self._roughness_catalog.list_duct_roughness()
        for material in sorted({row["material"] for row in self._roughness_records}):
            self.roughness_material_combo.addItem(material)
        fields = [
            ("Maximum velocity", self.max_velocity),
            ("Maximum friction rate", self.max_friction),
            ("Minimum duct height", self.min_height),
            ("Maximum duct height", self.max_height),
            ("Minimum duct width", self.min_width),
            ("Maximum duct width", self.max_width),
            ("Size grid increment", self.size_step),
            ("Maximum aspect ratio", self.max_aspect),
            ("Dry-bulb air temperature", self.temperature),
            ("Absolute air pressure", self.pressure),
            ("Absolute roughness", self.roughness),
        ]
        for index, (label, widget) in enumerate(fields):
            row, pair = divmod(index, 2)
            row += 2
            criteria.addWidget(QLabel(label), row, pair * 2)
            criteria.addWidget(widget, row, pair * 2 + 1)
        self.max_velocity.setToolTip("Screening limit on actual mean velocity in the rectangular duct.")
        self.max_friction.setToolTip("Straight-duct friction criterion; fitting losses are reported separately.")
        self.max_aspect.setToolTip("Project screening cap; not a universal code limit.")
        self.roughness.setToolTip("SMACNA clean galvanized reference is 0.09 mm; override only with a documented basis.")
        criteria.addWidget(QLabel("Roughness material"), 8, 0)
        criteria.addWidget(self.roughness_material_combo, 8, 1)
        criteria.addWidget(QLabel("Material condition"), 8, 2)
        criteria.addWidget(self.roughness_condition_combo, 8, 3)
        self.roughness_provenance_label = QLabel(
            "Custom roughness: user-supplied value; no catalog source is asserted."
        )
        self.roughness_provenance_label.setObjectName("ductRoughnessProvenance")
        self.roughness_provenance_label.setWordWrap(True)
        criteria.addWidget(self.roughness_provenance_label, 9, 0, 1, 4)
        left.addWidget(criteria_group)

        self.roughness_material_combo.currentTextChanged.connect(
            self._roughness_material_changed
        )
        self.roughness_condition_combo.currentTextChanged.connect(
            self._roughness_provenance_changed
        )
        actions = QHBoxLayout()
        self.calculate_button = QPushButton("Calculate duct sizes")
        self.calculate_button.setObjectName("success")
        self.calculate_button.clicked.connect(self.calculate)
        actions.addWidget(self.calculate_button)
        self.status_label = QLabel("Ready. Results are preliminary engineering estimates.")
        self.status_label.setObjectName("hint")
        self.status_label.setWordWrap(True)
        actions.addWidget(self.status_label, 1)
        left.addLayout(actions)

        results_group = QGroupBox("Calculated results")
        results_layout = QVBoxLayout(results_group)
        self.results_table = QTableWidget(0, 11)
        self.results_table.setObjectName("ductResultsTable")
        self.results_table.setHorizontalHeaderLabels([
            "Tag", "W × H (in)", "Velocity (fpm)", "Dₑq (in)", "Re", "Darcy f",
            "Friction (in.w.g./100 ft)", "Straight loss (in.w.g.)",
            "K loss (in.w.g.)", "Total modelled loss (in.w.g.)", "Status",
        ])
        self.results_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.results_table.horizontalHeader().setStretchLastSection(True)
        self.results_table.verticalHeader().setVisible(False)
        self.results_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.results_table.setSelectionBehavior(QTableWidget.SelectRows)
        results_layout.addWidget(self.results_table)
        self.sizing_workspace_layout.addWidget(results_group, 1)
        self.segment_table.itemChanged.connect(self._mark_stale)
        self.engineering_input.textChanged.connect(self._engineering_inputs_changed)
        for widget in (
            self.max_velocity, self.max_friction, self.min_height, self.max_height,
            self.min_width, self.max_width, self.size_step, self.max_aspect,
            self.temperature, self.pressure, self.roughness,
        ):
            widget.valueChanged.connect(self._mark_stale)
        self.sizing_mode.currentIndexChanged.connect(self._sizing_mode_changed)
        self.target_friction_rate.valueChanged.connect(self._mark_stale)
        self._sizing_mode_changed()
        self._roughness_material_changed(self.roughness_material_combo.currentText())

    @staticmethod
    def _number(minimum: float, maximum: float, decimals: int, value: float, suffix: str) -> QDoubleSpinBox:
        widget = QDoubleSpinBox()
        widget.setRange(minimum, maximum)
        widget.setDecimals(decimals)
        widget.setValue(value)
        widget.setSuffix(suffix)
        widget.setKeyboardTracking(False)
        widget.setMinimumWidth(125)
        return widget

    def _add_segment_row(
        self,
        *,
        tag: str | None = None,
        airflow: float = 500.0,
        length: float = 25.0,
        fitting_k: float = 0.0,
    ) -> None:
        row = self.segment_table.rowCount()
        self.segment_table.insertRow(row)
        values = [tag or f"S{row + 1}", f"{airflow:g}", f"{length:g}", f"{fitting_k:g}"]
        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            if column > 0:
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.segment_table.setItem(row, column, item)
        if hasattr(self, "status_label"):
            self._mark_stale()

    def _remove_selected_rows(self) -> None:
        rows = sorted({index.row() for index in self.segment_table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.segment_table.removeRow(row)
        if rows:
            self._mark_stale()

    def _roughness_material_changed(self, material: str) -> None:
        """Populate exact condition choices without silently choosing one."""
        self.roughness_condition_combo.blockSignals(True)
        self.roughness_condition_combo.clear()
        if self.roughness_material_combo.currentIndex() == 0:
            self.roughness_condition_combo.addItem("Select condition")
            self.roughness_condition_combo.setEnabled(False)
            self.roughness.setEnabled(True)
        else:
            self.roughness_condition_combo.addItem("Select condition")
            conditions = sorted(
                row["condition"]
                for row in self._roughness_records
                if row["material"] == material
            )
            self.roughness_condition_combo.addItems(conditions)
            self.roughness_condition_combo.setEnabled(True)
            self.roughness.setEnabled(False)
        self.roughness_condition_combo.setCurrentIndex(0)
        self.roughness_condition_combo.blockSignals(False)
        self._roughness_provenance_changed()

    def _roughness_provenance_changed(self, *_args) -> None:
        """Show the exact catalog source or identify a user-entered roughness."""
        material = self.roughness_material_combo.currentText()
        condition = self.roughness_condition_combo.currentText()
        if self.roughness_material_combo.currentIndex() == 0:
            self.roughness_provenance_label.setText(
                "Custom roughness: user-supplied value; no catalog source is asserted."
            )
        elif condition == "Select condition":
            self.roughness_provenance_label.setText(
                "Select a material condition to inspect its source provenance."
            )
        else:
            record = next(
                (
                    row for row in self._roughness_records
                    if row["material"] == material and row["condition"] == condition
                ),
                None,
            )
            if record is None:
                self.roughness_provenance_label.setText(
                    "Catalog record unavailable; roughness provenance is unverified."
                )
            else:
                self.roughness_provenance_label.setText(
                    f"Catalog value: {record['roughness_mm']} mm · "
                    f"Source: {record.get('source') or 'Not recorded'} · "
                    f"Workbook: {record.get('source_workbook') or 'Not recorded'} · "
                    f"Sheet/row: {record.get('source_sheet') or 'Not recorded'} / "
                    f"{record.get('source_row') or 'Not recorded'} · "
                    f"SHA-256: {record.get('source_sha256') or 'Not recorded'}"
                )
        self._mark_stale()

    def _sizing_mode_changed(self, *_args) -> None:
        target_mode = self.sizing_mode.currentText() == self.TARGET_FRICTION
        self.target_friction_label.setVisible(target_mode)
        self.target_friction_rate.setVisible(target_mode)
        self.target_friction_rate.setEnabled(target_mode)
        self.max_friction.setEnabled(not target_mode)
        self.max_friction.setToolTip(
            "Ignored in Target Friction mode; the target friction rate is an independent optimization objective."
            if target_mode
            else "Straight-duct friction criterion; fitting losses are reported separately."
        )
        self._set_result_headers(target_mode)
        self._mark_stale()

    def _set_result_headers(self, target_mode: bool) -> None:
        if target_mode:
            headers = [
                "Tag", "W × H (in)", "Velocity (fpm)", "Dₑq (in)", "Re", "Darcy f",
                "Actual friction (in.w.g./100 ft)", "Target friction (in.w.g./100 ft)",
                "Deviation (in.w.g./100 ft)", "Straight loss (in.w.g.)",
                "Fitting loss (in.w.g.)", "Total modelled loss (in.w.g.)", "Status",
            ]
        else:
            headers = [
                "Tag", "W × H (in)", "Velocity (fpm)", "Dₑq (in)", "Re", "Darcy f",
                "Friction (in.w.g./100 ft)", "Straight loss (in.w.g.)",
                "K loss (in.w.g.)", "Total modelled loss (in.w.g.)", "Status",
            ]
        self.results_table.setColumnCount(len(headers))
        self.results_table.setHorizontalHeaderLabels(headers)

    def _mark_stale(self, *_args) -> None:
        if self.results_table.rowCount():
            self.results_table.setRowCount(0)
            self.status_label.setText(
                "Inputs changed; prior results were cleared. Calculate again."
            )
        self._clear_engineering_result()

    def _engineering_inputs_changed(self) -> None:
        self._clear_engineering_result()
        self.project_changed.emit()

    def set_project_network_state(self, p4_state: dict | None, relationships=None) -> None:
        """Render canonical P4 networks and retain the live registry for fan pairing."""
        self._project_p4_state = (
            deepcopy(dict(p4_state)) if isinstance(p4_state, dict) else {}
        )
        self._project_relationships = relationships
        self.project_network_workspace.set_project_state(p4_state, relationships)
        if self._complete_fan_result_snapshot is not None:
            self._complete_fan_result_snapshot["status"] = "HISTORICAL_UNVERIFIED"
            self.complete_fan_output.setPlainText(
                json.dumps(self._complete_fan_result_snapshot, indent=2, ensure_ascii=False)
            )
            self.complete_fan_status.setText(
                "Project networks/relationships changed; prior paired result is historical. Recalculate."
            )

    def set_selection_cart(self, cart: dict | None) -> None:
        """Expose persisted Cart records to the engineering integration UI."""
        self._selection_cart = cart if isinstance(cart, dict) else {}
        current = self.integration_system_combo.currentText()
        self.integration_system_combo.blockSignals(True)
        self.integration_system_combo.clear()
        self.integration_system_combo.addItems(list(self._selection_cart))
        if current in self._selection_cart:
            self.integration_system_combo.setCurrentText(current)
        self.integration_system_combo.blockSignals(False)
        has_cart = bool(self._selection_cart)
        self.integration_system_combo.setEnabled(has_cart)
        self.load_cart_network_button.setEnabled(has_cart)

    def _set_export_available(self, available: bool, reason: str | None = None) -> None:
        self.export_engineering_button.setEnabled(available)
        self.export_engineering_button.setToolTip(
            "Export the current connected-network engineering report."
            if available else (reason or "Recalculate a current connected network before exporting.")
        )

    @staticmethod
    def _cart_network_inputs(name: str, item: dict):
        from integration.equipment_cart_integration import require_confirmed_cart_item

        rated_airflow = require_confirmed_cart_item(item)
        selection = item.get("diffuser_selection") or {}
        length = item.get("duct_length_ft", item.get("network_terminal_length_ft"))
        try:
            length = float(length)
        except (TypeError, ValueError):
            length = None
        if length is None or length <= 0:
            raise ValueError(
                f"System {name!r} has no positive duct_length_ft; enter the "
                "branch length before calculating the integrated network."
            )
        equipment = {
            "selected_equipment_id": (
                item.get("indoor_unit_id")
                or item.get("equipment_id")
                or item.get("indoor_model")
                or item.get("model")
                or name
            ),
            "rated_airflow_cfm": rated_airflow,
            "available_esp_inwg": (
                item.get("airflow_esp_inwg")
                if isinstance(item.get("available_esp_provenance"), dict)
                and item["available_esp_provenance"].get("status")
                == "VERIFIED_CATALOG_OPERATING_POINT"
                and item["available_esp_provenance"].get("value_inwg")
                == item.get("airflow_esp_inwg")
                else None
            ),
            "available_esp_provenance": item.get("available_esp_provenance"),
        }
        terminal = NetworkTerminalInput(
            terminal_id=f"{name}:DIFFUSER",
            room_id=str(item.get("canonical_room_id") or item.get("room_id") or item.get("system") or name),
            length_ft=length,
            diffuser_selection=selection,
            width_in=item.get("duct_width_in"),
            height_in=item.get("duct_height_in"),
            fitting_k=float(item.get("duct_fitting_k", 0.0) or 0.0),
        )
        return equipment, (terminal,)

    def calculate_cart_network(self, *, show_dialog: bool = True) -> bool:
        """Calculate directly from one persisted equipment/diffuser Cart record."""
        self._clear_engineering_result()
        name = self.integration_system_combo.currentText()
        item = self._selection_cart.get(name)
        try:
            if not item:
                raise ValueError("Select a project system from the Selection Cart first.")
            equipment, terminals = self._cart_network_inputs(name, item)
            result = calculate_integrated_network(equipment, terminals, self._options())
        except (ValueError, TypeError, KeyError) as exc:
            self.engineering_status.setText(f"Cart integration not completed: {exc}")
            if show_dialog:
                QMessageBox.warning(self, "Cart network input error", str(exc))
            return False
        self._engineering_result = None
        self._cart_result_snapshot = {
            "system_name": name,
            "result": to_primitive(result),
            "status": "CURRENT",
        }
        self.engineering_output.setPlainText(
            json.dumps(self._cart_result_snapshot, indent=2, ensure_ascii=False))
        verification = result.esp_verification
        self.engineering_status.setText(
            f"Integrated {name}: {result.allocated_airflow_cfm:g} CFM allocated; "
            f"{result.airflow_reconciliation}; ESP {verification.status.value} "
            "(duct-path screening only; not complete fan/system approval)."
        )
        self._set_export_available(
            False, "The Cart snapshot is review-only. Run Calculate Manual Network before exporting."
        )
        self.project_changed.emit()
        return True

    def _clear_engineering_result(self) -> None:
        self._engineering_result = None
        self._cart_result_snapshot = None
        if hasattr(self, "engineering_output"):
            self.engineering_output.clear()
            self.engineering_status.setText("Inputs changed; manual-network result is stale. Recalculate.")
            self._set_export_available(
                False, "Inputs changed or calculation failed; recalculate a current manual-network result before exporting."
            )

    def _segments_from_table(self) -> tuple[DuctSegmentInput, ...]:
        segments = []
        for row in range(self.segment_table.rowCount()):
            values = [self.segment_table.item(row, column) for column in range(4)]
            if any(item is None for item in values):
                raise DuctDesignCalculationError(f"Segment row {row + 1} has a blank cell.")
            try:
                tag = values[0].text().strip() or f"Segment {row + 1}"
                segments.append(DuctSegmentInput(
                    tag=tag,
                    airflow_cfm=float(values[1].text().replace(",", "")),
                    length_ft=float(values[2].text().replace(",", "")),
                    fitting_k=float(values[3].text().replace(",", "")),
                ))
            except ValueError as exc:
                raise DuctDesignCalculationError(
                    f"Segment row {row + 1} contains a non-numeric value."
                ) from exc
        return tuple(segments)

    def _options(self) -> DuctDesignOptions:
        return DuctDesignOptions(
            max_velocity_fpm=self.max_velocity.value(),
            max_friction_inwg_100ft=self.max_friction.value(),
            min_height_in=self.min_height.value(),
            max_height_in=self.max_height.value(),
            min_width_in=self.min_width.value(),
            max_width_in=self.max_width.value(),
            size_step_in=self.size_step.value(),
            max_aspect_ratio=self.max_aspect.value(),
            air_temperature_c=self.temperature.value(),
            absolute_pressure_kpa=self.pressure.value(),
            roughness_mm=self.roughness.value(),
            roughness_material=(
                None if self.roughness_material_combo.currentIndex() == 0
                else self.roughness_material_combo.currentText()
            ),
            roughness_condition=(
                None if self.roughness_material_combo.currentIndex() == 0
                else (
                    self.roughness_condition_combo.currentText()
                    if self.roughness_condition_combo.currentIndex() > 0
                    else ""
                )
            ),
        )

    def calculate(self) -> bool:
        """Read the rows, call the pure calculation engine, and render results."""
        try:
            segments = self._segments_from_table()
            options = self._options()
            target_mode = self.sizing_mode.currentText() == self.TARGET_FRICTION
            if target_mode:
                target = self.target_friction_rate.value()
                results = tuple(
                    search_target_friction(
                        TargetFrictionSearchRequest(
                            segment=segment,
                            options=options,
                            target_friction_inwg_100ft=target,
                        )
                    )
                    for segment in segments
                )
            else:
                results = run_design(segments, options)
        except DuctDesignCalculationError as exc:
            self.results_table.setRowCount(0)
            self.status_label.setText(f"Calculation not completed: {exc}")
            QMessageBox.warning(self, "Duct design input / sizing error", str(exc))
            return False
        except Exception:  # UI boundary: an engine defect must not close the application.
            logger.exception("Unexpected failure while calculating duct design")
            self.results_table.setRowCount(0)
            self.status_label.setText("Calculation failed unexpectedly; see the application log.")
            QMessageBox.critical(
                self,
                "Duct design calculation failed",
                "An unexpected error prevented the calculation. See the application log.",
            )
            return False
        self.results_table.setRowCount(len(results))
        for row, result in enumerate(results):
            if isinstance(result, TargetFrictionSearchResult):
                sizing = result.sizing_result
                status = "CLOSEST AVAILABLE — screening only"
                if sizing.warnings:
                    status = "REVIEW — " + "; ".join(sizing.warnings)
                values = [
                    sizing.tag,
                    f"{sizing.width_in:g} × {sizing.height_in:g}",
                    f"{sizing.velocity_fpm:,.0f}",
                    f"{sizing.equivalent_diameter_in:.2f}",
                    f"{sizing.reynolds_number:,.0f}",
                    f"{sizing.darcy_friction_factor:.5f}",
                    f"{result.actual_friction_inwg_100ft:.4f}",
                    f"{result.target_friction_inwg_100ft:.4f}",
                    f"{result.friction_deviation_inwg_100ft:.4f}",
                    f"{sizing.straight_friction_loss_inwg:.4f}",
                    f"{sizing.fitting_loss_inwg:.4f}",
                    f"{sizing.total_modeled_loss_inwg:.4f}",
                    status,
                ]
            else:
                status = "PASS — screening only"
                if result.warnings:
                    status = "REVIEW — transitional Re"
                values = [
                    result.tag,
                    f"{result.width_in:g} × {result.height_in:g}",
                    f"{result.velocity_fpm:,.0f}",
                    f"{result.equivalent_diameter_in:.2f}",
                    f"{result.reynolds_number:,.0f}",
                    f"{result.darcy_friction_factor:.5f}",
                    f"{result.friction_rate_inwg_100ft:.4f}",
                    f"{result.straight_friction_loss_inwg:.4f}",
                    f"{result.fitting_loss_inwg:.4f}",
                    f"{result.total_modeled_loss_inwg:.4f}",
                    status,
                ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignCenter)
                self.results_table.setItem(row, column, item)
        if target_mode:
            self.status_label.setText(
                f"Selected the closest target-friction candidate for {len(results)} independent segment(s). "
                "Actual straight friction, target, deviation, and fitting losses are reported separately."
            )
        else:
            self.status_label.setText(
                f"Sized {len(results)} independent segment(s). Values include only straight friction "
                "and user-entered ΣK losses; they are not a connected-system pressure calculation."
            )
        return True

    @staticmethod
    def _default_network_json() -> str:
        from .engine import DuctDesignOptions

        return json.dumps({
            "network": {
                "network_id": "SUPPLY-1", "network_type": "SUPPLY",
                "nodes": [
                    {"node_id": "SOURCE", "node_type": "SOURCE"},
                    {"node_id": "JUNCTION", "node_type": "JUNCTION"},
                    {"node_id": "TERM-A", "node_type": "TERMINAL"},
                    {"node_id": "TERM-B", "node_type": "TERMINAL"},
                ],
                "segments": [
                    {"segment_id": "MAIN", "start_node_id": "SOURCE", "end_node_id": "JUNCTION", "length_ft": 30},
                    {"segment_id": "BR-A", "start_node_id": "JUNCTION", "end_node_id": "TERM-A", "length_ft": 20},
                    {"segment_id": "BR-B", "start_node_id": "JUNCTION", "end_node_id": "TERM-B", "length_ft": 25},
                ],
                "terminals": [
                    {"terminal_id": "A", "node_id": "TERM-A", "required_airflow_cfm": 1000},
                    {"terminal_id": "B", "node_id": "TERM-B", "required_airflow_cfm": 1500},
                ],
                "source_node_id": "SOURCE", "source_airflow_cfm": 2500,
            },
            "options": asdict(DuctDesignOptions()),
            "fittings": [],
            "fan_boundary": {
                "fan_id": "FAN-1", "air_density_kg_m3": 1.204,
                "boundaries_defined": False, "known_components_complete": False,
                "inlet_reference": None, "outlet_reference": None,
                "inlet_velocity_fpm": None, "outlet_velocity_fpm": None,
            },
        }, indent=2)


    def calculate_complete_fan_circuit(
        self, system_id: str, *, show_dialog: bool = True
    ) -> bool:
        """Recalculate both current P4 sides, resolve project identities, and snapshot the pair."""
        try:
            if not isinstance(system_id, str) or not system_id.strip():
                raise EngineeringWorkflowError("Select a valid project system first.")
            networks = self._project_p4_state.get("networks")
            if not isinstance(networks, dict):
                raise EngineeringWorkflowError("The project has no canonical P4 network registry.")

            matching: dict[str, list[tuple[str, dict]]] = {"SUPPLY": [], "RETURN": []}
            for network_id, raw_entry in networks.items():
                if not isinstance(raw_entry, dict):
                    continue
                entry_system = str(raw_entry.get("system_id") or "").strip()
                snapshot = raw_entry.get("result_snapshot")
                if entry_system != system_id or not isinstance(snapshot, dict):
                    continue
                if str(snapshot.get("system_id") or "").strip() != system_id:
                    raise EngineeringWorkflowError(
                        f"Network {network_id!r} has a mismatched saved system identity."
                    )
                network_type = str(snapshot.get("network_type") or "").upper()
                if network_type not in matching:
                    continue
                state, reason = self.project_network_workspace._status(raw_entry)
                if state != "CURRENT":
                    raise EngineeringWorkflowError(
                        f"{network_type} network {network_id!r} is not current: {reason}"
                    )
                matching[network_type].append((str(network_id), raw_entry))

            if len(matching["SUPPLY"]) != 1 or len(matching["RETURN"]) != 1:
                raise EngineeringWorkflowError(
                    f"System {system_id!r} must have exactly one CURRENT SUPPLY and one CURRENT RETURN network."
                )

            def recalculate(
                network_id: str, entry: dict
            ) -> tuple[EngineeringCalculationResult, dict]:
                snapshot = entry["result_snapshot"]
                network_payload = entry.get("network")
                if (
                    snapshot.get("network_id") != network_id
                    or not isinstance(network_payload, dict)
                    or network_payload.get("network_id") != network_id
                    or snapshot.get("system_id") != system_id
                    or snapshot.get("network_type") != network_payload.get("network_type")
                ):
                    raise EngineeringWorkflowError(
                        f"Network {network_id!r} has inconsistent saved network/system identity."
                    )
                provenance = snapshot.get("provenance")
                if not isinstance(provenance, dict):
                    raise EngineeringWorkflowError("P4 network snapshot has no calculation provenance.")
                calculation_inputs = provenance.get("calculation_inputs")
                if not isinstance(calculation_inputs, dict):
                    raise EngineeringWorkflowError("P4 snapshot is missing reproducible calculation inputs.")
                fan_boundary = calculation_inputs.get("fan_boundary")
                options = calculation_inputs.get("options")
                fittings = calculation_inputs.get("fittings")
                network = entry.get("network")
                if not all(isinstance(value, dict) for value in (fan_boundary, options, network)):
                    raise EngineeringWorkflowError(
                        "P4 network snapshot is missing network, options, or Fan Boundary inputs."
                    )
                required_boundary_fields = {
                    "fan_id", "inlet_reference", "outlet_reference",
                    "inlet_velocity_fpm", "outlet_velocity_fpm",
                    "boundaries_defined", "known_components_complete",
                    "air_density_kg_m3", "air_density_unit",
                }
                if not required_boundary_fields.issubset(fan_boundary):
                    raise EngineeringWorkflowError(
                        "Saved Fan Boundary definition is incomplete; defaults will not be inferred."
                    )
                if not isinstance(fittings, list):
                    raise EngineeringWorkflowError("P4 fitting input snapshot must be a list.")
                payload = {
                    "network": network,
                    "options": options,
                    "fittings": fittings,
                    "fan_boundary": fan_boundary,
                }
                result = self.engineering_controller.calculate_from_json(
                    json.dumps(payload, ensure_ascii=False)
                )
                if to_primitive(result.network_result) != snapshot.get("network_result"):
                    raise EngineeringWorkflowError(
                        f"Network {result.network_result.network_id!r} no longer reproduces its saved P4 result."
                    )
                if to_primitive(result.critical_path) != snapshot.get("critical_path"):
                    raise EngineeringWorkflowError(
                        f"Network {result.network_result.network_id!r} critical-path evidence is stale."
                    )
                if to_primitive(result.fitting_results) != snapshot.get("fitting_results"):
                    raise EngineeringWorkflowError(
                        f"Network {result.network_result.network_id!r} fitting evidence is stale."
                    )
                if result.critical_path is None or result.critical_path.status.value != "COMPLETE":
                    raise EngineeringWorkflowError(
                        f"Network {result.network_result.network_id!r} has no complete all-terminal pressure analysis."
                    )
                return result, fan_boundary

            supply_id, supply_entry = matching["SUPPLY"][0]
            return_id, return_entry = matching["RETURN"][0]
            supply_result, supply_boundary = recalculate(supply_id, supply_entry)
            return_result, return_boundary = recalculate(return_id, return_entry)
            if supply_boundary != return_boundary:
                raise EngineeringWorkflowError(
                    "SUPPLY and RETURN do not share the same saved Fan Boundary definition."
                )
            try:
                fan_boundary = FanBoundaryInput(**supply_boundary)
            except TypeError as exc:
                raise EngineeringWorkflowError(f"Saved Fan Boundary input is invalid: {exc}") from exc

            if self._project_relationships is None:
                raise EngineeringWorkflowError(
                    "The live ProjectRelationshipRegistry is unavailable; canonical room pairing is blocked."
                )
            paired_result = self.engineering_controller.orchestrator.calculate_complete_fan_pressure_from_project_registry(
                supply_result.critical_path,
                return_result.critical_path,
                project_relationships=self._project_relationships,
                system_id=system_id,
                supply_design_airflow_cfm=supply_result.network_result.calculated_airflow_cfm,
                return_design_airflow_cfm=return_result.network_result.calculated_airflow_cfm,
                fan_boundary=fan_boundary,
            )
            result_status = paired_result.status.value
            self._complete_fan_result_snapshot = {
                "status": (
                    "CURRENT"
                    if result_status == "COMPLETE_MODELLED"
                    else result_status
                ),
                "system_id": system_id,
                "supply_network_id": supply_id,
                "return_network_id": return_id,
                "supply_p4_input_fingerprint": supply_entry["result_snapshot"].get("input_fingerprint"),
                "return_p4_input_fingerprint": return_entry["result_snapshot"].get("input_fingerprint"),
                "supply_design_airflow_cfm": supply_result.network_result.calculated_airflow_cfm,
                "return_design_airflow_cfm": return_result.network_result.calculated_airflow_cfm,
                "fan_pressure_result": to_primitive(paired_result),
            }
            self.complete_fan_output.setPlainText(
                json.dumps(self._complete_fan_result_snapshot, indent=2, ensure_ascii=False)
            )
            if result_status == "COMPLETE_MODELLED":
                self.complete_fan_status.setText(
                    f"{system_id}: paired circuit modelled. "
                    f"Total component loss {paired_result.component_pressure_loss_inwg:.3f} in.w.g.; "
                    f"external static {paired_result.fan_external_static_pressure_inwg if paired_result.fan_external_static_pressure_inwg is not None else 'UNVERIFIED'}."
                )
            else:
                self.complete_fan_status.setText(
                    f"{system_id}: {result_status}. Review diagnostics; no complete pressure acceptance is claimed."
                )
            self.project_changed.emit()
            return result_status == "COMPLETE_MODELLED"
        except (EngineeringWorkflowError, ValueError, TypeError, KeyError) as exc:
            self._complete_fan_result_snapshot = None
            self.complete_fan_output.clear()
            self.complete_fan_status.setText(f"Paired fan calculation blocked: {exc}")
            if show_dialog:
                QMessageBox.warning(self, "Complete fan circuit not calculated", str(exc))
            return False
        except Exception as exc:
            logger.exception("Unexpected complete fan circuit calculation failure")
            self._complete_fan_result_snapshot = None
            self.complete_fan_output.clear()
            self.complete_fan_status.setText(f"Paired fan calculation failed: {exc}")
            if show_dialog:
                QMessageBox.critical(self, "Complete fan circuit failed", str(exc))
            return False

    def calculate_connected_network(self, *, show_dialog: bool = True) -> bool:
        """UI action -> controller -> orchestrator -> domain engines -> result model."""
        try:
            result = self.engineering_controller.calculate_from_json(self.engineering_input.toPlainText())
        except (EngineeringWorkflowError, ValueError, TypeError) as exc:
            self._clear_engineering_result()
            self.engineering_status.setText(f"Calculation not completed: {exc}")
            if show_dialog:
                QMessageBox.warning(self, "Engineering workflow input error", str(exc))
            return False
        except Exception as exc:
            logger.exception("Unexpected connected-network calculation failure")
            self._clear_engineering_result()
            self.engineering_status.setText(f"Calculation failed: {exc}")
            if show_dialog:
                QMessageBox.critical(self, "Engineering workflow failed", str(exc))
            return False
        self._engineering_result = result
        self._cart_result_snapshot = None
        self.engineering_output.setPlainText(json.dumps(to_primitive(result), indent=2, ensure_ascii=False))
        fan = result.fan_result
        fan_text = f"Fan pressure: {fan.status.value}" if fan else "Fan pressure: unavailable for this network type or incomplete critical path"
        if fan and fan.fan_total_pressure_inwg is None:
            fan_text += " (boundary velocities/required inputs missing; no zero default applied)"
        self.engineering_status.setText(
            f"{result.network_result.network_type.value} {result.network_result.network_id}: "
            f"{result.network_result.calculated_airflow_cfm:g} CFM; "
            f"{len(result.network_result.segments)} segments; "
            f"critical terminal: {result.critical_path.critical_terminal_id if result.critical_path else 'n/a'}; {fan_text}"
        )
        self._set_export_available(True)
        self.project_changed.emit()
        return True

    def export_engineering_report(self, path: str | None = None) -> bool:
        if self._engineering_result is None:
            self.engineering_status.setText("Calculate a manual network before exporting a report.")
            return False
        if path is None:
            path, _ = QFileDialog.getSaveFileName(
                self, "Export Engineering Report", "engineering-report.pdf",
                "PDF (*.pdf);;Excel (*.xlsx);;Markdown (*.md);;JSON (*.json);;CSV (*.csv);;HTML (*.html)",
            )
            if not path:
                return False
        try:
            destination = export_engineering_report(self._engineering_result, path)
        except Exception as exc:
            logger.exception("Engineering report export failed")
            self.engineering_status.setText(f"Report export failed: {exc}")
            return False
        self.engineering_status.setText(f"Manual network report exported: {destination}")
        return True

    def to_project_data(self) -> dict:
        """Return engineering inputs and the current result snapshot for project save."""
        return {
            "input_json": self.engineering_input.toPlainText(),
            "result_snapshot": to_primitive(self._engineering_result) if self._engineering_result else None,
            "cart_result_snapshot": self._cart_result_snapshot,
            "complete_fan_result_snapshot": self._complete_fan_result_snapshot,
            "roughness_selection": {
                "material": (
                    None if self.roughness_material_combo.currentIndex() == 0
                    else self.roughness_material_combo.currentText()
                ),
                "condition": (
                    None if self.roughness_condition_combo.currentIndex() == 0
                    else self.roughness_condition_combo.currentText()
                ),
                "roughness_mm": self.roughness.value(),
            },
        }

    def restore_project_data(self, payload: dict | None) -> bool:
        """Restore inputs and recalculate rather than trusting cached output blindly."""
        if not payload:
            self.engineering_input.setPlainText(self._default_network_json())
            return True
        source = payload.get("input_json")
        if not isinstance(source, str):
            raise ValueError("Saved engineering input_json must be a string.")
        self.engineering_input.setPlainText(source)
        saved_complete_fan = payload.get("complete_fan_result_snapshot")
        if isinstance(saved_complete_fan, dict):
            self._complete_fan_result_snapshot = deepcopy(saved_complete_fan)
            self._complete_fan_result_snapshot["status"] = "HISTORICAL_UNVERIFIED"
            self.complete_fan_output.setPlainText(
                json.dumps(self._complete_fan_result_snapshot, indent=2, ensure_ascii=False)
            )
            self.complete_fan_status.setText(
                "Restored paired fan snapshot is historical/unverified. Recalculate against current P4 networks and relationships."
            )
        roughness_selection = payload.get("roughness_selection")
        if isinstance(roughness_selection, dict):
            roughness_mm = roughness_selection.get("roughness_mm", 0.09)
            if (
                not isinstance(roughness_mm, (int, float))
                or isinstance(roughness_mm, bool)
                or not math.isfinite(roughness_mm)
            ):
                raise ValueError("Saved roughness_mm must be a finite number.")
            self.roughness.setValue(float(roughness_mm))
            material = roughness_selection.get("material")
            condition = roughness_selection.get("condition")
            if material is None:
                self.roughness_material_combo.setCurrentIndex(0)
            else:
                if not isinstance(material, str) or not material.strip():
                    raise ValueError("Saved roughness material must be a non-empty string.")
                material_index = self.roughness_material_combo.findText(material)
                if material_index <= 0:
                    raise ValueError(
                        f"Saved roughness material {material!r} is not in the current catalog."
                    )
                self.roughness_material_combo.setCurrentIndex(material_index)
                if condition is not None:
                    if not isinstance(condition, str) or not condition.strip():
                        raise ValueError("Saved roughness condition must be a non-empty string.")
                    condition_index = self.roughness_condition_combo.findText(condition)
                    if condition_index <= 0:
                        raise ValueError(
                            f"Saved roughness condition {condition!r} is not in the current catalog."
                        )
                    self.roughness_condition_combo.setCurrentIndex(condition_index)
        cart_snapshot = payload.get("cart_result_snapshot")
        if isinstance(cart_snapshot, dict):
            self._cart_result_snapshot = dict(cart_snapshot)
            self._cart_result_snapshot["status"] = "HISTORICAL_UNVERIFIED"
            self._engineering_result = None
            self.engineering_output.setPlainText(
                json.dumps(self._cart_result_snapshot, indent=2, ensure_ascii=False))
            self.engineering_status.setText(
                f"Restored saved Cart network snapshot for "
                f"{cart_snapshot.get('system_name', 'unknown system')}; "
                "historical result shown, recalculate before relying on it.")
            self.export_engineering_button.setEnabled(False)
        expected = payload.get("result_snapshot")
        if expected is None:
            if not isinstance(cart_snapshot, dict):
                self._clear_engineering_result()
            return True
        if not self.calculate_connected_network(show_dialog=False):
            raise ValueError("Saved engineering network could not be recalculated.")
        if expected.get("input_fingerprint") != self._engineering_result.input_fingerprint:
            raise ValueError("Saved engineering result fingerprint does not match the recalculated inputs.")
        expected_schema = expected.get("result_fingerprint_schema", "hvac-duct-dx:engineering-result:v1")
        if (expected_schema == self._engineering_result.result_fingerprint_schema
                and expected.get("result_fingerprint") != self._engineering_result.result_fingerprint):
            raise ValueError("Saved engineering result fingerprint does not match recalculated outputs.")
        if expected_schema != self._engineering_result.result_fingerprint_schema:
            logger.info(
                "Recalculated legacy engineering snapshot using result schema %s",
                self._engineering_result.result_fingerprint_schema,
            )
        return True


def build_duct_design_page(parent: QWidget | None = None) -> DuctDesignTab:
    """Factory used by the main application's UI shell."""
    return DuctDesignTab(parent)
