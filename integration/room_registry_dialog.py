"""Project-level registry review and explicit source-mapping dialog."""
from __future__ import annotations

import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QTextEdit,
    QVBoxLayout,
)

from room_engineering import RoomEngineering, match_rooms


class RoomRegistryDialog(QDialog):
    """Review canonical rooms and explicitly confirm/reject HAP mappings."""

    HEADERS = (
        "System", "English name", "Canonical ID", "Source", "Geometry revision",
        "Validation", "Ceiling Height", "Approval", "Stale",
    )

    def __init__(self, parent, service, hap_rooms=(), *, project_key=None,
                 source_identity=None, source_revision=None):
        super().__init__(parent)
        self.service = service
        self.hap_rooms = tuple(hap_rooms or ())
        self.project_key = project_key
        self.source_identity = source_identity
        self.source_revision = source_revision
        self.last_sync_result = None
        self.setWindowTitle("Project Room Registry")
        self.resize(1320, 820)
        root = QVBoxLayout(self)
        root.addWidget(QLabel(
            "Canonical project rooms are the source of truth. Matching suggestions are not links; "
            "confirm every source association explicitly."))
        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.table, 3)

        self.counts = QLabel()
        self.counts.setWordWrap(True)
        root.addWidget(self.counts)
        self.details = QTextEdit()
        self.details.setReadOnly(True)
        self.details.setMinimumHeight(170)
        root.addWidget(self.details, 2)

        form = QFormLayout()
        self.hap_combo = QComboBox()
        self.hap_combo.addItem("Select a HAP room…", None)
        for index, room in enumerate(self.hap_rooms):
            label = (f"{room.room_name} | {room.system_id or 'No system'} | "
                     f"{room.room_id} | {room.validation_status}")
            self.hap_combo.addItem(label, index)
        form.addRow("HAP source room", self.hap_combo)
        self.actor = QLineEdit("Reviewer")
        form.addRow("Reviewer", self.actor)
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("Required: explain the mapping or approval decision")
        form.addRow("Audit reason", self.reason)
        root.addLayout(form)
        self.match_hint = QLabel("Select a canonical room and HAP source to review match evidence.")
        self.match_hint.setWordWrap(True)
        root.addWidget(self.match_hint)

        actions = QHBoxLayout()
        self.confirm_mapping = QPushButton("Confirm HAP mapping")
        self.reject_mapping = QPushButton("Reject proposed HAP mapping")
        self.revalidate = QPushButton("Revalidate current room")
        self.approve = QPushButton("Approve for calculation")
        self.reject_approval = QPushButton("Reject approval")
        self.close_button = QPushButton("Close")
        for button in (self.confirm_mapping, self.reject_mapping, self.revalidate,
                       self.approve, self.reject_approval, self.close_button):
            actions.addWidget(button)
        root.addLayout(actions)
        self.table.itemSelectionChanged.connect(self._refresh_details)
        self.hap_combo.currentIndexChanged.connect(self._refresh_details)
        self.confirm_mapping.clicked.connect(self._confirm_hap)
        self.reject_mapping.clicked.connect(self._reject_hap)
        self.revalidate.clicked.connect(self._revalidate)
        self.approve.clicked.connect(self._approve)
        self.reject_approval.clicked.connect(self._reject_approval)
        self.close_button.clicked.connect(self.accept)
        self.refresh()

    def refresh(self):
        rooms = self.service.list_all_rooms()
        self.table.setRowCount(len(rooms))
        pending = stale = invalid = missing_height = 0
        for row_index, room in enumerate(rooms):
            relation = self.service.relationship(room.room_id)
            mappings = relation.get("source_mappings") or {}
            hap = mappings.get("hap") or {}
            approval = relation.get("approval") or {}
            is_stale = bool(relation.get("stale_reasons")) or (
                hap.get("status") == "confirmed"
                and hap.get("geometry_revision") != room.geometry_revision)
            is_invalid = room.validation_status not in {"valid", "passed"}
            is_pending = hap.get("status") != "confirmed"
            is_missing_height = room.ceiling_height_m is None
            stale += int(is_stale)
            invalid += int(is_invalid)
            pending += int(is_pending)
            missing_height += int(is_missing_height)
            height_label = (
                "Missing" if is_missing_height
                else f"{float(room.ceiling_height_m):.2f} m"
            )
            values = (
                room.system_id, room.name, room.room_id, room.source,
                str(room.geometry_revision), room.validation_status, height_label,
                approval.get("state", "IMPORTED"), "Yes" if is_stale else "No",
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if column == 2:
                    item.setData(Qt.UserRole, room.room_id)
                self.table.setItem(row_index, column, item)
        invalid_hap = [room for room in self.hap_rooms
                       if not self._valid_name(room.room_name)]
        unmatched_hap = [room for room in self.hap_rooms
                         if not self._mapped_hap_id(self._hap_source_id(room))]
        self.counts.setText(
            f"Canonical rooms: {len(rooms)} | Pending HAP mapping: {pending} | "
            f"Invalid canonical validation: {invalid} | Missing ceiling height: {missing_height} | "
            f"Stale: {stale} | Invalid HAP names: {len(invalid_hap)} | "
            f"Unmatched HAP rooms: {len(unmatched_hap)}. "
            "Duplicate geometry is rejected during CAD acceptance; duplicate HAP source IDs "
            "are flagged by the matching service.")
        if rooms:
            self.table.selectRow(0)
        else:
            self.details.setPlainText("No canonical rooms are registered in this project.")
        self._refresh_details()

    @staticmethod
    def _valid_name(value):
        from room_engineering.matching import is_valid_english_name
        return is_valid_english_name(value)

    def _mapped_hap_id(self, hap_id):
        return any(
            (self.service.relationship(room.room_id).get("source_mappings") or {})
            .get("hap", {}).get("source_id") == hap_id
            and (self.service.relationship(room.room_id).get("source_mappings") or {})
            .get("hap", {}).get("status") == "confirmed"
            for room in self.service.list_all_rooms())

    @staticmethod
    def _hap_source_id(hap):
        return str(
            (hap.extraction_metadata or {}).get("hap_source_identity")
            or hap.room_id or ""
        ).strip()

    def _selected_room(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        room_id = self.table.item(row, 2).data(Qt.UserRole)
        return next((room for room in self.service.list_all_rooms()
                     if room.room_id == room_id), None)

    def _selected_hap(self):
        index = self.hap_combo.currentData()
        return self.hap_rooms[index] if isinstance(index, int) else None

    def _refresh_details(self, *_):
        room = self._selected_room()
        hap = self._selected_hap()
        if room is None:
            return
        relationship = self.service.relationship(room.room_id)
        candidates = []
        if hap is not None and self._valid_name(hap.room_name):
            canonical = [RoomEngineering(room_id=item.room_id, room_name=item.name,
                                         system_id=item.system_id)
                         for item in self.service.list_all_rooms()]
            match = match_rooms([hap], canonical)[0]
            candidates.append({
                "hap_room_id": hap.room_id,
                "suggested_canonical_id": match.application_room_id,
                "status": str(match.status), "confidence": match.confidence,
                "reason": match.reason, "reason_codes": list(match.reasons),
                "candidate_ids": list(match.candidates),
            })
            self.match_hint.setText(
                f"Suggestion only — {match.status}; confidence {match.confidence:.2f}; "
                f"{match.reason} Candidate IDs: {', '.join(match.candidates) or 'none'}. "
                "No mapping is created until you confirm it.")
        elif hap is not None:
            self.match_hint.setText(
                "INVALID_NAME: this HAP room cannot be matched. Replace its name explicitly "
                "with English in the source record before mapping.")
        else:
            self.match_hint.setText("Select a HAP room to review deterministic match evidence.")
        payload = {
            "canonical_room": {
                "id": room.room_id, "name": room.name, "system_id": room.system_id,
                "source": room.source, "drawing": room.source_drawing,
                "source_identifiers": dict(room.source_identifiers),
                "geometry_revision": room.geometry_revision,
                "validation_status": room.validation_status,
                "area_m2": room.area_m2, "perimeter_m": room.perimeter_m,
                "ceiling_height_m": room.ceiling_height_m,
                "metadata": dict(room.metadata),
            },
            "matching_suggestion": candidates,
            "relationships": relationship,
        }
        self.details.setPlainText(json.dumps(payload, indent=2, ensure_ascii=True, default=str))
        hap_mapping = (relationship.get("source_mappings") or {}).get("hap", {})
        engineering = relationship.get("engineering") or {}
        self.approve.setEnabled(
            hap_mapping.get("status") == "confirmed"
            and engineering.get("validation_status") == "passed"
            and not relationship.get("stale_reasons"))

    def _audit(self):
        actor, reason = self.actor.text().strip(), self.reason.text().strip()
        if not actor or not reason:
            raise ValueError("Enter a reviewer and a non-empty audit reason.")
        return actor, reason

    def _confirm_hap(self):
        room, hap = self._selected_room(), self._selected_hap()
        if room is None or hap is None:
            return
        try:
            if not str(self.source_identity or "").strip():
                raise ValueError("Current HAP source identity is unavailable; mapping was not saved.")
            if (not isinstance(self.source_revision, int)
                    or isinstance(self.source_revision, bool)
                    or self.source_revision < 0):
                raise ValueError("Current HAP source revision is unavailable; mapping was not saved.")
            actor, reason = self._audit()
            from integration.hap_room_synchronization import (
                HapRoomMapping, HapRoomSynchronizationRequest,
                synchronize_hap_rooms,
            )
            mapping = HapRoomMapping(
                source_room_id=self._hap_source_id(hap),
                project_room_id=room.room_id,
                source_revision=self.source_revision,
                actor=actor,
                reason=reason,
            )
            self.last_sync_result = synchronize_hap_rooms(
                self.service,
                HapRoomSynchronizationRequest(
                    rooms=self.hap_rooms, mappings=(mapping,),
                    source_identity=self.source_identity,
                    project_key=self.service.project_key,
                    source_revision=self.source_revision,
                ),
            )
        except (KeyError, TypeError, ValueError) as exc:
            QMessageBox.warning(self, "Mapping not saved", str(exc))
            return
        self.reason.clear()
        self.refresh()

    def _reject_hap(self):
        room, hap = self._selected_room(), self._selected_hap()
        if room is None or hap is None:
            return
        try:
            actor, reason = self._audit()
            self.service.reject_source_mapping(
                room.room_id, "hap", self._hap_source_id(hap),
                actor=actor, reason=reason)
        except (KeyError, TypeError, ValueError) as exc:
            QMessageBox.warning(self, "Mapping rejection not saved", str(exc))
            return
        self.reason.clear()
        self.refresh()

    def _revalidate(self):
        room = self._selected_room()
        if room is None:
            return
        try:
            actor, reason = self._audit()
            self.service.validate_current(room.room_id, actor=actor, reason=reason)
        except (KeyError, TypeError, ValueError) as exc:
            QMessageBox.warning(self, "Revalidation failed", str(exc))
            return
        self.reason.clear()
        self.refresh()

    def _approve(self):
        room = self._selected_room()
        if room is None:
            return
        try:
            actor, reason = self._audit()
            self.service.approve(room.room_id, actor=actor, reason=reason)
        except (KeyError, TypeError, ValueError) as exc:
            QMessageBox.warning(self, "Approval failed", str(exc))
            return
        self.reason.clear()
        self.refresh()

    def _reject_approval(self):
        room = self._selected_room()
        if room is None:
            return
        try:
            actor, reason = self._audit()
            self.service.reject_approval(room.room_id, actor=actor, reason=reason)
        except (KeyError, TypeError, ValueError) as exc:
            QMessageBox.warning(self, "Approval rejection failed", str(exc))
            return
        self.reason.clear()
        self.refresh()
