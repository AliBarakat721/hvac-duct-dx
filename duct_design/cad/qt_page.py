"""Qt CAD workflow: import, explicit mapping, network construction and calculation."""
from __future__ import annotations

import json
import hashlib
import logging
import math
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from PySide6.QtCore import Signal
from hvac_icons import icons
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QListWidget,
    QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
    QWidget,
)

from ..engine import DuctDesignOptions
from ..orchestrator import (
    EngineeringCalculationResult, EngineeringWorkflowController,
    FanBoundaryInput, to_primitive,
)
from ..reporting import export_engineering_report
from .io import geometry_diagnostics, import_dxf, suggest_layer_mapping
from .mapping import build_network_from_cad
from .models import (
    CadNetworkMapping, CadTerminalMapping, EngineeringCategory, LayerMapping,
)
from .workflow import (
    AssignmentSource, AssignmentStatus, CadDiffuserAssignment,
    match_cad_rooms, merge_cad_assignments,
)
from integration.referential_integrity import validate_project_relationships
from integration.project_relationships import RelationshipStatus
from integration.project_room_service import ProjectRoomService
from integration.project_cad_export import ProjectCadExportRequest, ProjectCadExportSnapshot
from integration.project_cad_dxf import write_project_cad_dxf
from duct_design.routing import (
    RoutingOptions, apply_manual_route_edit, build_routed_cad_package,
    assess_routed_network_engineering, route_and_size_project,
    route_obstacles_from_snapshot, write_fitting_schedule_csv,
)
from duct_design.routing.cad_package import RoutedCadPackage
from duct_design.routing.qt_preview import RoutedDuctPreviewWidget
from integration.relationship_diagnostics import (
    DiagnosticCategory,
    category_for_code,
    diagnostic_detail_lines,
    summarize_report,
)

logger = logging.getLogger(__name__)
_TARGET_TO_METERS = {"feet": 0.3048, "inches": 0.0254, "millimeters": 0.001, "centimeters": 0.01, "meters": 1.0}


class RelationshipDiagnosticsPanel(QGroupBox):
    """Read-only presentation of one canonical relationship validation report."""

    HEADERS = ("Category", "Severity", "Code", "Relationship", "Entity", "Message")

    def __init__(self, parent=None):
        super().__init__("Project Relationship Health", parent)
        self._context = None
        self._report = None
        self._summary = None
        root = QVBoxLayout(self)
        self.state = QLabel("Not validated. Validation is read-only and never repairs relationships.")
        self.state.setWordWrap(True)
        root.addWidget(self.state)
        self.counts = QLabel()
        self.counts.setWordWrap(True)
        root.addWidget(self.counts)
        filters = QHBoxLayout()
        self.severity_filter = QComboBox()
        self.severity_filter.addItems(["All severities", "INFO", "WARNING", "ERROR"])
        self.category_filter = QComboBox()
        self.category_filter.addItem("All categories", "")
        for category in DiagnosticCategory:
            self.category_filter.addItem(category.value, category.value)
        self.refresh_button = QPushButton("Validate / Refresh")
        filters.addWidget(QLabel("Severity"))
        filters.addWidget(self.severity_filter)
        filters.addWidget(QLabel("Category"))
        filters.addWidget(self.category_filter)
        filters.addStretch()
        filters.addWidget(self.refresh_button)
        root.addLayout(filters)
        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setMinimumHeight(170)
        root.addWidget(self.table)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setPlaceholderText("Select a diagnostic to inspect its canonical IDs and remediation.")
        self.details.setMaximumHeight(120)
        root.addWidget(self.details)
        self.refresh_button.clicked.connect(self.validate_now)
        self.severity_filter.currentTextChanged.connect(self._render_rows)
        self.category_filter.currentTextChanged.connect(self._render_rows)
        self.table.itemSelectionChanged.connect(self._render_details)

    def set_context(self, context: dict, *, project_token: str | None) -> None:
        """Replace validation inputs and clear results when the project changes."""
        token = (project_token, id(context.get("relationships")))
        self._context = (token, context)
        self._report = None
        self._summary = None
        self.table.setRowCount(0)
        self.details.clear()
        self.counts.setText("")
        self.state.setText("Project context changed. Select Validate / Refresh to inspect current relationships.")
        self.state.setStyleSheet("")

    def validate_now(self):
        if self._context is None:
            self.state.setText("Validation unavailable: no active project context.")
            return None
        try:
            report = validate_project_relationships(**self._context[1])
        except Exception as exc:  # validator failures must never look clean
            self._report = None
            self._summary = None
            self.table.setRowCount(0)
            self.counts.setText("")
            self.details.clear()
            self.state.setText(f"Validation failed: {exc}")
            self.state.setStyleSheet("color: #fbbf24;")
            return None
        self._report = report
        self._summary = summarize_report(report)
        self.state.setStyleSheet("color: #34d399;" if report.is_valid else "color: #fbbf24;")
        self.state.setText(
            "Validation succeeded: no integrity diagnostics."
            if report.is_valid else
            f"Validation succeeded with {len(report.diagnostics)} diagnostic(s); review required."
        )
        self.counts.setText(
            f"Total: {self._summary.total} | "
            + " | ".join(f"{key}: {value}" for key, value in self._summary.by_severity.items())
            + "\nRelationship status: "
            + " | ".join(
                f"{status.value}: {sum(item.status is status for item in self._context[1]['relationships'].relationships)}"
                for status in RelationshipStatus
            )
            + "\nBy category: "
            + (" | ".join(f"{key}: {value}" for key, value in self._summary.by_category.items()) or "none")
        )
        self._render_rows()
        return report

    def _visible_diagnostics(self):
        if self._summary is None:
            return ()
        severity = self.severity_filter.currentText()
        category = self.category_filter.currentData()
        return tuple(
            item for item in self._summary.diagnostics
            if (severity == "All severities" or item.severity.value == severity)
            and (not category or category_for_code(item.code).value == category)
        )

    def _render_rows(self):
        rows = self._visible_diagnostics()
        self.table.setRowCount(len(rows))
        for row, item in enumerate(rows):
            values = (
                category_for_code(item.code).value,
                item.severity.value,
                item.code,
                item.relationship_id or "—",
                item.entity_id or "—",
                item.message,
            )
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(str(value)))
        self.table.resizeColumnsToContents()
        self._render_details()

    def _render_details(self):
        row = self.table.currentRow()
        rows = self._visible_diagnostics()
        if 0 <= row < len(rows):
            self.details.setPlainText("\n".join(diagnostic_detail_lines(rows[row])))
        else:
            self.details.clear()


def _entity_signature(entity: dict) -> str:
    """Stable signature of source geometry relevant to CAD assignments."""
    payload = {
        "kind": entity["kind"], "layer": entity["layer"],
        "closed": bool(entity["closed"]), "geometry": entity["geometry"],
        "text": entity.get("text"), "block_name": entity.get("block_name"),
    }
    return hashlib.sha256(json.dumps(
        payload, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")).hexdigest()


def _merge_terminal_assignments(
    previous_rows: list[dict],
    generated_rows: list[dict],
    live_signatures: dict[str, str],
    previous_signatures: dict[str, str],
) -> tuple[list[dict], list[str]]:
    """Use the typed CAD workflow contract while preserving UI-specific fields."""
    old_by_handle = {
        str(row["handle"]): dict(row)
        for row in previous_rows
        if isinstance(row, dict) and row.get("handle") is not None
    }
    new_by_handle = {
        str(row["handle"]): dict(row)
        for row in generated_rows
        if isinstance(row, dict) and row.get("handle") is not None
    }

    def typed(row: dict, *, generated: bool) -> CadDiffuserAssignment:
        handle = str(row["handle"])
        source_value = row.get(
            "assignment_source", "automatic" if generated else "manual",
        )
        try:
            source = AssignmentSource(source_value)
        except (TypeError, ValueError):
            source = AssignmentSource.MANUAL
        try:
            status = AssignmentStatus(row.get("assignment_status", "resolved"))
        except (TypeError, ValueError):
            status = AssignmentStatus.RESOLVED
        coordinate = row.get("node_coordinate") or (0.0, 0.0)
        if not isinstance(coordinate, (list, tuple)) or len(coordinate) not in {2, 3}:
            coordinate = (0.0, 0.0)
        position = tuple(float(value) for value in coordinate)
        airflow = row.get("airflow_cfm")
        orientation = row.get("orientation_deg")
        return CadDiffuserAssignment(
            diffuser_id=str(row.get("terminal_id") or handle),
            entity_handle=handle,
            equipment_id=row.get("equipment_id"),
            room_id=row.get("room_id"),
            airflow_cfm=float(airflow) if airflow is not None else None,
            position=position,
            orientation_deg=float(orientation) if orientation is not None else None,
            neck_size=row.get("neck_size"),
            assignment_source=source,
            assignment_status=status,
            geometry_signature=(
                live_signatures.get(handle) if generated
                else previous_signatures.get(handle)
            ),
        )

    previous = [typed(row, generated=False) for row in old_by_handle.values()]
    automatic = [typed(row, generated=True) for row in new_by_handle.values()]
    auto_rows, manual_rows, diagnostics = merge_cad_assignments(
        previous, automatic, live_signatures,
    )
    merged: list[dict] = []
    for assignment in (*manual_rows, *auto_rows):
        source_rows = (
            old_by_handle
            if assignment.assignment_source is AssignmentSource.MANUAL
            else new_by_handle
        )
        row = dict(source_rows.get(assignment.entity_handle, {}))
        row["assignment_source"] = assignment.assignment_source.value
        row["assignment_status"] = assignment.assignment_status.value
        if assignment.geometry_signature:
            row["geometry_signature"] = assignment.geometry_signature
        merged.append(row)
    return merged, list(diagnostics)


def _merge_manual_assignments(previous: dict, template: dict,
                              entity_lines: list[dict]) -> tuple[dict, list[str]]:
    """Retain manual decisions; regenerate only auto suggestions for live entities.

    Legacy mapping rows without provenance are considered manual because they
    may contain user-authored decisions from a previous application version.
    Missing manual handles remain represented and block calculation rather
    than silently moving the assignment to a newly suggested entity.
    """
    current = {item["handle"]: _entity_signature(item) for item in entity_lines}
    previous_signatures = previous.get("entity_signatures", {})
    diagnostics: list[str] = []
    merged = dict(template)

    for key in ("network_id", "network_type", "source_or_sink_coordinate", "tolerance"):
        if key in previous:
            merged[key] = previous[key]

    # A user-edited category remains authoritative; default suggestions are
    # regenerated from the imported layers on every import.
    auto_layers = dict(template.get("layer_categories", {}))
    old_layers = previous.get("layer_categories", {})
    old_sources = previous.get("layer_assignment_sources", {})
    if isinstance(old_layers, dict):
        for layer, category in old_layers.items():
            if layer not in auto_layers:
                continue
            if old_sources.get(layer, "manual") == "manual":
                auto_layers[layer] = category
    merged["layer_categories"] = auto_layers
    merged["layer_assignment_sources"] = {
        layer: ("manual" if old_sources.get(layer) == "manual" else "automatic")
        for layer in auto_layers
    }

    live_handles = set(current)
    diagnostics_for_entities = []
    for handle, old_signature in previous_signatures.items():
        if handle not in live_handles:
            diagnostics_for_entities.append(
                f"Previously imported DXF entity {handle} is missing; manual assignments may be unresolved.")
        elif old_signature != current[handle]:
            diagnostics_for_entities.append(
                f"DXF entity {handle} geometry or identity changed; review manual assignments before recalculation.")
    diagnostics.extend(diagnostics_for_entities)

    old_segments = previous.get("segment_handles")
    if isinstance(old_segments, list):
        old_segment_sources = previous.get("segment_assignment_sources", {})
        automatic_segments = list(template.get("segment_handles", []))
        manual_segments = []
        for handle in old_segments:
            source = old_segment_sources.get(str(handle), "manual")
            if source == "manual":
                if str(handle) not in live_handles:
                    diagnostics.append(f"Manual duct segment handle {handle} is missing; assignment unresolved.")
                manual_segments.append(str(handle))
                if str(handle) in automatic_segments:
                    automatic_segments.remove(str(handle))
            elif str(handle) in live_handles and str(handle) in automatic_segments:
                # It is already present as the fresh automatic candidate.
                pass
        merged["segment_handles"] = manual_segments + automatic_segments
        merged["segment_assignment_sources"] = {
            **{handle: "manual" for handle in manual_segments},
            **{handle: "automatic" for handle in automatic_segments},
        }

    for key in ("terminal_mappings", "rooms"):
        generated = list(template.get(key, []))
        old_rows = previous.get(key, [])
        if key == "terminal_mappings":
            retained, typed_diagnostics = _merge_terminal_assignments(
                old_rows if isinstance(old_rows, list) else [],
                generated,
                current,
                previous_signatures if isinstance(previous_signatures, dict) else {},
            )
            diagnostics.extend(typed_diagnostics)
            merged[key] = retained
            continue
        retained: list[dict] = []
        if isinstance(old_rows, list):
            for old in old_rows:
                if not isinstance(old, dict) or "handle" not in old:
                    continue
                source = old.get("assignment_source", "manual")
                handle = str(old["handle"])
                if source == "manual":
                    item = dict(old)
                    item["assignment_source"] = "manual"
                    if handle not in live_handles:
                        item["assignment_status"] = "unresolved_missing_entity"
                        diagnostics.append(
                            f"Manual {key} assignment {old.get('room_id', old.get('terminal_id', handle))} references missing entity {handle}.")
                    elif (previous_signatures.get(handle) not in (None, current[handle])
                          or old.get("assignment_status") == "review_geometry_changed"):
                        item["assignment_status"] = "review_geometry_changed"
                    else:
                        item["assignment_status"] = "resolved"
                    retained.append(item)
                elif source == "automatic" and handle in live_handles:
                    # Keep auto assignments only when the source geometry did
                    # not change; otherwise the new candidate replaces them.
                    if previous_signatures.get(handle) == current[handle]:
                        retained.append(dict(old))
            retained_handles = {str(row["handle"]) for row in retained}
            retained.extend(row for row in generated
                            if str(row.get("handle")) not in retained_handles)
        else:
            retained = generated
        for row in retained:
            row.setdefault("assignment_source", "automatic")
            row.setdefault("assignment_status", "resolved")
        merged[key] = retained

    merged["entity_signatures"] = current
    merged["mapping_diagnostics"] = list(dict.fromkeys(diagnostics))
    return merged, diagnostics


class CadIntegrationPage(QWidget):
    """CAD assignment UI; all network mappings require explicit user review."""

    project_changed = Signal()
    network_calculated = Signal(object, object, object)
    p6_fitting_package_apply_requested = Signal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cad = None
        self._source_path: str | None = None
        self._room_assignments: dict[str, dict] = {}
        self._network = None
        self._engineering_result: EngineeringCalculationResult | None = None
        self._controller = EngineeringWorkflowController()
        self._automatic_assignment_defaults: dict = {}
        self._project_room_service: ProjectRoomService | None = None
        self._system_id_provider = None
        self._p6_snapshot: ProjectCadExportSnapshot | None = None
        self._p6_snapshot_provider = None
        self._p6_fan_boundary_density_provider = None
        self._p6_p4_ready_network_ids: set[str] = set()
        self._p6_package: RoutedCadPackage | None = None
        self._p6_dimension_overrides = {}
        self._p6_routing_result = None
        self._p6_dimension_overrides = {}
        self._p6_obstacles = ()
        self._p6_options = RoutingOptions()

        layout = QVBoxLayout(self)
        title = QLabel("CAD Geometry → Engineering Network")
        title.setObjectName("pageTitle")
        layout.addWidget(title)
        note = QLabel(
            "Import a DXF, confirm physical units, review the entity mapping JSON, "
            "and explicitly assign rooms and terminal flows before building the network. "
            "Closed non-rectangular room polylines are validated as polygons."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.unit_combo = QComboBox()
        self.unit_combo.addItem("Confirm/choose drawing units…", "")
        for unit in ("inches", "feet", "millimeters", "centimeters", "meters"):
            self.unit_combo.addItem(unit, unit)
        layout.addWidget(self.unit_combo)
        self.import_button = QPushButton("Import DXF")
        icons.set_button(self.import_button, "import", role="default")
        # ``clicked`` emits ``checked: bool``; discard it so it can never be
        # mistaken for the optional ``path`` argument.
        self.import_button.clicked.connect(lambda checked=False: self.import_file())
        layout.addWidget(self.import_button)
        self.status = QLabel("No DXF loaded")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.p4_status = QLabel("P4 integration not run")
        self.p4_status.setWordWrap(True)
        self.p4_status.setObjectName("cadP4IntegrationStatus")
        layout.addWidget(self.p4_status)
        entities_group = QGroupBox("Imported entity handles, layers, and geometry")
        entities_layout = QVBoxLayout(entities_group)
        self.layers = QListWidget()
        self.layers.setMinimumHeight(100)
        entities_layout.addWidget(self.layers)
        layout.addWidget(entities_group)
        self.mapping_json = QPlainTextEdit()
        self.mapping_json.setObjectName("cadMappingInput")
        self.mapping_json.setPlaceholderText("Import a DXF to populate candidate handles; review and edit the mapping JSON.")
        self.mapping_json.setMinimumHeight(230)
        layout.addWidget(self.mapping_json, 1)
        self.build_button = QPushButton("Build and calculate mapped network")
        icons.set_button(self.build_button, "calculate", role="on_primary")
        self.build_button.setObjectName("success")
        self.build_button.clicked.connect(self.build_and_calculate)
        layout.addWidget(self.build_button)
        self.export_button = QPushButton("Export CAD-derived engineering report")
        icons.set_button(self.export_button, "export", role="default")
        self._set_export_available(
            False, "Import a DXF, resolve the mapping, and build a valid network before exporting."
        )
        # ``clicked`` emits ``checked: bool``; discard it so it can never be
        # mistaken for the optional ``path`` argument.
        self.export_button.clicked.connect(lambda checked=False: self.export_report())
        layout.addWidget(self.export_button)
        self.results = QPlainTextEdit()
        self.results.setObjectName("cadEngineeringResults")
        self.results.setReadOnly(True)
        self.results.setMaximumHeight(230)
        layout.addWidget(self.results)
        self.relationship_diagnostics = RelationshipDiagnosticsPanel(self)
        layout.addWidget(self.relationship_diagnostics)

        p6_group = QGroupBox("P6 — Automatic Spatial Duct Routing")
        p6_layout = QVBoxLayout(p6_group)
        p6_note = QLabel(
            "Generate 2D supply/return routes from a current project export snapshot. "
            "Obstacle layers must be explicitly classified; generated width envelopes and "
            "fitting schedules are preliminary, not fabrication-ready."
        )
        p6_note.setWordWrap(True)
        p6_layout.addWidget(p6_note)
        self.p6_obstacle_layers = QPlainTextEdit()
        self.p6_obstacle_layers.setPlaceholderText(
            "Approved obstacle layers, comma-separated (example: A-WALL, S-BEAM)"
        )
        self.p6_obstacle_layers.setMaximumHeight(55)
        p6_layout.addWidget(self.p6_obstacle_layers)
        p6_actions = QHBoxLayout()
        self.p6_route_button = QPushButton("Generate supply / return routes")
        self.p6_route_button.setEnabled(False)
        self.p6_route_button.clicked.connect(
            lambda checked=False: self.generate_spatial_routes()
        )
        self.p6_export_button = QPushButton("Export routed duct DXF")
        self.p6_export_button.setEnabled(False)
        self.p6_export_button.clicked.connect(
            lambda checked=False: self.export_spatial_routes()
        )
        self.p6_schedule_button = QPushButton("Export fitting schedule CSV")
        self.p6_schedule_button.setEnabled(False)
        self.p6_schedule_button.clicked.connect(
            lambda checked=False: self.export_fitting_schedule()
        )
        self.p6_ashrae_button = QPushButton("Review / resolve ASHRAE fittings")
        self.p6_ashrae_button.setEnabled(False)
        self.p6_ashrae_button.clicked.connect(
            lambda checked=False: self.review_ashrae_fittings()
        )
        p6_actions.addWidget(self.p6_route_button)
        p6_actions.addWidget(self.p6_export_button)
        p6_actions.addWidget(self.p6_schedule_button)
        p6_actions.addWidget(self.p6_ashrae_button)
        p6_layout.addLayout(p6_actions)
        p6_apply_actions = QHBoxLayout()
        p6_apply_actions.addWidget(QLabel("Apply complete fitting set to P4 network"))
        self.p6_apply_network_combo = QComboBox()
        self.p6_apply_network_combo.setEnabled(False)
        self.p6_apply_network_combo.currentIndexChanged.connect(
            self._update_p6_apply_availability
        )
        p6_apply_actions.addWidget(self.p6_apply_network_combo, 1)
        self.p6_apply_fittings_button = QPushButton("Apply fitting losses to P4")
        self.p6_apply_fittings_button.setEnabled(False)
        self.p6_apply_fittings_button.clicked.connect(
            lambda checked=False: self.apply_p6_fittings_to_p4()
        )
        p6_apply_actions.addWidget(self.p6_apply_fittings_button)
        p6_layout.addLayout(p6_apply_actions)
        p6_edit_layout = QVBoxLayout()
        p6_edit_label = QLabel(
            "Manual waypoint edit (metres): select a segment, edit its XY point list, "
            "then apply. Verified endpoints cannot be moved; obstacle and duct-width clearances are rechecked."
        )
        p6_edit_label.setWordWrap(True)
        p6_edit_layout.addWidget(p6_edit_label)
        self.p6_segment_selector = QComboBox()
        self.p6_segment_selector.setEnabled(False)
        self.p6_segment_selector.currentIndexChanged.connect(
            self._load_selected_p6_route_edit
        )
        p6_edit_layout.addWidget(self.p6_segment_selector)
        self.p6_waypoints = QPlainTextEdit()
        self.p6_waypoints.setPlaceholderText('[[x0, y0], [x1, y1], ...]  # metres')
        self.p6_waypoints.setMaximumHeight(90)
        self.p6_waypoints.setEnabled(False)
        p6_edit_layout.addWidget(self.p6_waypoints)
        self.p6_apply_edit_button = QPushButton("Apply validated waypoint edit")
        self.p6_apply_edit_button.setEnabled(False)
        self.p6_apply_edit_button.clicked.connect(
            lambda checked=False: self.apply_selected_p6_route_edit()
        )
        p6_edit_layout.addWidget(self.p6_apply_edit_button)
        p6_layout.addLayout(p6_edit_layout)
        self.p6_status = QLabel(
            "P6 routing unavailable until the application supplies a current project export snapshot."
        )
        self.p6_status.setWordWrap(True)
        p6_layout.addWidget(self.p6_status)
        self.p6_preview = RoutedDuctPreviewWidget(self)
        p6_layout.addWidget(self.p6_preview)
        layout.addWidget(p6_group)
        self.mapping_json.textChanged.connect(self._mapping_changed)

    def set_relationship_diagnostics_context(
        self, context: dict, *, project_token: str | None,
    ) -> None:
        """Provide canonical project inputs without creating a UI-owned model."""
        self.relationship_diagnostics.set_context(context, project_token=project_token)

    def set_canonical_room_context(
        self, service: ProjectRoomService, *, system_id_provider,
    ) -> None:
        """Bind CAD imports to the application's canonical room registry.

        The page remains usable as a standalone CAD/network editor when no
        context is supplied.  In the application, ``Build`` is the explicit
        user confirmation boundary: validated room rows are synchronized
        before the network is calculated.
        """
        if not isinstance(service, ProjectRoomService):
            raise TypeError("service must be a ProjectRoomService.")
        if not callable(system_id_provider):
            raise TypeError("system_id_provider must be callable.")
        self._project_room_service = service
        self._system_id_provider = system_id_provider

    def _canonical_room_identity(self, source_room_id: str, drawing_id: str) -> str:
        """Return a stable canonical ID, reusing an existing CAD mapping."""
        service = self._project_room_service
        if service is not None:
            for room in service.list_all_rooms():
                cad = (service.relationship(room.project_room_id)
                        .get("source_mappings", {}).get("cad") or {})
                if (str(cad.get("source_id", "")) == source_room_id
                        and str(cad.get("source_drawing", "")) == drawing_id):
                    return room.project_room_id
        project_key = service.project_key if service is not None else None
        seed = "|".join((str(project_key or "unsaved"), drawing_id, source_room_id))
        return uuid5(NAMESPACE_URL, f"hvac-duct-dx:cad-room:{seed}").hex

    def _cad_identity(self):
        """Build a reproducible drawing/session identity from the imported file."""
        if self._cad is None or not self._cad.path:
            raise ValueError("CAD source path is unavailable.")
        from integration.cad_relationship_adapters import CadDrawingIdentity

        source = Path(self._cad.path).resolve()
        try:
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
        except OSError as exc:
            raise ValueError(f"CAD source cannot be fingerprinted: {exc}") from exc
        path_key = hashlib.sha256(str(source).encode("utf-8")).hexdigest()
        return CadDrawingIdentity(
            drawing_id=f"path:{path_key[:24]}",
            session_id=f"session:{path_key[:24]}",
            revision=f"sha256:{digest}",
            import_fingerprint=digest,
        )

    def _synchronize_canonical_rooms(self, raw: dict, assignments: dict) -> dict[str, str]:
        """Synchronize every validated CAD room and return source-ID aliases."""
        service = self._project_room_service
        if service is None:
            return {}
        rows = raw.get("rooms", [])
        if not isinstance(rows, list):
            raise ValueError("CAD rooms must be a list.")
        # CAD network-only drawings are valid and do not have a room source to
        # synchronize.  Keep those legacy/imported network workflows intact.
        if not rows:
            return {}
        system_id = str(self._system_id_provider() or "").strip()
        if not system_id:
            raise ValueError("Select a system before synchronizing CAD rooms.")
        identity = self._cad_identity()
        from integration.cad_room_synchronization import (
            CadRoomMapping, CadRoomSynchronization, ceiling_height_from_cad_row,
            synchronize_cad_rooms,
        )

        assignment_by_source = {
            str(value.get("source_room_id", value.get("cad_room_id", key))): value
            for key, value in assignments.items()
            if isinstance(value, dict)
        }
        mappings = []
        aliases: dict[str, str] = {}
        normalized_rows: list[dict] = []
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("Each CAD room row must be an object.")
            source_id = str(row.get("cad_room_id") or row.get("room_id") or "").strip()
            if not source_id:
                raise ValueError("Each CAD room requires a stable source room ID.")
            assignment = assignment_by_source.get(source_id)
            if assignment is None:
                raise ValueError(f"CAD room {source_id!r} has no validated geometry.")
            canonical_id = str(
                row.get("canonical_room_id")
                or self._canonical_room_identity(source_id, identity.drawing_id)
            ).strip()
            if not canonical_id:
                raise ValueError(f"CAD room {source_id!r} has an empty canonical ID.")
            aliases[source_id] = canonical_id
            aliases[str(row.get("room_id") or source_id)] = canonical_id
            name = str(row.get("name") or f"CAD Room {source_id}").strip()
            ceiling_height_m = ceiling_height_from_cad_row(row)
            normalized = dict(row)
            normalized.update({
                "cad_room_id": source_id,
                "canonical_room_id": canonical_id,
                "room_id": canonical_id,
                "name": name,
                "height_m": ceiling_height_m,
                "ceiling_height_status": "missing" if ceiling_height_m is None else "source_provided",
                "missing_engineering_fields": (
                    ["ceiling_height_m"] if ceiling_height_m is None else []
                ),
            })
            normalized_rows.append(normalized)
            mappings.append(CadRoomMapping(
                source_room_id=source_id,
                project_room_id=canonical_id,
                name=name,
                exterior_polygon_m=tuple(tuple(point[:2]) for point in assignment["vertices"]),
                source_entity_handles=(str(row["handle"]),),
                source_identifiers={"cad_room_handle": str(row["handle"])},
                source_layers=(),
                ceiling_height_m=ceiling_height_m,
                metadata={
                    "cad_room_area_m2": assignment.get("area_m2"),
                    "ceiling_height_status": "missing" if ceiling_height_m is None else "source_provided",
                    "missing_engineering_fields": ["ceiling_height_m"] if ceiling_height_m is None else [],
                },
            ))
        result = synchronize_cad_rooms(
            CadRoomSynchronization(
                identity=identity,
                cad_import=self._cad,
                system_id=system_id,
                mappings=tuple(mappings),
                project_key=service.project_key,
            ),
            service,
            actor="cad-ui",
            reason="CAD network build confirmed canonical room synchronization",
        )
        if set(result.synchronized_room_ids) != {item.project_room_id for item in mappings}:
            raise ValueError("CAD room synchronization did not return every mapped canonical room.")
        raw["rooms"] = normalized_rows
        raw["cad_identity"] = {
            "drawing_id": identity.drawing_id,
            "session_id": identity.session_id,
            "revision": identity.revision,
            "import_fingerprint": identity.import_fingerprint,
        }
        return aliases

    def refresh_relationship_diagnostics(self):
        """Run one explicit, read-only validation snapshot."""
        return self.relationship_diagnostics.validate_now()

    def import_file(self, path: str | None = None) -> None:
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Import DXF", "", "DXF Files (*.dxf)")
        if not path:
            return
        selected_units = self.unit_combo.currentData()
        previous_cad = self._cad
        had_result = self._engineering_result is not None
        try:
            # When target units have not been confirmed, import to a neutral
            # display convention but block engineering conversion below.
            target_units = selected_units or "inches"
            imported_cad = import_dxf(Path(path), target_units=target_units)
            source_changed = previous_cad != imported_cad
            self._cad = imported_cad
            self._source_path = imported_cad.path
            if had_result and source_changed:
                self._invalidate_engineering_result()
            diagnostics = geometry_diagnostics(self._cad)
            self.layers.clear()
            suggested = suggest_layer_mapping(self._cad.layers)
            entity_lines = []
            for entity in self._cad.entities:
                category = suggested.category_for(entity.layer)
                record = {
                    "handle": entity.handle, "kind": entity.kind.value,
                    "layer": entity.layer, "category_suggestion": category.value if category else None,
                    "closed": entity.closed, "geometry": [list(point) for point in entity.geometry],
                    "text": entity.text, "block_name": entity.block_name,
                }
                entity_lines.append(record)
                self.layers.addItem(
                    f"{entity.handle} | {entity.kind.value} | {entity.layer} | "
                    f"closed={entity.closed} | points={len(entity.geometry)} | "
                    f"suggested={category.value if category else 'unassigned'}"
                )
            self.layers.addItems([f"Layer: {name}" for name in self._cad.layers])
            errors = sum(item.severity == "ERROR" for item in diagnostics)
            source_note = (f"Source units: {self._cad.units}; target units: {self._cad.target_units}. "
                           if self._cad.units != "unitless" else
                           "DXF source units are unitless; select/confirm target units before mapping. ")
            self.status.setText(f"Imported DXF {self._cad.version}: {len(self._cad.entities)} entities; {errors} geometry errors. {source_note}")
            self._set_mapping_template(entity_lines, suggested)
            if had_result and source_changed:
                self.status.setText(
                    "CAD source revision changed; prior calculation and report were invalidated. "
                    + self.status.text()
                )
            self.project_changed.emit()
        except (OSError, ValueError, RuntimeError) as exc:
            self._cad = None
            self._source_path = None
            self._invalidate_engineering_result()
            self.status.setText(
                f"Import failed; prior calculation and report were invalidated: {exc}")
            self.project_changed.emit()

    def set_p4_integration_status(self, success: bool | None, message: str) -> None:
        """Display the application-owned P4 handoff result separately from CAD calculation."""
        self.p4_status.setText(str(message))
        if success is True:
            self.p4_status.setStyleSheet("color: #34d399;")
        elif success is False:
            self.p4_status.setStyleSheet("color: #f87171;")
        else:
            self.p4_status.setStyleSheet("color: #fbbf24;")

    def _set_export_available(self, available: bool, reason: str | None = None) -> None:
        self.export_button.setEnabled(available)
        self.export_button.setToolTip(
            "Export the current CAD-derived engineering report."
            if available else (reason or "Rebuild a current mapped network before exporting.")
        )

    def _invalidate_engineering_result(self) -> None:
        self._network = None
        self._engineering_result = None
        self.results.clear()
        self._set_export_available(
            False, "The CAD result is unavailable or stale. Re-import or rebuild the mapped network before exporting."
        )

    def _set_mapping_template(self, entity_lines: list[dict], suggested: LayerMapping) -> None:
        """Refresh CAD suggestions without discarding surviving manual mappings."""
        duct_handles = []
        terminal_candidates = []
        room_candidates = []
        for entity in entity_lines:
            category = entity["category_suggestion"]
            if category in {EngineeringCategory.SUPPLY_DUCT.value, EngineeringCategory.RETURN_DUCT.value,
                            EngineeringCategory.DUCT_CENTERLINE.value}:
                duct_handles.append(entity["handle"])
            elif category in {EngineeringCategory.DIFFUSER.value, EngineeringCategory.GRILLE.value} and entity["geometry"]:
                point = entity["geometry"][0]
                terminal_candidates.append({
                    "handle": entity["handle"], "terminal_id": f"T{len(terminal_candidates)+1}",
                    # Airflow is intentionally unresolved until the selected
                    # Indoor Unit allocation or an explicit user value is
                    # supplied.  A room load or arbitrary default must not be
                    # presented as a diffuser design flow.
                    "airflow_cfm": None, "node_coordinate": list(point[:2]),
                    "category": category, "room_id": None,
                    "assignment_source": "automatic", "assignment_status": "resolved",
                })
            if entity["closed"] and entity["kind"] in {"LWPOLYLINE", "POLYLINE"}:
                room_candidates.append({
                    "handle": entity["handle"], "room_id": f"ROOM-{len(room_candidates)+1}",
                    "cad_room_id": f"ROOM-{len(room_candidates)+1}",
                    "canonical_room_id": None,
                    "name": f"CAD Room {len(room_candidates)+1}",
                    "height_m": 3.0, "assignment_source": "automatic",
                    "assignment_status": "resolved",
                })
        categories = {layer: category.value for layer, category in suggested.layer_to_category.items()}
        template = {
            "network_id": "CAD-NETWORK-1", "network_type": "SUPPLY",
            "layer_categories": categories, "segment_handles": duct_handles,
            "segment_assignment_sources": {handle: "automatic" for handle in duct_handles},
            "layer_assignment_sources": {layer: "automatic" for layer in categories},
            "source_or_sink_coordinate": None, "terminal_mappings": terminal_candidates,
            "rooms": room_candidates, "tolerance": 0.001,
        }
        self._automatic_assignment_defaults = {
            "layer_categories": dict(categories),
            "segment_handles": list(duct_handles),
            "terminal_mappings": list(terminal_candidates),
            "rooms": list(room_candidates),
        }
        try:
            previous = json.loads(self.mapping_json.toPlainText())
        except (json.JSONDecodeError, TypeError):
            previous = {}
        diagnostics = []
        if isinstance(previous, dict):
            template, diagnostics = _merge_manual_assignments(
                previous, template, entity_lines,
            )
        if diagnostics:
            self.status.setText("CAD re-import requires assignment review: " + " ".join(diagnostics))
        self.mapping_json.blockSignals(True)
        self.mapping_json.setPlainText(json.dumps(template, indent=2))
        self.mapping_json.blockSignals(False)

    def _mapping_changed(self) -> None:
        try:
            raw = json.loads(self.mapping_json.toPlainText())
            if isinstance(raw, dict):
                self._promote_edited_assignments(raw)
                self.mapping_json.blockSignals(True)
                self.mapping_json.setPlainText(json.dumps(raw, indent=2))
                self.mapping_json.blockSignals(False)
        except (json.JSONDecodeError, TypeError):
            pass
        self._network = None
        self._engineering_result = None
        self.results.clear()
        self._set_export_available(
            False, "The CAD result is unavailable or stale. Re-import or rebuild the mapped network before exporting."
        )
        if hasattr(self, "status") and self._cad is not None:
            self.status.setText("Mapping inputs changed; prior CAD-derived result invalidated.")
        if hasattr(self, "p4_status"):
            self.set_p4_integration_status(
                None,
                "P4 integration not current: CAD mapping inputs changed; rebuild and integrate again.",
            )
        self.project_changed.emit()

    def _promote_edited_assignments(self, raw: dict) -> None:
        """A changed generated suggestion becomes manual before any re-import."""
        defaults = self._automatic_assignment_defaults
        default_categories = defaults.get("layer_categories", {})
        for layer, category in raw.get("layer_categories", {}).items():
            if category != default_categories.get(layer):
                raw.setdefault("layer_assignment_sources", {})[layer] = "manual"
            else:
                raw.setdefault("layer_assignment_sources", {}).setdefault(layer, "automatic")
        automatic_handles = set(map(str, defaults.get("segment_handles", [])))
        sources = raw.setdefault("segment_assignment_sources", {})
        for handle in raw.get("segment_handles", []):
            handle = str(handle)
            if handle not in automatic_handles:
                sources[handle] = "manual"
            else:
                sources.setdefault(handle, "automatic")
        for key in ("terminal_mappings", "rooms"):
            defaults_by_handle = {
                str(row["handle"]): row for row in defaults.get(key, [])
                if isinstance(row, dict) and "handle" in row
            }
            for row in raw.get(key, []):
                if not isinstance(row, dict) or "handle" not in row:
                    continue
                default = defaults_by_handle.get(str(row["handle"]))
                fields = set(row) - {"assignment_source", "assignment_status"}
                if default is None or any(row.get(field) != default.get(field) for field in fields):
                    row["assignment_source"] = "manual"
                    row["assignment_status"] = "resolved"
                else:
                    row.setdefault("assignment_source", "automatic")
                    row.setdefault("assignment_status", "resolved")

    @staticmethod
    def _fingerprint_context(raw: dict, units: str) -> dict:
        """Select calculation-relevant CAD/equipment context, excluding paths/UI state."""
        mapped_handles = set(map(str, raw.get("segment_handles", [])))
        mapped_handles.update(
            str(row.get("handle"))
            for key in ("terminal_mappings", "rooms")
            for row in raw.get(key, []) if isinstance(row, dict)
        )
        signatures = raw.get("entity_signatures", {})
        entity_signatures = {
            handle: signatures[handle]
            for handle in sorted(mapped_handles) if handle in signatures
        }
        return {
            "cad_assignments": {
                "network_id": raw.get("network_id"),
                "network_type": raw.get("network_type"),
                "layer_categories": raw.get("layer_categories", {}),
                "segment_handles": raw.get("segment_handles", []),
                "segment_assignment_sources": raw.get("segment_assignment_sources", {}),
                "terminal_mappings": raw.get("terminal_mappings", []),
                "rooms": raw.get("rooms", []),
                "entity_signatures": entity_signatures,
            },
            "units": {"cad_target_units": units},
            "equipment_diffuser": raw.get("equipment_diffuser", {}),
            "related_networks": raw.get("related_networks", []),
            "calculation_assumptions": raw.get("calculation_assumptions", {}),
        }

    def _build_room_assignments(
        self,
        raw_rooms: list[dict],
        engineering_rooms: list[dict] | None = None,
        manual_matches: dict[str, str] | None = None,
    ) -> dict[str, dict]:
        if self._cad is None:
            raise ValueError("Import a DXF before mapping.")
        try:
            from room_geometry import RoomGeometry
        except ImportError as exc:
            raise RuntimeError("Room geometry validation is unavailable.") from exc
        by_handle = {entity.handle: entity for entity in self._cad.entities}
        scale = _TARGET_TO_METERS[self._cad.target_units]
        assignments = {}
        resolved_room_ids: dict[str, str] = {}
        if engineering_rooms is not None:
            if not isinstance(engineering_rooms, list) or not all(
                isinstance(row, dict) for row in engineering_rooms
            ):
                raise ValueError("engineering_rooms must be a list of room identity objects.")
            matches = match_cad_rooms(
                [{"room_id": str(item["room_id"])} for item in raw_rooms],
                engineering_rooms,
                manual_matches=manual_matches,
            )
            for match in matches:
                if match.engineering_room_id is None:
                    candidates = ", ".join(match.candidates) or "none"
                    raise ValueError(
                        f"CAD room {match.cad_room_id} has {match.status.value} "
                        f"engineering-room match (candidates: {candidates}); "
                        "provide an explicit manual_room_matches entry."
                    )
                resolved_room_ids[match.cad_room_id] = match.engineering_room_id
        for item in raw_rooms:
            handle = str(item["handle"])
            cad_room_id = str(item.get("cad_room_id") or item["room_id"])
            room_id = resolved_room_ids.get(
                cad_room_id,
                str(item.get("canonical_room_id") or item.get("room_id") or cad_room_id),
            )
            entity = by_handle.get(handle)
            if entity is None or not entity.closed or entity.kind.value not in {"LWPOLYLINE", "POLYLINE"}:
                raise ValueError(f"Room {room_id} must reference an imported closed polyline handle.")
            vertices = [(point[0] * scale, point[1] * scale) for point in entity.geometry]
            geometry = RoomGeometry.from_vertices(vertices, float(item["height_m"]), closed=entity.closed)
            errors = geometry.validate()
            if errors:
                raise ValueError(f"CAD room {room_id} is invalid: {'; '.join(errors)}")
            assignments[room_id] = {
                "handle": handle, "room_id": room_id, "cad_room_id": cad_room_id,
                "source_room_id": cad_room_id,
                "vertices": [list(point) for point in geometry.vertices],
                "height_m": geometry.height_m, "area_m2": geometry.area_m2,
                "closed": geometry.closed,
            }
        return assignments

    @staticmethod
    def _allocated_terminal_airflow(raw: dict, terminal: dict) -> float | None:
        """Return the selected Indoor Unit allocation for a mapped room.

        Project persistence stores selected-equipment allocations under
        ``equipment_diffuser.equipment_allocations``.  If a mapped terminal
        identifies a room covered by that context, its allocated equipment
        airflow is authoritative over any room-load or stale terminal value.
        """
        equipment = raw.get("equipment_diffuser", {})
        allocations = equipment.get("equipment_allocations", []) if isinstance(equipment, dict) else []
        if not isinstance(allocations, list):
            return None
        room_id = terminal.get("room_id")
        if not room_id:
            return None
        matches = [item for item in allocations
                   if isinstance(item, dict) and item.get("room_id") == room_id]
        if not matches:
            return None
        if len(matches) > 1:
            raise ValueError(f"Multiple Indoor Unit airflow allocations found for CAD room {room_id}.")
        value = matches[0].get("allocated_airflow_cfm")
        try:
            value = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Indoor Unit airflow allocation for CAD room {room_id} is invalid.") from exc
        if value <= 0 or not math.isfinite(value):
            raise ValueError(f"Indoor Unit airflow allocation for CAD room {room_id} must be positive and finite.")
        return value

    def build_and_calculate(self) -> bool:
        """CAD UI action → validated mapper → application controller → engines."""
        if self._cad is None:
            self.status.setText("Import a DXF before building a network.")
            return False
        units = self.unit_combo.currentData()
        if not units:
            self.status.setText("NOT VERIFIED: explicitly confirm/choose drawing units before engineering conversion.")
            return False
        try:
            if units != self._cad.target_units:
                old_units = self._cad.target_units
                scale = _TARGET_TO_METERS[old_units] / _TARGET_TO_METERS[units]
                raw_mapping = json.loads(self.mapping_json.toPlainText())
                root = raw_mapping.get("source_or_sink_coordinate")
                if root is not None:
                    raw_mapping["source_or_sink_coordinate"] = [float(value) * scale for value in root]
                raw_mapping["tolerance"] = float(raw_mapping.get("tolerance", 1e-6)) * scale
                for terminal in raw_mapping.get("terminal_mappings", []):
                    terminal["node_coordinate"] = [float(value) * scale for value in terminal["node_coordinate"]]
                self._cad = import_dxf(Path(self._cad.path), target_units=units)
                self.mapping_json.blockSignals(True)
                self.mapping_json.setPlainText(json.dumps(raw_mapping, indent=2))
                self.mapping_json.blockSignals(False)
            raw = json.loads(self.mapping_json.toPlainText())
            if not isinstance(raw, dict):
                raise ValueError("Mapping JSON top level must be an object.")
            unresolved = raw.get("mapping_diagnostics", [])
            if unresolved:
                raise ValueError("Resolve CAD re-import diagnostics before calculation: "
                                 + "; ".join(map(str, unresolved)))
            for group in ("terminal_mappings", "rooms"):
                for row in raw.get(group, []):
                    if row.get("assignment_status") in {
                        "unresolved_missing_entity", "review_geometry_changed",
                    }:
                        raise ValueError(
                            f"CAD {group} assignment for {row.get('handle')} is "
                            f"{row['assignment_status']}; explicitly review/resolve it first.")
            if not raw.get("source_or_sink_coordinate"):
                raise ValueError("Set source_or_sink_coordinate explicitly; no CAD root is assumed.")
            layer_mapping = LayerMapping({
                str(key): EngineeringCategory(value)
                for key, value in raw["layer_categories"].items()
            })
            rooms = self._build_room_assignments(
                raw.get("rooms", []),
                engineering_rooms=raw.get("engineering_rooms"),
                manual_matches=raw.get("manual_room_matches"),
            )
            room_aliases = self._synchronize_canonical_rooms(raw, rooms)
            if room_aliases:
                for item in raw.get("terminal_mappings", []):
                    room_id = item.get("room_id")
                    if room_id is not None:
                        item["room_id"] = room_aliases.get(str(room_id), str(room_id))
                rooms = {
                    room_aliases.get(str(value.get("source_room_id", key)), key): {
                        **value,
                        "room_id": room_aliases.get(
                            str(value.get("source_room_id", key)), key),
                        "canonical_room_id": room_aliases.get(
                            str(value.get("source_room_id", key)), key),
                    }
                    for key, value in rooms.items()
                }
                self.mapping_json.blockSignals(True)
                self.mapping_json.setPlainText(json.dumps(raw, indent=2))
                self.mapping_json.blockSignals(False)
            terminal_rows_data = []
            for item in raw["terminal_mappings"]:
                allocated_airflow = self._allocated_terminal_airflow(raw, item)
                airflow = allocated_airflow if allocated_airflow is not None else item.get("airflow_cfm")
                if airflow is None:
                    raise ValueError(
                        f"CAD terminal {item.get('terminal_id', item.get('handle'))} has no verified airflow; "
                        "enter an explicit value or provide its selected Indoor Unit allocation."
                    )
                terminal_rows_data.append(CadTerminalMapping(
                    handle=str(item["handle"]), terminal_id=str(item["terminal_id"]),
                    airflow_cfm=float(airflow),
                    node_coordinate=tuple(map(float, item["node_coordinate"])),
                    category=EngineeringCategory(item["category"]),
                    room_id=str(item["room_id"]) if item.get("room_id") else None,
                ))
            terminal_rows = tuple(terminal_rows_data)
            mapping = CadNetworkMapping(
                network_id=str(raw["network_id"]), network_type=str(raw["network_type"]),
                source_or_sink_coordinate=tuple(map(float, raw["source_or_sink_coordinate"])),
                segment_handles=tuple(map(str, raw["segment_handles"])),
                terminal_mappings=terminal_rows, tolerance=float(raw.get("tolerance", 1e-6)),
            )
            network, diagnostics = build_network_from_cad(self._cad, mapping, layer_mapping)
            if network is None:
                raise ValueError("CAD mapping rejected: " + "; ".join(item.message for item in diagnostics))
            result = self._controller.calculate_network(
                network, DuctDesignOptions(), fan_boundary=FanBoundaryInput(),
                fingerprint_context=self._fingerprint_context(raw, units),
            )
        except (KeyError, TypeError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
            self._network = None
            self._engineering_result = None
            self.status.setText(f"CAD mapping/calculation not completed: {exc}")
            return False
        self._room_assignments = rooms
        self._network = network
        self._engineering_result = result
        self.results.setPlainText(json.dumps(to_primitive({
            "room_assignments": rooms, "engineering_result": result,
        }), indent=2, ensure_ascii=False))
        self.status.setText(
            f"Mapped {network.network_type.value} network {network.network_id}: "
            f"{result.network_result.calculated_airflow_cfm:g} CFM; "
            f"{len(rooms)} validated CAD room(s); result fingerprint {result.input_fingerprint[:12]}."
        )
        self._set_export_available(True)
        # CAD calculation and project P4 integration are separate outcomes.
        # The connected application slot reports its result synchronously.
        self.set_p4_integration_status(
            None,
            "P4 integration pending: CAD network calculated; awaiting project validation.",
        )
        self.network_calculated.emit(network, mapping, layer_mapping)
        self.project_changed.emit()
        return True

    def review_ashrae_fittings(self) -> bool:
        """Open the source-pinned engineering review workflow for routed fittings."""
        if self._p6_package is None or self._p6_snapshot is None:
            self.p6_status.setText("Generate a current spatial route package before resolving fittings.")
            return False
        from PySide6.QtWidgets import QDialog
        from duct_design.routing.ashrae_resolution_dialog import AshraeFittingResolutionDialog

        try:
            densities = (
                self._p6_fan_boundary_density_provider()
                if callable(self._p6_fan_boundary_density_provider) else {}
            )
        except (TypeError, ValueError, RuntimeError) as exc:
            self.p6_status.setText(f"Could not read saved P4 Fan Boundary density: {exc}")
            return False
        dialog = AshraeFittingResolutionDialog(
            self._p6_package, self._p6_snapshot.networks, self,
            air_density_by_network=densities,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        self._p6_package = dialog.package
        self._p6_p4_ready_network_ids = set(densities)
        self.p6_preview.set_package(self._p6_package)
        self._populate_p6_apply_networks()
        resolved = sum(item.fitting_input is not None for item in self._p6_package.fitting_resolutions)
        self.p6_status.setText(
            f"ASHRAE review completed: {resolved}/{len(self._p6_package.fitting_schedule)} "
            "fitting(s) have provisional loss results. Unsupported or incomplete fittings "
            "remain visible and block P4 application for their network. P4 application also "
            "requires saved calculation options and Fan Boundary data for that network."
        )
        return True

    def _populate_p6_apply_networks(self) -> None:
        self.p6_apply_network_combo.blockSignals(True)
        self.p6_apply_network_combo.clear()
        if self._p6_package is not None:
            for network_id in dict.fromkeys(item.network_id for item in self._p6_package.fitting_schedule):
                self.p6_apply_network_combo.addItem(network_id, network_id)
        self.p6_apply_network_combo.blockSignals(False)
        self.p6_apply_network_combo.setEnabled(self.p6_apply_network_combo.count() > 0)
        self._update_p6_apply_availability()

    def _update_p6_apply_availability(self, _index: int = -1) -> None:
        network_id = self.p6_apply_network_combo.currentData()
        if self._p6_package is None or not network_id:
            self.p6_apply_fittings_button.setEnabled(False)
            self.p6_apply_fittings_button.setToolTip("Resolve a complete fitting schedule before applying fitting losses.")
            return
        if str(network_id) not in self._p6_p4_ready_network_ids:
            self.p6_apply_fittings_button.setEnabled(False)
            self.p6_apply_fittings_button.setToolTip("This network has no saved P4 calculation options and Fan Boundary. Calculate it in Project Networks before applying routed fittings.")
            return
        try:
            fittings = self._p6_package.fitting_inputs_for_network(str(network_id))
            if not fittings:
                raise ValueError("The selected network has no resolved fitting inputs.")
        except (TypeError, ValueError) as exc:
            self.p6_apply_fittings_button.setEnabled(False)
            self.p6_apply_fittings_button.setToolTip(str(exc))
            return
        self.p6_apply_fittings_button.setEnabled(True)
        self.p6_apply_fittings_button.setToolTip("Recalculate this canonical P4 network using the complete routed ASHRAE fitting set.")

    def apply_p6_fittings_to_p4(self) -> bool:
        """Request application-layer recalculation for one fully resolved network."""
        network_id = self.p6_apply_network_combo.currentData()
        if self._p6_package is None or not network_id:
            self.p6_status.setText("Select a routed P4 network with a complete fitting resolution set.")
            return False
        try:
            fittings = self._p6_package.fitting_inputs_for_network(str(network_id))
            if not fittings:
                raise ValueError("The selected network has no resolved fitting inputs.")
        except (TypeError, ValueError) as exc:
            self.p6_status.setText(f"P4 fitting application blocked: {exc}")
            self._update_p6_apply_availability()
            return False
        self.p6_fitting_package_apply_requested.emit(str(network_id), self._p6_package)
        self.p6_status.setText(f"Requested P4 recalculation for {network_id} with {len(fittings)} resolved fitting input(s).")
        return True

    def set_p6_fitting_apply_status(self, success: bool, message: str) -> None:
        """Display the authoritative result returned by the application layer."""
        self.p6_status.setText(str(message))
        if not success:
            self.p6_apply_fittings_button.setEnabled(False)

    def invalidate_spatial_routes(self) -> None:
        """Invalidate derived routes whenever project or CAD mapping inputs change."""
        self._p6_snapshot = None
        self._p6_package = None
        self._p6_routing_result = None
        self._p6_p4_ready_network_ids.clear()
        self.p6_preview.clear_package()
        self.p6_segment_selector.clear()
        self.p6_segment_selector.setEnabled(False)
        self.p6_waypoints.clear()
        self.p6_waypoints.setEnabled(False)
        self.p6_apply_edit_button.setEnabled(False)
        self._p6_obstacles = ()
        self.p6_export_button.setEnabled(False)
        self.p6_schedule_button.setEnabled(False)
        self.p6_ashrae_button.setEnabled(False)
        self.p6_apply_network_combo.clear()
        self.p6_apply_network_combo.setEnabled(False)
        self.p6_apply_fittings_button.setEnabled(False)
        self.p6_route_button.setEnabled(self._p6_snapshot_provider is not None)
        self.p6_status.setText(
            "P6 routes invalidated because project inputs changed; regenerate from a fresh snapshot."
        )

    def set_p4_fan_boundary_density_provider(self, provider) -> None:
        """Register a provider for the canonical saved fan-boundary densities."""
        if not callable(provider):
            raise TypeError("provider must be callable.")
        self._p6_fan_boundary_density_provider = provider

    def set_spatial_routing_snapshot_provider(self, provider) -> None:
        """Register the application-owned provider for a fresh P6 project snapshot."""
        if not callable(provider):
            raise TypeError("provider must be callable.")
        self._p6_snapshot_provider = provider
        self._p6_package = None
        self._p6_routing_result = None
        self.p6_preview.clear_package()
        self.p6_segment_selector.clear()
        self.p6_segment_selector.setEnabled(False)
        self.p6_waypoints.clear()
        self.p6_waypoints.setEnabled(False)
        self.p6_apply_edit_button.setEnabled(False)
        self.p6_export_button.setEnabled(False)
        self.p6_schedule_button.setEnabled(False)
        self.p6_ashrae_button.setEnabled(False)
        self.p6_apply_network_combo.clear()
        self.p6_apply_network_combo.setEnabled(False)
        self.p6_apply_fittings_button.setEnabled(False)
        self.p6_route_button.setEnabled(True)

    def set_spatial_routing_snapshot(self, snapshot: ProjectCadExportSnapshot) -> None:
        """Bind a detached, current project snapshot supplied by the application layer."""
        if not isinstance(snapshot, ProjectCadExportSnapshot):
            raise TypeError("snapshot must be a ProjectCadExportSnapshot.")
        self._p6_snapshot = snapshot
        self._p6_package = None
        self._p6_routing_result = None
        self.p6_preview.clear_package()
        self.p6_segment_selector.clear()
        self.p6_segment_selector.setEnabled(False)
        self.p6_waypoints.clear()
        self.p6_waypoints.setEnabled(False)
        self.p6_apply_edit_button.setEnabled(False)
        self.p6_export_button.setEnabled(False)
        self.p6_schedule_button.setEnabled(False)
        self.p6_route_button.setEnabled(True)
        self.p6_status.setText(
            f"Project snapshot supplied: {len(snapshot.networks)} P4 network(s); "
            f"dependency status {snapshot.dependency_status}."
        )

    def generate_spatial_routes(self) -> bool:
        """Generate routes only from explicit snapshot placements and approved obstacles."""
        self._p6_package = None
        self._p6_routing_result = None
        self._p6_dimension_overrides = {}
        self.p6_preview.clear_package()
        self.p6_segment_selector.clear()
        self.p6_segment_selector.setEnabled(False)
        self.p6_waypoints.clear()
        self.p6_waypoints.setEnabled(False)
        self.p6_apply_edit_button.setEnabled(False)
        self.p6_export_button.setEnabled(False)
        self.p6_schedule_button.setEnabled(False)
        try:
            if self._p6_snapshot_provider is not None:
                self.set_spatial_routing_snapshot(self._p6_snapshot_provider())
            snapshot = self._p6_snapshot
            if snapshot is None:
                self.p6_status.setText("P6 routing unavailable: no project export snapshot was supplied.")
                return False
        except Exception as exc:
            self.p6_status.setText(f"Could not build a current P6 project snapshot: {exc}")
            return False
        layers = tuple(dict.fromkeys(
            item.strip()
            for item in self.p6_obstacle_layers.toPlainText().split(",")
            if item.strip()
        ))
        if not layers:
            self.p6_status.setText(
                "Select at least one explicitly classified obstacle layer; unbounded routing is blocked."
            )
            return False
        try:
            obstacles = route_obstacles_from_snapshot(snapshot, obstacle_layers=layers)
            self._p6_options = RoutingOptions()
            workflow = route_and_size_project(
                snapshot=snapshot,
                obstacles=obstacles,
                routing_options=self._p6_options,
                design_options=DuctDesignOptions(),
                fitting_loss_selections=snapshot.metadata.get("fitting_loss_selections"),
            )
            result = workflow.routing
            if not workflow.is_complete:
                details = [
                    f"{network.network_id}: "
                    + "; ".join(item.message for item in network.diagnostics)
                    for network in result.networks
                ]
                raise ValueError(
                    "Route/size/clearance workflow is incomplete: "
                    + " | ".join(details + list(workflow.diagnostics))
                )
            dimension_overrides = {
                (network_id, segment_id): (width_in, height_in)
                for network_id, assessment in workflow.assessments
                for segment_id, width_in, height_in in assessment.selected_dimensions_in
            }
            package = build_routed_cad_package(
                result, snapshot.networks,
                segment_dimension_overrides_in=dimension_overrides,
                obstacles=obstacles,
                clearance_m=self._p6_options.clearance_m,
            )
            self.p6_preview.set_package(package)
        except Exception as exc:
            self._p6_package = None
            self._p6_routing_result = None
            self._p6_dimension_overrides = {}
            self.p6_preview.clear_package()
            self.p6_export_button.setEnabled(False)
            self.p6_schedule_button.setEnabled(False)
            self.p6_ashrae_button.setEnabled(False)
            self.p6_apply_fittings_button.setEnabled(False)
            self.p6_status.setText(f"P6 routing blocked: {exc}")
            return False
        self._p6_package = package
        self._p6_routing_result = result
        self._p6_dimension_overrides = dimension_overrides
        self._p6_obstacles = obstacles
        self._populate_p6_route_edit_controls()
        self.p6_export_button.setEnabled(True)
        self.p6_schedule_button.setEnabled(True)
        self.p6_ashrae_button.setEnabled(bool(package.fitting_schedule))
        self.p6_apply_fittings_button.setEnabled(False)
        self._p6_p4_ready_network_ids.clear()
        self._populate_p6_apply_networks()
        segment_count = sum(len(item.routes) for item in result.networks)
        pressure_accepted = (
            workflow.pressure_budget_complete
            and all(assessment.fan_static_adequate for _, assessment in workflow.assessments)
        )
        if pressure_accepted:
            pressure_note = "Pressure budget complete and fan static margin is non-negative."
        elif workflow.pressure_budget_complete:
            pressure_note = "Pressure budget calculated, but fan available ESP is insufficient."
        else:
            pressure_note = (
                "P6 cannot accept pressure from aggregate K; resolve typed per-fitting "
                "ReferenceVelocity/geometry, terminal losses, and fan boundary through P4 calculation."
            )
        self.p6_status.setText(
            f"Generated {segment_count} duct segment route(s) across {len(result.networks)} "
            f"network(s), with {len(package.fitting_schedule)} preliminary fitting schedule "
            "entry/entries. Duct sections were reselected and routed widths were clearance-checked. "
            "Width outlines are plan-view only; verified fitting geometry, vertical routing, and 3D "
            f"coordination remain incomplete. {pressure_note}"
        )
        return True

    def _populate_p6_route_edit_controls(self) -> None:
        self.p6_segment_selector.blockSignals(True)
        self.p6_segment_selector.clear()
        for network in self._p6_routing_result.networks:
            for route in network.routes:
                self.p6_segment_selector.addItem(
                    f"{network.network_id} / {route.segment_id}",
                    (network.network_id, route.segment_id),
                )
        self.p6_segment_selector.blockSignals(False)
        enabled = self.p6_segment_selector.count() > 0
        self.p6_segment_selector.setEnabled(enabled)
        self.p6_waypoints.setEnabled(enabled)
        self.p6_apply_edit_button.setEnabled(enabled)
        if enabled:
            self._load_selected_p6_route_edit()

    def _load_selected_p6_route_edit(self, _index: int = -1) -> None:
        selection = self.p6_segment_selector.currentData()
        if not selection or self._p6_routing_result is None:
            self.p6_waypoints.clear()
            self.p6_apply_edit_button.setEnabled(False)
            return
        network_id, segment_id = selection
        network = next(
            item for item in self._p6_routing_result.networks
            if item.network_id == network_id
        )
        route = next(item for item in network.routes if item.segment_id == segment_id)
        self.p6_waypoints.setPlainText(json.dumps(route.points_m, indent=2))
        self.p6_apply_edit_button.setEnabled(True)

    def apply_selected_p6_route_edit(self) -> bool:
        if (
            self._p6_snapshot is None
            or self._p6_routing_result is None
            or self._p6_package is None
        ):
            self.p6_status.setText("Generate a P6 route package before editing waypoints.")
            return False
        selection = self.p6_segment_selector.currentData()
        if not selection:
            self.p6_status.setText("Select a routed P4 segment before editing.")
            return False
        try:
            points = json.loads(self.p6_waypoints.toPlainText())
            updated = apply_manual_route_edit(
                result=self._p6_routing_result,
                networks=self._p6_snapshot.networks,
                obstacles=self._p6_obstacles,
                options=self._p6_options,
                network_id=selection[0],
                segment_id=selection[1],
                points_m=points,
            )
            dimension_overrides = dict(self._p6_dimension_overrides)
            updated_by_id = {item.network_id: item for item in updated.networks}
            fitting_evidence = self._p6_snapshot.metadata.get("fitting_loss_selections")
            for network in self._p6_snapshot.networks:
                assessment = assess_routed_network_engineering(
                    snapshot=self._p6_snapshot,
                    network=network,
                    routed=updated_by_id[network.network_id],
                    options=DuctDesignOptions(),
                    fitting_loss_selections=(
                        fitting_evidence.get(network.network_id)
                        if fitting_evidence is not None else None
                    ),
                )
                if (
                    assessment.network_result is None
                    or not assessment.is_valid
                    or not assessment.duct_dimensions_reselected
                ):
                    raise ValueError(
                        f"Manual edit invalidated engineering sizing for {network.network_id!r}."
                    )
                selected = {
                    segment_id: (width_in, height_in)
                    for segment_id, width_in, height_in in assessment.selected_dimensions_in
                }
                routes = {route.segment_id: route for route in updated_by_id[network.network_id].routes}
                for segment_id, dimensions in selected.items():
                    route = routes[segment_id]
                    if not math.isclose(
                        route.required_width_m, dimensions[0] * 0.0254,
                        rel_tol=1e-9, abs_tol=1e-9,
                    ):
                        raise ValueError(
                            f"Manual waypoint edit changes {segment_id!r} route length enough "
                            "to require a new duct size; regenerate the route-size workflow."
                        )
                    dimension_overrides[(network.network_id, segment_id)] = dimensions
            package = build_routed_cad_package(
                updated, self._p6_snapshot.networks,
                segment_dimension_overrides_in=dimension_overrides,
                obstacles=self._p6_obstacles,
                clearance_m=self._p6_options.clearance_m,
            )
            if fitting_evidence:
                old_fittings = tuple(
                    (item.fitting_type, item.node_id, item.segment_id, item.connected_segment_ids)
                    for item in self._p6_package.fitting_schedule
                )
                new_fittings = tuple(
                    (item.fitting_type, item.node_id, item.segment_id, item.connected_segment_ids)
                    for item in package.fitting_schedule
                )
                if old_fittings != new_fittings:
                    raise ValueError(
                        "Manual edit changed the fitting inventory; refresh per-segment fitting K "
                        "evidence before accepting the edited route."
                    )
            self.p6_preview.set_package(package)
        except (TypeError, ValueError, KeyError, RuntimeError) as exc:
            self.p6_status.setText(f"Manual route edit rejected: {exc}")
            return False
        self._p6_routing_result = updated
        self._p6_dimension_overrides = dimension_overrides
        self._p6_package = package
        self._p6_p4_ready_network_ids.clear()
        self.p6_apply_fittings_button.setEnabled(False)
        self.p6_ashrae_button.setEnabled(bool(package.fitting_schedule))
        self._populate_p6_apply_networks()
        self._populate_p6_route_edit_controls()
        self.p6_status.setText(
            f"Manual waypoint edit accepted for {selection[0]}/{selection[1]}. "
            "Route-dependent sizing and duct-width clearances were revalidated. "
            "Regenerate the project assessment before relying on any pressure-budget or fan-static result."
        )
        return True

    def export_spatial_routes(self, path: str | None = None) -> bool:
        """Export the generated P6 centerlines and width envelopes to a separate DXF."""
        if self._p6_package is None or self._p6_snapshot is None:
            self.p6_status.setText("Generate a complete P6 route package before exporting.")
            return False
        if path is None:
            path, _ = QFileDialog.getSaveFileName(
                self, "Export Routed Duct Geometry", "routed-ducts.dxf", "DXF (*.dxf)",
            )
            if not path:
                return False
        try:
            written = write_project_cad_dxf(
                self._p6_package.geometry,
                ProjectCadExportRequest(
                    Path(path),
                    project_key=self._p6_snapshot.project_key,
                    overwrite=False,
                ),
            )
        except (OSError, TypeError, ValueError, RuntimeError) as exc:
            self.p6_status.setText(f"P6 DXF export failed: {exc}")
            return False
        self.p6_status.setText(
            f"Routed duct DXF exported: {written.path} ({len(written.entities)} traceable entities). "
            "This is a preliminary plan-view drawing, not fabrication output."
        )
        return True

    def export_fitting_schedule(self, path: str | None = None) -> bool:
        """Export the generated preliminary fitting inventory to CSV."""
        if self._p6_package is None:
            self.p6_status.setText("Generate a P6 route package before exporting its fitting schedule.")
            return False
        if path is None:
            path, _ = QFileDialog.getSaveFileName(
                self, "Export P6 Fitting Schedule", "routed-duct-fittings.csv", "CSV (*.csv)",
            )
            if not path:
                return False
        try:
            written = write_fitting_schedule_csv(self._p6_package, path)
        except (OSError, TypeError, ValueError) as exc:
            self.p6_status.setText(f"P6 fitting schedule export failed: {exc}")
            return False
        self.p6_status.setText(
            f"Preliminary fitting schedule exported: {written}. "
            "Fitting sizes, radii, coefficients, and fabrication details still require engineering selection."
        )
        return True

    def export_report(self, path: str | None = None) -> bool:
        if self._engineering_result is None:
            return False
        if path is None:
            path, _ = QFileDialog.getSaveFileName(
                self, "Export CAD Engineering Report", "cad-engineering-report.pdf",
                "PDF (*.pdf);;Excel (*.xlsx);;Markdown (*.md);;JSON (*.json);;CSV (*.csv)",
            )
            if not path:
                return False
        try:
            export_engineering_report(self._engineering_result, path)
        except Exception as exc:
            logger.exception("CAD-derived report export failed")
            self.status.setText(f"Report export failed: {exc}")
            return False
        self.status.setText(f"Authoritative CAD-derived report exported: {path}")
        return True

    def to_project_data(self) -> dict:
        return {
            "source_path": self._cad.path if self._cad else self._source_path,
            "target_units": self.unit_combo.currentData() or "",
            "mapping_json": self.mapping_json.toPlainText(),
            "room_assignments": self._room_assignments,
            # Obstacle-layer classification is a user-authored project input,
            # not derived route output; preserve it across native save/open.
            "p6_obstacle_layers": self.p6_obstacle_layers.toPlainText(),
            "network": to_primitive(self._network) if self._network else None,
            "result_snapshot": to_primitive(self._engineering_result) if self._engineering_result else None,
        }

    def restore_project_data(self, payload: dict | None) -> bool:
        self.invalidate_spatial_routes()
        payload = payload or {}
        mapping_json = payload.get("mapping_json", "")
        if not isinstance(mapping_json, str):
            raise ValueError("Saved CAD mapping_json must be a string.")
        source_path = payload.get("source_path")
        if source_path is not None and not isinstance(source_path, str):
            raise ValueError("Saved CAD source_path must be a string or null.")
        self._source_path = source_path
        self._room_assignments = payload.get("room_assignments", {}) or {}
        obstacle_layers = payload.get("p6_obstacle_layers", "")
        if not isinstance(obstacle_layers, str):
            raise ValueError("Saved p6_obstacle_layers must be a string.")
        self.p6_obstacle_layers.setPlainText(obstacle_layers)
        self.mapping_json.blockSignals(True)
        self.mapping_json.setPlainText(mapping_json)
        self.mapping_json.blockSignals(False)
        units = payload.get("target_units", "")
        index = self.unit_combo.findData(units)
        if index >= 0:
            self.unit_combo.setCurrentIndex(index)
        network_data = payload.get("network")
        if network_data and payload.get("result_snapshot"):
            from ..orchestrator import network_from_mapping
            network = network_from_mapping(network_data)
            try:
                raw_mapping = json.loads(mapping_json)
            except json.JSONDecodeError as exc:
                raise ValueError("Saved CAD mapping is not valid JSON.") from exc
            result = self._controller.calculate_network(
                network, DuctDesignOptions(), fan_boundary=FanBoundaryInput(),
                fingerprint_context=self._fingerprint_context(
                    raw_mapping, str(payload.get("target_units", "")),
                ),
            )
            expected = payload["result_snapshot"]
            if expected.get("input_fingerprint") != result.input_fingerprint:
                raise ValueError("Saved CAD input fingerprint differs after canonical context reconstruction.")
            if expected.get("result_fingerprint") != result.result_fingerprint:
                raise ValueError("Saved CAD result fingerprint differs from recalculated results.")
            self._network = network
            self._engineering_result = result
            self.results.setPlainText(json.dumps(to_primitive({
                "room_assignments": self._room_assignments, "engineering_result": result,
            }), indent=2, ensure_ascii=False))
            self._set_export_available(True)
            self.status.setText("Restored and recalculated saved CAD-derived engineering network.")
        else:
            self._network = None
            self._engineering_result = None
            self.results.clear()
            self.export_button.setEnabled(False)
            self.status.setText("Saved CAD mapping restored. Re-import drawing to rebuild the network.")
        return True

    @property
    def cad_import(self):
        return self._cad
