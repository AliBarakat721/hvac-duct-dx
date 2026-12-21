"""Canonical P4 network workspace with guarded mapping and return-airflow actions.

The project P4 state remains the only source of truth. Network topology is
rendered from persisted records; the only editable value is an explicitly
mapped return grille airflow, changed through a validated P4 service.
"""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QGroupBox,
    QInputDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .catalog import DuctCatalogRepository


class ProjectNetworkWorkspace(QWidget):
    """Browse canonical P4 networks and apply guarded mapping, airflow, and fitting-input changes."""

    return_airflow_edit_requested = Signal(str, str, float)
    return_pressure_edit_requested = Signal(str, str, float, str, str, str)
    network_recalculation_requested = Signal(str)
    relationship_resolution_requested = Signal(str)
    relationship_removal_requested = Signal(str)
    return_mapping_requested = Signal(str, str, str, str)
    fitting_inputs_edit_requested = Signal(str, object)
    airflow_allocation_edit_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("projectDuctNetworkWorkspace")
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 8, 4, 4)
        root.setSpacing(10)

        self.scope_label = QLabel(
            "Canonical project networks from P4. Topology is read-only here. "
            "Only explicit return-grille mappings, return airflow inputs, and typed fitting "
            "inputs can be changed. Edits use the validated P4 services; prior results remain "
            "stale or blocked until a successful recalculation."
        )
        self.scope_label.setObjectName("projectNetworkScope")
        self.scope_label.setWordWrap(True)
        root.addWidget(self.scope_label)
        actions = QHBoxLayout()
        self.confirm_mapping_button = QPushButton("Confirm Selected CAD Mapping")
        self.confirm_mapping_button.setObjectName("confirmCadMappingButton")
        self.confirm_mapping_button.setEnabled(False)
        self.confirm_mapping_button.clicked.connect(self._confirm_selected_relationship)
        actions.addWidget(self.confirm_mapping_button)
        self.remove_mapping_button = QPushButton("Remove Missing CAD Mapping")
        self.remove_mapping_button.setObjectName("removeMissingCadMappingButton")
        self.remove_mapping_button.setEnabled(False)
        self.remove_mapping_button.clicked.connect(self._remove_selected_relationship)
        actions.addWidget(self.remove_mapping_button)
        self.map_return_button = QPushButton("Map Selected Return Grille")
        self.map_return_button.setObjectName("mapReturnGrilleButton")
        self.map_return_button.setEnabled(False)
        self.map_return_button.clicked.connect(self._map_selected_return_grille)
        actions.addWidget(self.map_return_button)
        self.recalculate_network_button = QPushButton("Recalculate Network / System")
        self.recalculate_network_button.setObjectName("recalculateProjectNetworkButton")
        self.recalculate_network_button.setEnabled(False)
        self.recalculate_network_button.clicked.connect(self._recalculate_selected_network)
        actions.addWidget(self.recalculate_network_button)
        self.edit_fittings_button = QPushButton("Edit Fitting Inputs")
        self.edit_fittings_button.setObjectName("editProjectNetworkFittingsButton")
        self.edit_fittings_button.setEnabled(False)
        self.edit_fittings_button.clicked.connect(self._edit_selected_fittings)
        actions.addWidget(self.edit_fittings_button)
        self.edit_return_button = QPushButton("Edit Selected Return Airflow (CFM)")
        self.edit_return_button.setObjectName("editReturnAirflowButton")
        self.edit_return_button.setEnabled(False)
        self.edit_return_button.clicked.connect(self._edit_selected_return_airflow)
        actions.addWidget(self.edit_return_button)
        self.edit_return_pressure_button = QPushButton("Edit Return Terminal Pressure Evidence")
        self.edit_return_pressure_button.setObjectName("editReturnPressureEvidenceButton")
        self.edit_return_pressure_button.setEnabled(False)
        self.edit_return_pressure_button.clicked.connect(self._edit_selected_return_pressure)
        actions.addWidget(self.edit_return_pressure_button)
        self.edit_allocations_button = QPushButton("Manage Room Airflow Allocations")
        self.edit_allocations_button.setObjectName("manageRoomAirflowAllocationsButton")
        self.edit_allocations_button.clicked.connect(self.airflow_allocation_edit_requested.emit)
        actions.addWidget(self.edit_allocations_button)
        actions.addStretch()
        root.addLayout(actions)

        content = QHBoxLayout()
        content.setSpacing(12)
        self.network_tree = QTreeWidget()
        self.network_tree.setObjectName("projectNetworkTree")
        self.network_tree.setHeaderLabels(["Project network topology", "State"])
        self.network_tree.setMinimumWidth(360)
        self.network_tree.currentItemChanged.connect(self._show_item_details)
        content.addWidget(self.network_tree, 1)

        details_group = QGroupBox("Engineering evidence")
        details_layout = QVBoxLayout(details_group)
        self.details = QPlainTextEdit()
        self.details.setObjectName("projectNetworkDetails")
        self.details.setReadOnly(True)
        self.details.setPlaceholderText("Select a project network or topology item.")
        details_layout.addWidget(self.details)
        content.addWidget(details_group, 2)
        root.addLayout(content, 1)

        self.summary_label = QLabel("No canonical P4 networks are saved in this project.")
        self.summary_label.setObjectName("projectNetworkSummary")
        self.summary_label.setWordWrap(True)
        root.addWidget(self.summary_label)
        self._item_details: dict[int, str] = {}
        self._network_state: dict[str, Any] = {}
        self._relationships: tuple[Mapping[str, Any], ...] = ()
        self._fitting_catalog = {
            str(record.get("fitting_id")): record
            for record in DuctCatalogRepository().list_fitting_coefficients()
            if record.get("fitting_id")
        }

    @staticmethod
    def _mapping(value: Any) -> Mapping[str, Any]:
        return value if isinstance(value, Mapping) else {}

    @staticmethod
    def _status(entry: Mapping[str, Any]) -> tuple[str, str]:
        snapshot = ProjectNetworkWorkspace._mapping(entry.get("result_snapshot"))
        status = str(snapshot.get("dependency_status") or "BLOCKED").upper()
        if status not in {"CURRENT", "STALE", "BLOCKED"}:
            status = "BLOCKED"
        reason = str(snapshot.get("stale_reason") or "")
        network_result = ProjectNetworkWorkspace._mapping(snapshot.get("network_result"))
        validation = ProjectNetworkWorkspace._mapping(network_result.get("validation"))
        calc_status = str(network_result.get("calculation_status") or "").upper()
        if not snapshot:
            status = "BLOCKED"
            reason = reason or "No authoritative P4 calculation snapshot is saved."
        elif not network_result:
            status = "BLOCKED"
            reason = reason or "The saved P4 snapshot has no network calculation result."
        elif calc_status not in {"COMPLETE", "COMPLETE_WITH_WARNINGS"}:
            status = "BLOCKED"
            reason = reason or (
                f"The saved network calculation status is {calc_status or 'MISSING'}, not complete."
            )
        elif validation.get("is_valid") is False:
            status = "BLOCKED"
            reason = reason or "The saved network calculation failed engineering validation."
        elif validation.get("is_valid") is not True:
            status = "BLOCKED"
            reason = reason or "The saved network calculation has no valid engineering validation evidence."
        elif not snapshot.get("input_fingerprint") or not snapshot.get("result_fingerprint"):
            status = "BLOCKED"
            reason = reason or "The saved P4 calculation is missing its input/result fingerprints."
        return status, reason

    @staticmethod
    def _paths_to_terminal(
        source_node_id: str,
        target_node_id: str,
        segments: Mapping[str, Mapping[str, Any]],
    ) -> tuple[tuple[str, ...], ...]:
        """Return directed segment paths; ambiguous or disconnected paths remain visible."""
        outgoing: dict[str, list[tuple[str, str]]] = {}
        for segment_id, segment in segments.items():
            start = str(segment.get("start_node_id") or "")
            end = str(segment.get("end_node_id") or "")
            if start and end:
                outgoing.setdefault(start, []).append((str(segment_id), end))
        paths: list[tuple[str, ...]] = []
        stack: list[tuple[str, tuple[str, ...], frozenset[str]]] = [
            (str(source_node_id), (), frozenset({str(source_node_id)}))
        ]
        while stack and len(paths) < 3:
            node_id, path, visited = stack.pop()
            if node_id == str(target_node_id):
                paths.append(path)
                continue
            for segment_id, next_node in sorted(outgoing.get(node_id, ()), reverse=True):
                if next_node in visited:
                    continue
                stack.append((next_node, path + (segment_id,), visited | {next_node}))
        return tuple(paths)

    @staticmethod
    def _item(
        parent: QTreeWidgetItem,
        label: str,
        state: str,
        details: str,
        payload: Mapping[str, Any] | None = None,
    ) -> QTreeWidgetItem:
        item = QTreeWidgetItem(parent, [label, state])
        item.setData(0, Qt.UserRole, details)
        if payload is not None:
            item.setData(0, Qt.UserRole + 1, dict(payload))
        return item

    def set_project_state(
        self,
        p4_state: Mapping[str, Any] | None,
        relationships: Any = None,
    ) -> None:
        """Render canonical P4 networks and the current relationship review queue."""
        state = deepcopy(dict(p4_state)) if isinstance(p4_state, Mapping) else {}
        networks = self._mapping(state.get("networks"))
        self._network_state = state
        raw_relationships = (
            getattr(relationships, "relationships", None)
            if relationships is not None else None
        )
        if raw_relationships is None and isinstance(relationships, Mapping):
            raw_relationships = relationships.get("relationships")
        self._relationships = tuple(
            row.to_dict() if hasattr(row, "to_dict") else dict(row)
            for row in (raw_relationships or ())
            if isinstance(row, Mapping) or hasattr(row, "to_dict")
        )
        self.network_tree.clear()
        self._item_details.clear()
        self.edit_fittings_button.setEnabled(False)

        all_return_records = state.get("return_terminals", [])
        if not isinstance(all_return_records, list):
            all_return_records = []
        unmapped_return_records = [
            record for record in all_return_records
            if isinstance(record, Mapping)
            and (
                not str(record.get("network_id") or "").strip()
                or str(record.get("network_id") or "") not in networks
                or not str(record.get("terminal_id") or "").strip()
            )
        ]
        review_records = [
            row for row in self._relationships
            if str(row.get("status") or "").upper() in {
                "STALE", "UNRESOLVED", "AMBIGUOUS", "INVALID", "BLOCKED"
            }
        ]
        if not networks and not unmapped_return_records and not review_records:
            self.summary_label.setText(
                "No canonical P4 networks are saved. Import/accept a CAD network "
                "and complete its validated P4 integration before duct results can appear here."
            )
            self.details.setPlainText(
                "No project network data is available. Manual JSON calculations are kept "
                "separate and are not promoted to canonical project networks."
            )
            return

        current = stale = blocked = 0
        for network_id, raw_entry in sorted(networks.items(), key=lambda pair: str(pair[0])):
            entry = self._mapping(raw_entry)
            network = self._mapping(entry.get("network"))
            snapshot = self._mapping(entry.get("result_snapshot"))
            status, reason = self._status(entry)
            current += status == "CURRENT"
            stale += status == "STALE"
            blocked += status == "BLOCKED"
            network_type = str(network.get("network_type") or "UNKNOWN").upper()
            system_id = str(entry.get("system_id") or snapshot.get("system_id") or "Unassigned")
            top = QTreeWidgetItem(
                self.network_tree,
                [f"{network_type} · {network_id} · {system_id}", status],
            )
            system_budgets = self._mapping(state.get("system_fan_budgets"))
            system_budget = dict(self._mapping(system_budgets.get(system_id)))
            same_system_entries = [
                self._mapping(candidate)
                for candidate in networks.values()
                if self._mapping(candidate).get("system_id") == system_id
            ]
            system_statuses = [self._status(candidate)[0] for candidate in same_system_entries]
            if system_budget and any(value != "CURRENT" for value in system_statuses):
                system_budget["dependency_status"] = "STALE"
            top.setData(0, Qt.UserRole, self._network_details(
                network_id, entry, status, reason, system_budget=system_budget,
            ))
            top.setData(0, Qt.UserRole + 2, str(network_id))

            nodes = self._mapping_by_id(network.get("nodes"), "node_id")
            segments = self._mapping_by_id(network.get("segments"), "segment_id")
            terminals = self._mapping_by_id(network.get("terminals"), "terminal_id")

            node_group = QTreeWidgetItem(top, [f"Nodes ({len(nodes)})", "SOURCE"])
            for node_id, node in sorted(nodes.items()):
                node_type = str(node.get("node_type") or "UNKNOWN")
                self._item(
                    node_group, f"{node_id} · {node_type}", "",
                    f"Node ID: {node_id}\nType: {node_type}\nName: {node.get('name') or 'Not specified'}",
                )

            segment_group = QTreeWidgetItem(top, [f"Segments ({len(segments)})", "INPUT"])
            for segment_id, segment in sorted(segments.items()):
                label = (
                    f"{segment_id} · {segment.get('start_node_id')} → "
                    f"{segment.get('end_node_id')}"
                )
                detail = (
                    f"Segment: {segment_id}\nStart node: {segment.get('start_node_id')}\n"
                    f"End node: {segment.get('end_node_id')}\n"
                    f"Length: {segment.get('length_ft')} ft\n"
                    f"Airflow: {segment.get('airflow_cfm')} CFM\n"
                    f"Width × height: {segment.get('width_in')} × {segment.get('height_in')} in\n"
                    f"Aggregate fitting K: {segment.get('fitting_k')}\n"
                    "Aggregate K provenance: not recorded as fitting-specific catalog evidence; "
                    "verify the source before design release."
                )
                self._item(segment_group, label, "", detail)

            network_result = self._mapping(snapshot.get("network_result"))
            segment_results = self._mapping_by_id(
                network_result.get("segments"), "segment_id"
            )
            source_node_id = str(network.get("source_node_id") or "")
            branch_group = QTreeWidgetItem(
                top, [f"Terminal branches ({len(terminals)})", "TOPOLOGY"]
            )
            for terminal_id, terminal in sorted(terminals.items()):
                terminal_node_id = str(terminal.get("node_id") or "")
                paths = self._paths_to_terminal(
                    source_node_id, terminal_node_id, segments
                ) if source_node_id and terminal_node_id else ()
                if len(paths) != 1:
                    state_label = "BLOCKED" if not paths else "AMBIGUOUS"
                    reason_text = (
                        "No directed path exists from the declared source node."
                        if not paths else "More than one directed path exists; topology needs review."
                    )
                    self._item(
                        branch_group,
                        f"Branch to {terminal_id}",
                        state_label,
                        f"Terminal: {terminal_id}\nSource node: {source_node_id or 'Missing'}\n"
                        f"Terminal node: {terminal_node_id or 'Missing'}\n{reason_text}",
                    )
                    continue
                branch_item = QTreeWidgetItem(
                    branch_group,
                    [f"Branch to {terminal_id} · {terminal.get('room_id') or 'Room unresolved'}", "CONNECTED"],
                )
                for position, segment_id in enumerate(paths[0], start=1):
                    segment = segments[segment_id]
                    result = segment_results.get(segment_id, {})
                    self._item(
                        branch_item,
                        f"{position}. {segment_id}",
                        "CALCULATED" if result else "INPUT ONLY",
                        f"Segment: {segment_id}\n"
                        f"From/to: {segment.get('start_node_id')} → {segment.get('end_node_id')}\n"
                        f"Airflow input: {segment.get('airflow_cfm')} CFM\n"
                        f"Calculated result: {dict(result) if result else 'Unavailable'}",
                    )

            terminal_group = QTreeWidgetItem(top, [f"Terminals ({len(terminals)})", "MAPPING"])
            for terminal_id, terminal in sorted(terminals.items()):
                room_id = terminal.get("room_id") or "Room not assigned"
                label = f"{terminal_id} · {room_id}"
                detail = (
                    f"Terminal: {terminal_id}\nNode: {terminal.get('node_id')}\n"
                    f"Canonical room: {room_id}\n"
                    f"Required airflow: {terminal.get('required_airflow_cfm')} CFM\n"
                    f"Terminal pressure loss: {terminal.get('pressure_loss_inwg')} in.w.g."
                )
                self._item(terminal_group, label, "", detail)

            mappings = snapshot.get("terminal_mappings") or []
            mapping_group = QTreeWidgetItem(top, [f"Canonical mappings ({len(mappings)})", "EVIDENCE"])
            for mapping in mappings:
                if isinstance(mapping, Mapping):
                    label = (
                        f"{mapping.get('terminal_id') or 'Terminal'} · "
                        f"{mapping.get('room_id') or mapping.get('project_room_id') or 'Room unresolved'}"
                    )
                    self._item(mapping_group, label, "", str(dict(mapping)))

            return_records = [
                record for record in state.get("return_terminals", [])
                if isinstance(record, Mapping)
                and str(record.get("network_id") or "") == str(network_id)
                and str(record.get("terminal_id") or "").strip()
            ]
            return_group = QTreeWidgetItem(
                top, [f"Explicit return records ({len(return_records)})", "RETURN INPUT"]
            )
            for record in return_records:
                grille_id = str(record.get("return_grille_id") or "Unknown grille")
                room_id = str(record.get("project_room_id") or "Room unresolved")
                airflow = record.get("return_airflow_cfm")
                label = f"{grille_id} · {room_id} · {airflow} CFM"
                detail = (
                    f"Return grille: {grille_id}\nCanonical room: {room_id}\n"
                    f"System: {record.get('system_id')}\n"
                    f"Return airflow: {record.get('return_airflow')} "
                    f"{record.get('return_airflow_unit') or 'CFM'}\n"
                    f"Normalized airflow: {airflow} CFM\n"
                    f"Terminal: {record.get('terminal_id') or 'Not mapped'}\n"
                    f"Placement: {record.get('placement_id') or 'Not recorded'}\n"
                    f"Revision: {record.get('revision') or 'Unknown'}\n"
                    f"Source: {record.get('source') or 'Not recorded'}\n"
                    f"Provenance: {record.get('provenance') or 'Not recorded'}"
                )
                mapped_terminal = terminals.get(str(record.get("terminal_id") or ""))
                mapping_state = (
                    "MAPPED"
                    if (
                        network_type == "RETURN"
                        and mapped_terminal is not None
                        and (
                            not mapped_terminal.get("room_id")
                            or mapped_terminal.get("room_id") == record.get("project_room_id")
                        )
                    )
                    else "BLOCKED"
                )
                self._item(return_group, label, mapping_state, detail, payload=record)

            fitting_records = snapshot.get("fitting_results") or []
            fitting_items = []
            for record in fitting_records if isinstance(fitting_records, (list, tuple)) else ():
                if not isinstance(record, Mapping):
                    continue
                nested = record.get("fitting_results")
                if isinstance(nested, (list, tuple)):
                    fitting_items.extend(
                        fitting for fitting in nested if isinstance(fitting, Mapping)
                    )
                elif record.get("fitting_id"):
                    # The authoritative orchestrator snapshot stores flat FittingLossResult records.
                    fitting_items.append(record)
            provenance = self._mapping(snapshot.get("provenance"))
            calculation_inputs = self._mapping(provenance.get("calculation_inputs"))
            fitting_inputs_by_id = self._mapping_by_id(
                calculation_inputs.get("fittings"), "fitting_id"
            )
            fitting_group = QTreeWidgetItem(
                top,
                [
                    f"Fitting evidence ({len(fitting_items)})",
                    "PROVENANCE" if fitting_items else "UNVERIFIED",
                ],
            )
            for fitting in fitting_items:
                fitting_id = str(fitting.get("fitting_id") or "Fitting")
                applicability_status = str(fitting.get("applicability_status") or "UNVERIFIED").upper()
                coefficient_id = str(fitting.get("coefficient_id") or "")
                catalog_record = self._fitting_catalog.get(coefficient_id)
                saved_input = fitting_inputs_by_id.get(fitting_id, {})
                coefficient = self._mapping(saved_input.get("coefficient"))
                catalog_validity = str(
                    coefficient.get("validity")
                    or (catalog_record.get("validity") if catalog_record else "")
                    or ("CATALOG_RECORD_MISSING" if not coefficient else "UNVERIFIED")
                ).upper()
                coefficient_k = (
                    coefficient.get("k")
                    if coefficient.get("k") is not None
                    else fitting.get("k")
                )
                coefficient_source = (
                    fitting.get("coefficient_source")
                    or coefficient.get("source")
                    or "Unavailable"
                )
                source_reference = (
                    fitting.get("source_reference")
                    or coefficient.get("source_reference")
                    or "Unavailable"
                )
                source_document = (
                    fitting.get("source_document")
                    or coefficient.get("source_document")
                    or "Unavailable"
                )
                coefficient_validity = (
                    coefficient.get("validity")
                    or fitting.get("coefficient_validity")
                    or catalog_validity
                )
                source_page = (
                    fitting.get("source_page")
                    or coefficient.get("source_page")
                    or "Unavailable"
                )
                label = (
                    f"{fitting_id} · K={coefficient_k} · "
                    f"{applicability_status}/{catalog_validity}"
                )
                detail = (
                    f"Fitting: {fitting_id}\nType: {fitting.get('fitting_type')}\n"
                    f"Coefficient ID: {coefficient_id}\n"
                    f"Network/segment: {fitting.get('network_id')} / {fitting.get('segment_id')}\n"
                    f"Local pressure loss: {fitting.get('pressure_loss_pa')} Pa / {fitting.get('pressure_loss_inwg')} in.w.g.\n"
                    f"Measured fitting geometry: {saved_input.get('geometry') or 'Unavailable'}\n"
                    f"Air density: {saved_input.get('air_density_kg_m3')} {saved_input.get('air_density_unit') or 'kg/m3'}\n"
                    f"K used: {fitting.get('k')}\n"
                    f"Saved coefficient K: {coefficient.get('k', 'Unavailable')}\n"
                    f"Calculation status: {fitting.get('status')}\n"
                    f"Coefficient validity: {coefficient_validity}\n"
                    f"Catalog validity: {catalog_validity}\n"
                    f"Catalog raw K: {catalog_record.get('k_raw') if catalog_record else 'Not supplied by this source'}\n"
                    f"Catalog parsed K: {coefficient_k}\n"
                    f"Catalog notes: {catalog_record.get('notes') if catalog_record else 'Unavailable'}\n"
                    f"Catalog workbook: {catalog_record.get('source_workbook') if catalog_record else 'Not applicable'}\n"
                    f"Catalog sheet/row: {catalog_record.get('source_sheet') if catalog_record else 'Not applicable'} / "
                    f"{catalog_record.get('source_row') if catalog_record else 'Not applicable'}\n"
                    f"Catalog SHA-256: {catalog_record.get('source_sha256') if catalog_record else 'Not supplied'}\n"
                    f"Reference velocity: {fitting.get('reference_velocity')} "
                    f"({fitting.get('reference_velocity_fpm')} FPM)\n"
                    f"Coefficient source: {coefficient_source}\n"
                    f"Source reference: {source_reference}\n"
                    f"Source document/page: {source_document} / {source_page}\n"
                    f"Coefficient definition: {coefficient.get('coefficient_definition') or 'Not recorded'}\n"
                    f"ASHRAE source version: {coefficient.get('source_version') or 'Unavailable'}\n"
                    f"ASHRAE source database SHA-256: {coefficient.get('source_database_sha256') or 'Unavailable'}\n"
                    f"Evaluation unit system: {coefficient.get('evaluation_unit_system') or 'Unavailable'}\n"
                    f"ASHRAE evaluation inputs: {coefficient.get('evaluation_inputs') or 'Unavailable'}\n"
                    f"ASHRAE input units: {coefficient.get('evaluation_input_units') or 'Unavailable'}\n"
                    f"ASHRAE evaluation outputs: {coefficient.get('evaluation_outputs') or 'Unavailable'}\n"
                    f"ASHRAE output units: {coefficient.get('evaluation_output_units') or 'Unavailable'}\n"
                    f"Applicability: {applicability_status}\n"
                    f"Applicability reasons: {fitting.get('applicability_reasons')}\n"
                    f"Uncertainty: {fitting.get('uncertainty_status')} "
                    f"({fitting.get('pressure_loss_standard_uncertainty_inwg')} in.w.g.)\n"
                    f"Close coupling: {fitting.get('close_coupling_status')} "
                    f"{fitting.get('close_coupling_reasons')}"
                )
                self._item(fitting_group, label, applicability_status, detail)
            if not fitting_items:
                self._item(
                    fitting_group,
                    "No fitting-specific coefficient records",
                    "UNVERIFIED",
                    "The network may contain aggregate segment K values, but this snapshot has no "
                    "fitting-specific coefficient, source document/page, or applicability evidence. "
                    "Do not interpret missing fitting records as zero fitting loss.",
                )
            top.setExpanded(True)
            node_group.setExpanded(False)
            segment_group.setExpanded(True)
            terminal_group.setExpanded(True)

        if unmapped_return_records:
            unmapped_group = QTreeWidgetItem(
                self.network_tree,
                [f"Unmapped return records ({len(unmapped_return_records)})", "BLOCKED"],
            )
            unmapped_group.setData(
                0,
                Qt.UserRole,
                "These return-air records have no explicit canonical network and terminal mapping. "
                "They cannot participate in a verified return pressure calculation.",
            )
            for record in unmapped_return_records:
                grille_id = str(record.get("return_grille_id") or "Unknown grille")
                label = f"{grille_id} · {record.get('project_room_id') or 'Room unresolved'}"
                detail = (
                    f"Return grille: {grille_id}\n"
                    f"Canonical room: {record.get('project_room_id') or 'Not assigned'}\n"
                    f"System: {record.get('system_id') or 'Not assigned'}\n"
                    f"Airflow: {record.get('return_airflow')} "
                    f"{record.get('return_airflow_unit') or 'CFM'}\n"
                    f"Network: {record.get('network_id') or 'Not mapped'}\n"
                    f"Terminal: {record.get('terminal_id') or 'Not mapped'}\n"
                    "A return airflow record without an explicit network and terminal mapping "
                    "cannot participate in a verified return pressure calculation."
                )
                self._item(unmapped_group, label, "BLOCKED", detail, payload=record)
            unmapped_group.setExpanded(True)

        if review_records:
            review_group = QTreeWidgetItem(
                self.network_tree,
                [f"Relationship review ({len(review_records)})", "REVIEW REQUIRED"],
            )
            for relationship in review_records:
                relationship_id = str(relationship.get("relationship_id") or "")
                relationship_status = str(relationship.get("status") or "UNRESOLVED").upper()
                relationship_type = str(
                    relationship.get("relationship_type") or "RELATIONSHIP"
                ).upper()
                label = (
                    f"{relationship_type} · {relationship.get('room_id') or 'No room'} · "
                    f"{relationship.get('cad_handle') or relationship_id}"
                )
                stale_reasons = relationship.get("stale_reasons") or []
                missing_source = "source_entity_missing_from_revision" in stale_reasons
                can_resolve = (
                    relationship_status == "STALE"
                    and not missing_source
                    and bool(relationship_id)
                )
                can_remove = (
                    relationship_status == "STALE"
                    and missing_source
                    and bool(relationship_id)
                    and relationship_type == "ROOM_TERMINAL"
                    and bool(relationship.get("terminal_id"))
                )
                detail = (
                    f"Relationship ID: {relationship_id}\n"
                    f"Type: {relationship_type}\nStatus: {relationship_status}\n"
                    f"Room: {relationship.get('room_id')}\nSystem: {relationship.get('system_id')}\n"
                    f"Network: {relationship.get('network_id')}\nTerminal: {relationship.get('terminal_id')}\n"
                    f"Air terminal: {relationship.get('air_terminal_id')}\n"
                    f"CAD handle: {relationship.get('cad_handle')}\n"
                    f"Geometry signature: {relationship.get('geometry_signature')}\n"
                    f"Import fingerprint: {relationship.get('import_fingerprint')}\n"
                    f"Stale reasons: {stale_reasons}\n"
                    f"Source: {relationship.get('source')}\n"
                    f"Metadata: {relationship.get('metadata')}"
                )
                item = self._item(
                    review_group,
                    label,
                    relationship_status,
                    detail,
                    payload={
                        "relationship_id": relationship_id,
                        "can_resolve": can_resolve,
                        "can_remove": can_remove,
                    },
                )
                item.setData(0, Qt.UserRole + 3, can_resolve)
            review_group.setExpanded(True)

        self.summary_label.setText(
            f"Canonical networks: {len(networks)} · CURRENT: {current} · "
            f"STALE: {stale} · BLOCKED: {blocked} · "
            f"Unmapped return records: {len(unmapped_return_records)} · "
            f"Relationships requiring review: {len(review_records)}. "
            "A CURRENT dependency snapshot does not by itself mean total network pressure is calculated."
        )
        self.network_tree.resizeColumnToContents(0)
        self.network_tree.resizeColumnToContents(1)
        first = self.network_tree.topLevelItem(0)
        if first is not None:
            self.network_tree.setCurrentItem(first)

    @staticmethod
    def _mapping_by_id(value: Any, key: str) -> dict[str, Mapping[str, Any]]:
        if not isinstance(value, (list, tuple)):
            return {}
        result: dict[str, Mapping[str, Any]] = {}
        for record in value:
            if isinstance(record, Mapping):
                identity = str(record.get(key) or "").strip()
                if identity:
                    result[identity] = record
        return result

    @staticmethod
    def _network_details(
        network_id: str, entry: Mapping[str, Any], status: str, reason: str,
        *, system_budget: Mapping[str, Any] | None = None,
    ) -> str:
        network = ProjectNetworkWorkspace._mapping(entry.get("network"))
        snapshot = ProjectNetworkWorkspace._mapping(entry.get("result_snapshot"))
        result = ProjectNetworkWorkspace._mapping(snapshot.get("network_result"))
        critical = ProjectNetworkWorkspace._mapping(snapshot.get("critical_path"))
        esp = ProjectNetworkWorkspace._mapping(snapshot.get("esp_verification"))
        fan = ProjectNetworkWorkspace._mapping(snapshot.get("fan_result"))
        system_budget = ProjectNetworkWorkspace._mapping(system_budget)
        system_fan = ProjectNetworkWorkspace._mapping(system_budget.get("fan_result"))
        if system_fan:
            fan = system_fan
        balancing = ProjectNetworkWorkspace._mapping(snapshot.get("pressure_balancing"))
        validation = ProjectNetworkWorkspace._mapping(result.get("validation"))
        lines = [
            f"Network: {network_id}",
            f"Type: {network.get('network_type') or 'Unknown'}",
            f"System: {entry.get('system_id') or snapshot.get('system_id') or 'Unassigned'}",
            f"Dependency status: {status}",
            f"Status reason: {reason or 'No stale/blocked reason recorded.'}",
            f"Fan-result dependency status: {snapshot.get('fan_result_dependency_status') or 'Not separately tracked'}",
            f"Fan-result stale reason: {snapshot.get('fan_result_stale_reason') or 'None recorded'}",
            f"Input fingerprint: {snapshot.get('input_fingerprint') or 'Unavailable'}",
            f"Result fingerprint: {snapshot.get('result_fingerprint') or 'Unavailable'}",
            f"Mapped canonical rooms: {', '.join(snapshot.get('mapped_room_ids') or []) or 'None recorded'}",
            f"Network calculation: {result.get('calculation_status') or 'Not calculated'}",
            f"Network validation: {validation.get('is_valid', 'Unavailable')}",
            f"Validation diagnostics: {validation.get('diagnostics') or 'None recorded'}",
            f"Calculation warnings: {result.get('warnings') or 'None recorded'}",
            f"Network pressure status: {result.get('network_pressure_status') or 'NOT_CALCULATED'}",
            f"Critical path status: {critical.get('status') or 'Unavailable'}",
            f"Critical path terminal: {critical.get('critical_terminal_id') or 'Unavailable'}",
            f"Critical path modeled loss: {critical.get('critical_path_pressure_loss_inwg')} in.w.g.",
            f"Critical path budget complete: {critical.get('pressure_budget_complete', 'Unavailable')}",
            f"Pressure balancing status: {balancing.get('status') or 'Unavailable'}",
            f"System fan budget status: {system_budget.get('dependency_status') or 'Not composed'}",
            f"System fan budget networks: {system_budget.get('supply_network_id') or '—'} / {system_budget.get('return_network_id') or '—'}",
            f"Fan pressure status: {fan.get('status') or 'Unavailable'}",
            f"Supply pressure loss: {fan.get('supply_pressure_loss_inwg')} in.w.g.",
            f"Return pressure loss: {fan.get('return_pressure_loss_inwg')} in.w.g.",
            f"Return design airflow: {fan.get('return_design_airflow_cfm')} CFM",
            f"Equipment pressure loss: {fan.get('equipment_pressure_loss_inwg')} in.w.g.",
            f"Component pressure loss: {fan.get('component_pressure_loss_inwg')} in.w.g.",
            f"Inlet velocity pressure: {fan.get('inlet_velocity_pressure_inwg')} in.w.g.",
            f"Outlet velocity pressure: {fan.get('outlet_velocity_pressure_inwg')} in.w.g.",
            f"Fan total pressure: {fan.get('fan_total_pressure_inwg')} in.w.g.",
            f"Fan external static pressure: {fan.get('fan_external_static_pressure_inwg')} in.w.g.",
            f"FESP authoritative: {fan.get('fesp_is_authoritative', 'Unavailable')}",
            f"Fan diagnostics: {fan.get('diagnostics') or 'None recorded'}",
            f"Fan assumptions: {fan.get('assumptions') or 'None recorded'}",
            "Total network pressure: NOT CALCULATED by the current network result contract.",
            f"Critical path evidence: {'Available' if critical else 'Unavailable'}",
            f"ESP verification status: {esp.get('status') or 'Unavailable'}",
            f"ESP available: {esp.get('available_esp_inwg')} in.w.g.",
            f"ESP critical-path demand: {esp.get('critical_path_pressure_inwg')} in.w.g.",
            f"ESP margin: {esp.get('margin_inwg')} in.w.g.",
            f"ESP reasons: {esp.get('reasons') or 'None recorded'}",
            f"Fan boundary evidence: {snapshot.get('provenance') or 'Unavailable'}",
        ]
        if critical:
            lines.append(f"Critical path data: {critical}")
        if balancing:
            lines.append(f"Pressure balancing evidence: {balancing}")
        if fan:
            lines.append(f"Fan pressure budget: {fan}")
        if esp:
            lines.append(f"ESP evidence: {esp}")
        lines.append(
            "Note: CURRENT describes dependency freshness, not engineering compliance. "
            "This view reports stored evidence only. Missing pressure-boundary data must not "
            "be interpreted as zero loss or an ESP pass."
        )
        return "\n".join(lines)

    def _show_item_details(self, current: QTreeWidgetItem | None, _previous: QTreeWidgetItem | None) -> None:
        if current is None:
            self.details.clear()
            self.edit_return_button.setEnabled(False)
            self.edit_return_pressure_button.setEnabled(False)
            self.recalculate_network_button.setEnabled(False)
            self.confirm_mapping_button.setEnabled(False)
            self.remove_mapping_button.setEnabled(False)
            self.map_return_button.setEnabled(False)
            self.edit_fittings_button.setEnabled(False)
            return
        self.details.setPlainText(str(current.data(0, Qt.UserRole) or current.text(0)))
        payload = current.data(0, Qt.UserRole + 1)
        self.edit_return_button.setEnabled(
            isinstance(payload, Mapping) and current.text(1) == "MAPPED"
        )
        self.edit_return_pressure_button.setEnabled(
            isinstance(payload, Mapping) and current.text(1) == "MAPPED"
            and bool(payload.get("network_id")) and bool(payload.get("terminal_id"))
        )
        network_id = current.data(0, Qt.UserRole + 2)
        self.recalculate_network_button.setEnabled(bool(network_id))
        self.edit_fittings_button.setEnabled(bool(network_id))
        relationship_payload = current.data(0, Qt.UserRole + 1)
        self.confirm_mapping_button.setEnabled(
            isinstance(relationship_payload, Mapping)
            and bool(relationship_payload.get("can_resolve"))
        )
        self.remove_mapping_button.setEnabled(
            isinstance(relationship_payload, Mapping)
            and bool(relationship_payload.get("can_remove"))
        )
        self.map_return_button.setEnabled(
            isinstance(payload, Mapping)
            and bool(payload.get("return_grille_id"))
            and bool(self._available_return_mapping_choices(payload))
        )

    def _confirm_selected_relationship(self) -> None:
        item = self.network_tree.currentItem()
        if item is None:
            return
        payload = item.data(0, Qt.UserRole + 1)
        if isinstance(payload, Mapping) and payload.get("can_resolve"):
            self.relationship_resolution_requested.emit(
                str(payload.get("relationship_id") or "")
            )


    def _edit_selected_return_pressure(self) -> None:
        item = self.network_tree.currentItem()
        if item is None or item.text(1) != "MAPPED":
            return
        record = item.data(0, Qt.UserRole + 1)
        if not isinstance(record, Mapping):
            return
        current = record.get("pressure_loss_inwg")
        value, accepted = QInputDialog.getDouble(
            self,
            "Edit Return Terminal Pressure Loss",
            f"Return pressure loss for {record.get('return_grille_id')} (in.w.g.):",
            float(current) if current is not None else 0.0,
            0.0,
            10.0,
            4,
        )
        if not accepted:
            return
        source, accepted = QInputDialog.getItem(
            self,
            "Return Pressure Evidence",
            "Data source:",
            ["MANUFACTURER", "MEASURED", "CALCULATED", "USER_PROVIDED"],
            0,
            False,
        )
        if not accepted:
            return
        reference, accepted = QInputDialog.getText(
            self, "Return Pressure Evidence", "Source reference (document/page/test ID):"
        )
        if not accepted or not reference.strip():
            return
        revision, accepted = QInputDialog.getText(
            self, "Return Pressure Evidence", "Source revision/date:"
        )
        if not accepted or not revision.strip():
            return
        self.return_pressure_edit_requested.emit(
            str(record.get("system_id") or ""),
            str(record.get("return_grille_id") or ""),
            float(value),
            str(source),
            reference.strip(),
            revision.strip(),
        )

    def _recalculate_selected_network(self) -> None:
        item = self.network_tree.currentItem()
        if item is None:
            return
        network_id = item.data(0, Qt.UserRole + 2)
        if network_id:
            self.network_recalculation_requested.emit(str(network_id))

    def _edit_selected_fittings(self) -> None:
        item = self.network_tree.currentItem()
        if item is None:
            return
        network_id = str(item.data(0, Qt.UserRole + 2) or "").strip()
        networks = self._mapping(self._network_state.get("networks"))
        entry = self._mapping(networks.get(network_id))
        network = self._mapping(entry.get("network"))
        snapshot = self._mapping(entry.get("result_snapshot"))
        provenance = self._mapping(snapshot.get("provenance"))
        calculation_inputs = self._mapping(provenance.get("calculation_inputs"))
        saved = calculation_inputs.get("fittings")
        if not network_id or not network or not isinstance(saved, (list, tuple)):
            QMessageBox.warning(
                self,
                "Fitting Inputs Unavailable",
                "This network has no reproducible calculation-input snapshot. "
                "Re-import or recalculate it with explicit P4 inputs before editing fittings.",
            )
            return
        try:
            from integration.cad_p4_application import _fitting_input_from_dict
            from .fitting.qt_dialog import FittingInputEditorDialog

            fittings = tuple(_fitting_input_from_dict(record) for record in saved)
        except (ImportError, TypeError, ValueError, KeyError) as exc:
            QMessageBox.warning(self, "Fitting Snapshot Invalid", str(exc))
            return
        network_for_editor = deepcopy(dict(network))
        network_result = self._mapping(snapshot.get("network_result"))
        segment_results = self._mapping_by_id(
            network_result.get("segments"), "segment_id"
        )
        for segment in network_for_editor.get("segments", ()):
            if not isinstance(segment, dict):
                continue
            result = segment_results.get(str(segment.get("segment_id") or ""))
            if result and result.get("calculated_airflow_cfm") is not None:
                segment["airflow_cfm"] = result.get("calculated_airflow_cfm")
        dialog = FittingInputEditorDialog(network_for_editor, fittings, parent=self)
        if dialog.exec() == QDialog.Accepted:
            self.fitting_inputs_edit_requested.emit(network_id, dialog.fittings)



    def _available_return_mapping_choices(
        self, record: Mapping[str, Any]
    ) -> dict[str, tuple[str, ...]]:
        """List only RETURN networks/terminals explicitly compatible with this grille."""
        networks = self._mapping(self._network_state.get("networks"))
        system_id = str(record.get("system_id") or "")
        room_id = str(record.get("project_room_id") or "")
        used = {
            (str(item.get("network_id") or ""), str(item.get("terminal_id") or ""))
            for item in self._network_state.get("return_terminals", [])
            if isinstance(item, Mapping)
            and item is not record
            and item.get("network_id")
            and item.get("terminal_id")
        }
        choices: dict[str, tuple[str, ...]] = {}
        for network_id, entry in networks.items():
            if not isinstance(entry, Mapping):
                continue
            if str(entry.get("system_id") or "") != system_id:
                continue
            if record.get("network_id") and str(network_id) != str(record.get("network_id")):
                continue
            network = self._mapping(entry.get("network"))
            if str(network.get("network_type") or "").upper() != "RETURN":
                continue
            terminals = self._mapping_by_id(network.get("terminals"), "terminal_id")
            available = tuple(sorted(
                terminal_id
                for terminal_id, terminal in terminals.items()
                if str(terminal.get("room_id") or "") == room_id
                and (
                    not record.get("terminal_id")
                    or terminal_id == str(record.get("terminal_id"))
                )
                and (str(network_id), terminal_id) not in used
            ))
            if available:
                choices[str(network_id)] = available
        return choices

    def _remove_selected_relationship(self) -> None:
        item = self.network_tree.currentItem()
        if item is None:
            return
        payload = item.data(0, Qt.UserRole + 1)
        if isinstance(payload, Mapping) and payload.get("can_remove"):
            self.relationship_removal_requested.emit(
                str(payload.get("relationship_id") or "")
            )

    def _map_selected_return_grille(self) -> None:
        item = self.network_tree.currentItem()
        if item is None:
            return
        record = item.data(0, Qt.UserRole + 1)
        if not isinstance(record, Mapping):
            return
        choices = self._available_return_mapping_choices(record)
        if not choices:
            self.details.setPlainText(
                str(item.data(0, Qt.UserRole) or item.text(0))
                + "\nNo RETURN network terminal is available for this system and canonical room."
            )
            return
        network_ids = sorted(choices)
        network_id, accepted = QInputDialog.getItem(
            self, "Map Return Grille", "RETURN network:", network_ids, 0, False
        )
        if not accepted or not network_id:
            return
        terminal_ids = choices.get(network_id, ())
        terminal_id, accepted = QInputDialog.getItem(
            self, "Map Return Grille", "Canonical return terminal:", list(terminal_ids), 0, False
        )
        if not accepted or not terminal_id:
            return
        self.return_mapping_requested.emit(
            str(record.get("system_id") or ""),
            str(record.get("return_grille_id") or ""),
            str(network_id),
            str(terminal_id),
        )

    def _edit_selected_return_airflow(self) -> None:
        item = self.network_tree.currentItem()
        if item is None or item.text(1) != "MAPPED":
            return
        record = item.data(0, Qt.UserRole + 1)
        if not isinstance(record, Mapping):
            return
        current_flow = record.get("return_airflow_cfm")
        if current_flow is None:
            return
        value, accepted = QInputDialog.getDouble(
            self,
            "Edit Return Airflow",
            f"Return airflow for {record.get('return_grille_id')} (CFM):",
            float(current_flow),
            0.1,
            1000000.0,
            1,
        )
        if accepted:
            self.return_airflow_edit_requested.emit(
                str(record.get("system_id") or ""),
                str(record.get("return_grille_id") or ""),
                float(value),
            )
