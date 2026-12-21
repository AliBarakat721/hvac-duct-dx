"""Explicit editor for confirmed-equipment to canonical-room airflow allocations.

The dialog deliberately accepts already-filtered, authoritative choices from the
application layer. It never accepts free-text IDs or invents room airflow.
"""
from __future__ import annotations

from copy import deepcopy
import math
from typing import Any, Mapping, Sequence

from airflow_utils import convert_airflow, normalize_airflow_unit

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)


class AirflowAllocationDialog(QDialog):
    """Add/edit explicit allocations using confirmed equipment and approved rooms."""

    def __init__(
        self,
        equipment_options: Sequence[Mapping[str, Any]],
        room_options: Sequence[Mapping[str, Any]],
        allocations: Sequence[Mapping[str, Any]] = (),
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Room Airflow Allocation")
        self.setMinimumWidth(760)
        self._equipment = {
            str(item["equipment_id"]): dict(item)
            for item in equipment_options
            if item.get("equipment_id")
        }
        self._rooms: dict[str, dict[str, Any]] = {}
        for item in room_options:
            room_id = str(item.get("project_room_id") or "").strip()
            if not room_id:
                continue
            candidate = dict(item)
            existing = self._rooms.get(room_id)
            if existing is None:
                self._rooms[room_id] = candidate
                continue
            # The application may supply the same canonical room once per
            # confirmed equipment selection. Preserve an exact room-level HAP
            # requirement when another selection contributes only room metadata.
            previous_required = existing.get("required_airflow_cfm")
            candidate_required = candidate.get("required_airflow_cfm")
            if previous_required is not None and candidate_required is not None:
                try:
                    same_requirement = abs(
                        float(previous_required) - float(candidate_required)
                    ) <= 1e-9
                except (TypeError, ValueError):
                    same_requirement = False
                if not same_requirement:
                    raise ValueError(
                        f"Conflicting HAP airflow requirements for canonical room {room_id}."
                    )
            if previous_required is None and candidate_required is not None:
                existing["required_airflow_cfm"] = candidate_required
                existing["hap_source"] = candidate.get("hap_source")
            if str(existing.get("system_id") or "") != str(candidate.get("system_id") or ""):
                raise ValueError(
                    f"Canonical room {room_id} was supplied under conflicting systems."
                )
        self._records = []
        for item in allocations:
            if not isinstance(item, Mapping):
                continue
            record = deepcopy(dict(item))
            try:
                unit = normalize_airflow_unit(record.get("airflow_unit", "CFM"))
                record["allocated_airflow"] = convert_airflow(
                    float(record["allocated_airflow"]), unit, "CFM"
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(
                    "Saved airflow allocation cannot be displayed safely: "
                    f"{exc}"
                ) from exc
            record["airflow_unit"] = "CFM"
            self._records.append(record)
        self._editing_pair: tuple[str, str] | None = None

        root = QVBoxLayout(self)
        root.addWidget(QLabel(
            "Choose confirmed equipment and an approved canonical room. "
            "HAP airflow is shown as the room requirement; allocated airflow "
            "must be explicitly confirmed. Values are in CFM."
        ))
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels([
            "Equipment", "System", "Canonical room", "HAP required", "Allocated", "Revision"
        ])
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        root.addWidget(self.table)
        self.summary_label = QLabel("No airflow allocations entered.")
        self.summary_label.setObjectName("airflowAllocationSummary")
        self.summary_label.setWordWrap(True)
        root.addWidget(self.summary_label)

        form = QFormLayout()
        self.equipment_combo = QComboBox()
        for equipment_id, item in sorted(self._equipment.items()):
            label = (
                f"{item.get('model') or equipment_id} · "
                f"{item.get('system_id') or 'Unassigned'} · "
                f"{float(item.get('equipment_airflow_cfm') or 0):g} CFM available"
            )
            self.equipment_combo.addItem(label, equipment_id)
        self.room_combo = QComboBox()
        self.required_label = QLabel("Not available")
        self.required_label.setWordWrap(True)
        self.airflow_spin = QDoubleSpinBox()
        self.airflow_spin.setRange(0.0, 1_000_000.0)
        self.airflow_spin.setDecimals(2)
        self.airflow_spin.setSuffix(" CFM")
        self.airflow_spin.setSpecialValueText("Not entered")
        self.airflow_spin.setValue(0.0)
        self._hap_proposal_applied = False
        self.use_hap_button = QPushButton("Copy HAP value as proposal")
        self.use_hap_button.setToolTip(
            "Copies the source HAP room airflow into the editable field. "
            "It does not create an allocation until Add / Update is clicked."
        )
        airflow_row = QHBoxLayout()
        airflow_row.addWidget(self.airflow_spin)
        airflow_row.addWidget(self.use_hap_button)
        form.addRow("Confirmed equipment", self.equipment_combo)
        form.addRow("Approved canonical room", self.room_combo)
        form.addRow("HAP required airflow", self.required_label)
        form.addRow("Explicit allocated airflow", airflow_row)
        root.addLayout(form)

        actions = QHBoxLayout()
        self.add_button = QPushButton("Add / Update Allocation")
        self.remove_button = QPushButton("Remove Selected")
        actions.addWidget(self.add_button)
        actions.addWidget(self.remove_button)
        root.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        root.addWidget(buttons)

        self.equipment_combo.currentIndexChanged.connect(self._refresh_rooms)
        self.room_combo.currentIndexChanged.connect(self._show_requirement)
        self.use_hap_button.clicked.connect(self._copy_hap_airflow_as_proposal)
        self.airflow_spin.valueChanged.connect(self._on_airflow_value_changed)
        self.add_button.clicked.connect(self._upsert_record)
        self.remove_button.clicked.connect(self._remove_selected)
        self.table.itemSelectionChanged.connect(self._load_selected)
        buttons.accepted.connect(self._accept_if_nonempty)
        buttons.rejected.connect(self.reject)
        self._refresh_rooms()
        self._render_records()

    @property
    def allocations(self) -> tuple[dict[str, Any], ...]:
        return tuple(deepcopy(self._records))

    def _refresh_rooms(self) -> None:
        equipment_id = self.equipment_combo.currentData()
        equipment = self._equipment.get(str(equipment_id), {})
        system_id = str(equipment.get("system_id") or "")
        current = self.room_combo.currentData()
        self.room_combo.blockSignals(True)
        self.room_combo.clear()
        for room_id, room in sorted(self._rooms.items()):
            if str(room.get("system_id") or "") != system_id:
                continue
            self.room_combo.addItem(
                f"{room.get('name') or room_id} · {room_id}", room_id
            )
        if current:
            index = self.room_combo.findData(current)
            if index >= 0:
                self.room_combo.setCurrentIndex(index)
        self.room_combo.blockSignals(False)
        self._show_requirement()

    def _show_requirement(self) -> None:
        # A value entered for the previous room must never silently carry into
        # another canonical room. The HAP action below is an explicit proposal.
        self.airflow_spin.blockSignals(True)
        self.airflow_spin.setValue(0.0)
        self.airflow_spin.blockSignals(False)
        self._hap_proposal_applied = False
        room_id = self.room_combo.currentData()
        room = self._rooms.get(str(room_id), {})
        required = room.get("required_airflow_cfm")
        try:
            required_value = float(required)
        except (TypeError, ValueError):
            required_value = math.nan
        available = math.isfinite(required_value) and required_value > 0
        self.use_hap_button.setEnabled(available)
        if not available:
            self.required_label.setText(
                "Not available from the confirmed HAP room record; no value inferred."
            )
        else:
            self.required_label.setText(
                f"{required_value:,.2f} CFM (HAP source; reference only)"
            )

    def _on_airflow_value_changed(self, _value: float) -> None:
        self._hap_proposal_applied = False

    def _copy_hap_airflow_as_proposal(self) -> None:
        room_id = self.room_combo.currentData()
        room = self._rooms.get(str(room_id), {})
        try:
            required = float(room.get("required_airflow_cfm"))
        except (TypeError, ValueError):
            required = math.nan
        if not math.isfinite(required) or required <= 0:
            self.use_hap_button.setEnabled(False)
            return
        self.airflow_spin.setValue(required)
        self._hap_proposal_applied = True
        self.required_label.setText(
            f"{required:,.2f} CFM (HAP source; copied as proposal, not yet allocated)"
        )

    def _upsert_record(self) -> None:
        equipment_id = str(self.equipment_combo.currentData() or "")
        room_id = str(self.room_combo.currentData() or "")
        equipment = self._equipment.get(equipment_id)
        room = self._rooms.get(room_id)
        if not equipment or not room:
            QMessageBox.warning(
                self, "Allocation unavailable",
                "Select a confirmed equipment unit and an approved canonical room.",
            )
            return
        allocated_airflow = float(self.airflow_spin.value())
        if not math.isfinite(allocated_airflow) or allocated_airflow <= 0:
            QMessageBox.warning(
                self,
                "Airflow required",
                "Enter an explicit allocated airflow greater than 0 CFM. "
                "The HAP requirement is reference data and is not copied automatically.",
            )
            return
        pair = (equipment_id, room_id)
        existing_index = next(
            (i for i, row in enumerate(self._records)
             if (str(row.get("equipment_id")), str(row.get("project_room_id"))) == pair),
            None,
        )
        previous = self._records[existing_index] if existing_index is not None else {}
        required = room.get("required_airflow_cfm")
        record = {
            "equipment_id": equipment_id,
            "project_room_id": room_id,
            "allocated_airflow": allocated_airflow,
            "airflow_unit": "CFM",
            "allocation_source": "user_explicit",
            "allocation_status": "valid",
            "system_id": str(equipment.get("system_id") or ""),
            "indoor_unit_id": equipment.get("indoor_unit_id"),
            "confirmed_selection_id": equipment.get("selection_id"),
            "allocation_revision": int(previous.get("allocation_revision") or 0) + 1,
            "room_required_airflow_cfm": (
                float(required) if required is not None else None
            ),
            "provenance": {
                "hap_source": room.get("hap_source"),
                "hap_source_report": room.get("hap_source_report"),
                "hap_airflow": dict(room.get("hap_airflow_provenance") or {"present": False}),
                "hap_airflow_used_as_proposal": self._hap_proposal_applied,
                "room_source": room.get("room_source"),
                "user_confirmed": True,
            },
        }
        if existing_index is None:
            self._records.append(record)
        else:
            self._records[existing_index] = record
        self._editing_pair = None
        self._render_records()

    def _remove_selected(self) -> None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._records):
            return
        self._records.pop(row)
        self._editing_pair = None
        self._render_records()

    def _load_selected(self) -> None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._records):
            return
        record = self._records[row]
        equipment_index = self.equipment_combo.findData(record.get("equipment_id"))
        if equipment_index >= 0:
            self.equipment_combo.setCurrentIndex(equipment_index)
        room_index = self.room_combo.findData(record.get("project_room_id"))
        if room_index >= 0:
            self.room_combo.setCurrentIndex(room_index)
        self.airflow_spin.setValue(float(record.get("allocated_airflow") or 0.0))
        provenance = record.get("provenance")
        self._hap_proposal_applied = bool(
            isinstance(provenance, Mapping)
            and provenance.get("hap_airflow_used_as_proposal") is True
        )
        self._editing_pair = (
            str(record.get("equipment_id")), str(record.get("project_room_id"))
        )
        self.add_button.setText("Update Selected Allocation")

    def _render_records(self) -> None:
        self.table.setRowCount(len(self._records))
        for row, record in enumerate(self._records):
            equipment = self._equipment.get(str(record.get("equipment_id")), {})
            room = self._rooms.get(str(record.get("project_room_id")), {})
            values = (
                str(equipment.get("model") or record.get("equipment_id")),
                str(record.get("system_id") or ""),
                str(room.get("name") or record.get("project_room_id")),
                "—" if record.get("room_required_airflow_cfm") is None
                else f"{float(record['room_required_airflow_cfm']):,.2f}",
                f"{float(record.get('allocated_airflow') or 0):,.2f}",
                str(record.get("allocation_revision") or 1),
            )
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(value))
        self.table.resizeColumnsToContents()
        self.remove_button.setEnabled(bool(self._records))
        self.add_button.setText("Add / Update Allocation")
        self._update_summary()

    def _update_summary(self) -> None:
        """Show live room variance and equipment capacity without inventing inputs."""
        equipment_totals = {equipment_id: 0.0 for equipment_id in self._equipment}
        room_totals = {room_id: 0.0 for room_id in self._rooms}
        for record in self._records:
            try:
                airflow = float(record.get("allocated_airflow"))
            except (TypeError, ValueError):
                continue
            if not math.isfinite(airflow) or airflow <= 0:
                continue
            equipment_id = str(record.get("equipment_id") or "")
            room_id = str(record.get("project_room_id") or "")
            if equipment_id in equipment_totals:
                equipment_totals[equipment_id] += airflow
            if room_id in room_totals:
                room_totals[room_id] += airflow

        lines = ["Equipment capacity and room airflow reconciliation:"]
        for equipment_id, equipment in sorted(self._equipment.items()):
            allocated = equipment_totals[equipment_id]
            capacity = equipment.get("equipment_airflow_cfm")
            try:
                capacity_value = float(capacity)
            except (TypeError, ValueError):
                capacity_value = None
            label = equipment.get("model") or equipment_id
            if capacity_value is None or not math.isfinite(capacity_value) or capacity_value <= 0:
                lines.append(
                    f"{label}: {allocated:,.2f} CFM allocated; verified equipment airflow unavailable."
                )
                continue
            tolerance = max(1.0, capacity_value * 0.01)
            remaining = capacity_value - allocated
            status = "OVER CAPACITY" if allocated > capacity_value + tolerance else "within capacity"
            lines.append(
                f"{label}: {allocated:,.2f} / {capacity_value:,.2f} CFM; "
                f"{remaining:,.2f} CFM remaining; {status}."
            )

        for room_id, room in sorted(self._rooms.items()):
            allocated = room_totals[room_id]
            required = room.get("required_airflow_cfm")
            room_label = room.get("name") or room_id
            try:
                required_value = float(required) if required is not None else None
            except (TypeError, ValueError):
                required_value = None
            if required_value is None or not math.isfinite(required_value) or required_value <= 0:
                lines.append(
                    f"{room_label}: {allocated:,.2f} CFM allocated; HAP requirement unavailable "
                    "(not inferred)."
                )
                continue
            delta = allocated - required_value
            lines.append(
                f"{room_label}: {allocated:,.2f} CFM allocated vs "
                f"{required_value:,.2f} CFM HAP; variance {delta:+,.2f} CFM."
            )
        self.summary_label.setText("\n".join(lines))

    def _accept_if_nonempty(self) -> None:
        if not self._records:
            QMessageBox.warning(
                self, "No allocations", "Add at least one explicit room airflow allocation."
            )
            return
        self.accept()
