"""Qt workflow for source-bound diffuser-family approval.

The dialog borrows the application's existing writable SQLite connection. It
never creates a second database or treats a user-entered digest as evidence.
"""
from __future__ import annotations

import getpass
import hashlib
from pathlib import Path
import sqlite3
from typing import Any

from .al_andalosia_2026 import load_packaged_catalog
from .approval import CatalogApprovalError, CatalogApprovalLedger


CATALOG_ID = "al_andalosia_air_outlets_2026"


def create_approval_dialog(connection: sqlite3.Connection, parent=None):
    """Create the approval-management dialog over the application's DB connection."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QComboBox,
        QDialog,
        QFileDialog,
        QFormLayout,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QMessageBox,
        QPushButton,
        QTableWidget,
        QTableWidgetItem,
        QTextEdit,
        QVBoxLayout,
    )

    dataset, manifest = load_packaged_catalog()
    archive = manifest.get("source_archive") or {}
    expected_digest = str(archive.get("sha256") or "").strip().lower()
    source_revision = str(
        manifest.get("catalog_version") or dataset.get("version") or ""
    )
    families = sorted({
        str(point.get("family") or "").strip()
        for point in dataset.get("operating_points", [])
        if str(point.get("family") or "").strip()
    })
    actor = getpass.getuser().strip()
    if not actor:
        raise CatalogApprovalError("The current operating-system user could not be identified.")

    ledger = CatalogApprovalLedger(connection)
    dialog = QDialog(parent)
    dialog.setWindowTitle("Al-Andalosia 2026 — Family Approval & Audit Ledger")
    dialog.resize(1180, 820)
    root = QVBoxLayout(dialog)

    identity = QLabel(
        f"Catalog: {CATALOG_ID}    Source revision: {source_revision}\n"
        f"Current operator identity (OS account): {actor}\n"
        "Supplier verification and engineering approval must be performed by "
        "different operating-system accounts."
    )
    identity.setWordWrap(True)
    root.addWidget(identity)

    source_form = QHBoxLayout()
    source_path = QLineEdit()
    source_path.setReadOnly(True)
    source_path.setPlaceholderText("Select the exact original manufacturer ZIP archive…")
    browse_source = QPushButton("Select source ZIP")
    register_source = QPushButton("Verify & Register Source")
    source_form.addWidget(source_path, 1)
    source_form.addWidget(browse_source)
    source_form.addWidget(register_source)
    root.addLayout(source_form)
    source_status = QLabel(
        "Source archive not loaded. Automatic selection remains blocked."
    )
    source_status.setWordWrap(True)
    root.addWidget(source_status)

    family_row = QHBoxLayout()
    family_row.addWidget(QLabel("Diffuser family:"))
    family = QComboBox()
    family.addItems(families)
    family_row.addWidget(family, 1)
    root.addLayout(family_row)

    supplier_box = QFormLayout()
    supplier_name = QLineEdit("Al-Andalosia")
    supplier_reference = QLineEdit()
    supplier_revision = QLineEdit()
    supplier_test_basis = QLineEdit()
    supplier_definitions = QTextEdit()
    supplier_definitions.setPlaceholderText(
        "List confirmed definitions, one per line (e.g. Total Pressure, NC basis, Throw terminal velocity)…"
    )
    supplier_evidence = QLineEdit()
    supplier_evidence.setReadOnly(True)
    supplier_evidence_browse = QPushButton("Choose evidence file…")
    supplier_evidence_row = QHBoxLayout()
    supplier_evidence_row.addWidget(supplier_evidence, 1)
    supplier_evidence_row.addWidget(supplier_evidence_browse)
    supplier_box.addRow("Supplier name", supplier_name)
    supplier_box.addRow("Supplier confirmation reference", supplier_reference)
    supplier_box.addRow("Supplier document revision", supplier_revision)
    supplier_box.addRow("Test / rating basis", supplier_test_basis)
    supplier_box.addRow("Definitions confirmed", supplier_definitions)
    supplier_box.addRow("Supplier evidence", supplier_evidence_row)
    root.addWidget(QLabel("1 — Supplier verification"))
    root.addLayout(supplier_box)
    record_supplier = QPushButton("Record Supplier Verification")
    root.addWidget(record_supplier)

    engineering_box = QFormLayout()
    rationale = QTextEdit()
    rationale.setPlaceholderText(
        "Engineering review scope, applicable definitions, limitations and decision rationale…"
    )
    engineering_evidence = QLineEdit()
    engineering_evidence.setReadOnly(True)
    engineering_evidence_browse = QPushButton("Choose evidence file…")
    engineering_evidence_row = QHBoxLayout()
    engineering_evidence_row.addWidget(engineering_evidence, 1)
    engineering_evidence_row.addWidget(engineering_evidence_browse)
    engineering_box.addRow("Engineering rationale", rationale)
    engineering_box.addRow("Engineering evidence", engineering_evidence_row)
    root.addWidget(QLabel("2 — Independent family engineering approval"))
    root.addLayout(engineering_box)
    approve_family = QPushButton("Approve Family for Automatic Selection")
    root.addWidget(approve_family)

    root.addWidget(QLabel("Family approval status / invalidation history"))
    headers = [
        "Family", "Status", "Supplier", "Supplier verifier", "Engineer approver",
        "Supplier evidence", "Engineering evidence", "Invalidation reason",
        "Automatic selection",
    ]
    table = QTableWidget(0, len(headers), dialog)
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.setAlternatingRowColors(True)
    table.horizontalHeader().setStretchLastSection(True)
    root.addWidget(table, 1)

    audit_status = QLabel()
    audit_status.setWordWrap(True)
    root.addWidget(audit_status)

    selected_source_bytes: bytes | None = None
    selected_source_path: str | None = None

    def evidence_path(widget: QLineEdit) -> tuple[str, ...]:
        value = widget.text().strip()
        if not value:
            raise CatalogApprovalError("A supporting evidence file is required.")
        path = Path(value).expanduser()
        if not path.is_file():
            raise CatalogApprovalError(f"Evidence file does not exist: {path}")
        return (str(path.resolve()),)

    def refresh():
        statuses = ledger.family_statuses(catalog_id=CATALOG_ID, families=families)
        table.setRowCount(len(statuses))
        for row_index, item in enumerate(statuses):
            values = (
                item["family"],
                item["status"],
                item["supplier_name"] or "",
                item["supplier_verified_by"] or "",
                item["approver"] or "",
                "; ".join(item["supplier_evidence"]),
                "; ".join(item["approval_evidence"]),
                item["invalidation_reason"] or "",
                "ELIGIBLE" if item["automatic_selection_eligible"] else "BLOCKED",
            )
            for column_index, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                table.setItem(row_index, column_index, cell)
        table.resizeColumnsToContents()
        source_row = connection.execute(
            "SELECT source_revision, source_sha256, dataset_fingerprint, "
            "length(source_bytes) FROM catalog_source_revision WHERE catalog_id=?",
            (CATALOG_ID,),
        ).fetchone()
        if source_row:
            source_status.setText(
                "Registered source in application DB: "
                f"revision={source_row[0]} · SHA-256={source_row[1]} · "
                f"dataset fingerprint={source_row[2]} · "
                f"stored bytes={source_row[3]} · "
                "the current dataset identity is bound to this archive."
            )
        audit_ok = ledger.verify_audit_chain()
        audit_status.setText(
            f"Audit chain: {'VALID' if audit_ok else 'INVALID — selection must remain blocked'} · "
            f"Events: {len(ledger.audit_events(catalog_id=CATALOG_ID))}"
        )

    def choose_source():
        nonlocal selected_source_bytes, selected_source_path
        path, _ = QFileDialog.getOpenFileName(
            dialog, "Select original manufacturer source ZIP", "",
            "ZIP archives (*.zip);;All files (*)",
        )
        if not path:
            return
        try:
            payload = Path(path).read_bytes()
            digest = hashlib.sha256(payload).hexdigest()
            if not expected_digest or digest != expected_digest:
                raise CatalogApprovalError(
                    "The selected ZIP SHA-256 does not match the source archive "
                    "digest embedded in the catalog manifest. No source was registered."
                )
            selected_source_bytes = payload
            selected_source_path = str(Path(path).resolve())
            source_path.setText(selected_source_path)
            source_status.setText(
                f"Exact source archive verified · {len(payload):,} bytes · SHA-256 {digest}"
            )
            register_source.setEnabled(True)
        except (OSError, CatalogApprovalError) as exc:
            selected_source_bytes = None
            selected_source_path = None
            source_path.clear()
            source_status.setText(f"Source verification failed: {exc}")
            QMessageBox.warning(dialog, "Source verification failed", str(exc))

    def register():
        if selected_source_bytes is None:
            QMessageBox.warning(dialog, "Source required", "Select and verify the exact original ZIP first.")
            return
        try:
            changed = ledger.register_source_revision(
                catalog_id=CATALOG_ID,
                source_revision=source_revision,
                source_bytes=selected_source_bytes,
                dataset=dataset,
                actor=actor,
            )
            source_status.setText(
                "Source registered in the existing application database. "
                + ("Previous approvals were invalidated because the source identity changed."
                   if changed else "Source identity is current; existing approval history was preserved.")
            )
            refresh()
        except (CatalogApprovalError, sqlite3.Error, ValueError) as exc:
            QMessageBox.critical(dialog, "Source registration failed", str(exc))

    def choose_evidence(widget: QLineEdit, title: str):
        path, _ = QFileDialog.getOpenFileName(
            dialog, title, "", "Evidence files (*.pdf *.png *.jpg *.jpeg *.eml *.msg);;All files (*)"
        )
        if path:
            widget.setText(str(Path(path).resolve()))

    def record_supplier():
        if selected_source_bytes is None:
            QMessageBox.warning(dialog, "Source required", "Verify and register the exact source ZIP first.")
            return
        try:
            definitions = tuple(
                line.strip() for line in supplier_definitions.toPlainText().splitlines()
                if line.strip()
            )
            ledger.record_supplier_verification(
                catalog_id=CATALOG_ID,
                family=family.currentText(),
                source_revision=source_revision,
                source_bytes=selected_source_bytes,
                dataset=dataset,
                supplier_name=supplier_name.text(),
                supplier_reference=supplier_reference.text(),
                supplier_revision=supplier_revision.text(),
                test_basis=supplier_test_basis.text(),
                definitions_confirmed=definitions,
                evidence_refs=evidence_path(supplier_evidence),
                actor=actor,
            )
            QMessageBox.information(
                dialog, "Supplier verification recorded",
                "Supplier verification is recorded. Independent engineering approval is still required.",
            )
            refresh()
        except (CatalogApprovalError, sqlite3.Error, ValueError) as exc:
            QMessageBox.warning(dialog, "Supplier verification rejected", str(exc))

    def approve():
        if selected_source_bytes is None:
            QMessageBox.warning(dialog, "Source required", "Verify and register the exact source ZIP first.")
            return
        try:
            ledger.approve_family(
                catalog_id=CATALOG_ID,
                family=family.currentText(),
                source_revision=source_revision,
                source_bytes=selected_source_bytes,
                dataset=dataset,
                approver=actor,
                rationale=rationale.toPlainText(),
                evidence_refs=evidence_path(engineering_evidence),
            )
            QMessageBox.information(
                dialog, "Engineering approval recorded",
                "Family approval recorded against the exact current source and dataset.",
            )
            refresh()
        except (CatalogApprovalError, sqlite3.Error, ValueError) as exc:
            QMessageBox.warning(dialog, "Engineering approval rejected", str(exc))

    browse_source.clicked.connect(choose_source)
    register_source.clicked.connect(register)
    supplier_evidence_browse.clicked.connect(
        lambda: choose_evidence(supplier_evidence, "Select supplier confirmation evidence")
    )
    engineering_evidence_browse.clicked.connect(
        lambda: choose_evidence(engineering_evidence, "Select engineering approval evidence")
    )
    record_supplier.clicked.connect(record_supplier)
    approve_family.clicked.connect(approve)
    family.currentTextChanged.connect(lambda _value: refresh())
    register_source.setEnabled(False)

    footer = QHBoxLayout()
    close_button = QPushButton("Close")
    close_button.clicked.connect(dialog.accept)
    footer.addStretch(1)
    footer.addWidget(close_button)
    root.addLayout(footer)
    refresh()
    return dialog
