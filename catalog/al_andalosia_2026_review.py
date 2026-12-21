"""Read-only review surface for the Al-Andalosia 2026 diffuser source tables.

The source values are displayed verbatim with their PDF/table/row provenance.
This module does not approve records or enable them for automatic selection.
"""
from __future__ import annotations

from typing import Any

from .al_andalosia_2026 import load_packaged_catalog, validate_dataset
from .review_status import OWNER_REVIEWED_FAMILIES


def load_review_rows() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return source-faithful rows and review metadata for the application UI."""
    dataset, manifest = load_packaged_catalog()
    issues = validate_dataset(dataset, manifest)
    rows = []
    for point in dataset.get("operating_points", []):
        source = point.get("source") or {}
        raw = point.get("raw_values") or {}
        rows.append({
            "family": point.get("family", ""),
            "owner_review_status": (
                "OWNER_REVIEWED"
                if point.get("family") in OWNER_REVIEWED_FAMILIES
                else "PENDING_OWNER_REVIEW"
            ),
            "model": point.get("model_id", ""),
            "variant": point.get("variant", ""),
            "size": raw.get("SIZE", raw.get("Neck Size", raw.get("Neck Size (in)", point.get("size_label", "")))),
            "an": raw.get("An", raw.get("An (ft2)", raw.get("Neck Area (ft2)", point.get("an_value", "")))),
            "ak": raw.get("AK", raw.get("Ak (ft2)", raw.get("Area Factor (ft2)", point.get("ak_value", "")))),
            "neck_velocity": raw.get("Vn", raw.get("Neck Velocity (FPM)", point.get("neck_velocity_value", ""))),
            "airflow": raw.get("CFM", raw.get("Airflow (CFM)", point.get("airflow_value", ""))),
            "velocity_pressure": raw.get("Pv", raw.get("Velocity Pressure (in. w.g.)", raw.get("Velocity Pressure (in.wg)", point.get("velocity_pressure_value", "")))),
            "pressure": raw.get("Pt", raw.get("Total Pressure (in. w.g.)", raw.get("Total pressure drop (in.wg)", point.get("pressure_value", "")))),
            "throw": raw.get("Th", raw.get("Throw (FT)", raw.get("Throw (ft)", point.get("throw_label", "")))),
            "sound": raw.get("NC", point.get("sound_value", "")),
            "pdf": source.get("pdf_filename", ""),
            "pdf_page": source.get("pdf_page", ""),
            "printed_page": source.get("printed_page", ""),
            "table": source.get("table_id", ""),
            "row": source.get("row_id", ""),
            "verification_status": point.get("verification_status", ""),
            "notes": point.get("notes", ""),
            "engineering_diagnostics": " | ".join(
                f"{item.get('parameter_name')}: {item.get('printed_raw_value')} -> "
                f"{item.get('expected_engineering_value')} [{item.get('confidence_level')}] — "
                f"{item.get('notes')}"
                for item in point.get("engineering_diagnostics", [])
            ),
        })
    metadata = {
        "catalog_id": dataset.get("catalog_id", ""),
        "version": dataset.get("version", ""),
        "record_count": len(rows),
        "structural_validation_errors": issues,
        "automatic_selection_approved": dataset.get("automatic_selection_approved") is True,
        "source_data_user_reviewed": all(
            point.get("family") in OWNER_REVIEWED_FAMILIES
            for point in dataset.get("operating_points", [])
        ),
        "source_data_user_reviewed_families": sorted(OWNER_REVIEWED_FAMILIES),
        "source_data_user_reviewed_record_count": sum(
            point.get("family") in OWNER_REVIEWED_FAMILIES
            for point in dataset.get("operating_points", [])
        ),
        "source_data_review_pending_families": sorted({
            point.get("family", "") for point in dataset.get("operating_points", [])
            if point.get("family") not in OWNER_REVIEWED_FAMILIES
        }),
        "source_pdf_count": len(manifest.get("source_documents", [])),
        "source_definition_warnings": [
            note for note in manifest.get("notes", [])
            if "Round CCD Throw-basis source conflict" in note
            or "Round CCD page-5 sound-level table" in note
        ],
        "approval_workflow": [
            "Owner source review: reconcile each transcribed value against the exact controlled PDF revision and preserve source/page/table/row provenance.",
            "Supplier verification: record written manufacturer confirmation for the controlled revision, performance test basis, pressure/acoustic/throw definitions, and resolved discrepancies.",
            "Family engineering approval: record the responsible approver, UTC timestamp, scope, rationale, evidence references, and source-dataset fingerprint.",
            "Automatic-selection release: enable only records whose supplier verification and family-specific engineering approval are explicit; otherwise keep the catalog disabled and explain the blocking reasons.",
        ],
    }
    return rows, metadata


def create_review_dialog(parent=None):
    """Create a searchable, read-only Qt dialog; importing this module stays Qt-free."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit,
        QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
    )

    rows, metadata = load_review_rows()
    dialog = QDialog(parent)
    dialog.setWindowTitle("Al-Andalosia 2026 — Diffuser Data Review")
    dialog.resize(1320, 720)
    layout = QVBoxLayout(dialog)

    approval = (
        "Automatic selection: APPROVED"
        if metadata["automatic_selection_approved"]
        else "Automatic selection: DISABLED — source records are review-only"
    )
    validation = (
        "Structural validation: PASS"
        if not metadata["structural_validation_errors"]
        else f"Structural validation: {len(metadata['structural_validation_errors'])} issue(s)"
    )
    owner_review = (
        f"Owner-reviewed: {metadata['source_data_user_reviewed_record_count']} / "
        f"{metadata['record_count']} records ({', '.join(metadata['source_data_user_reviewed_families'])}); "
        f"pending families: {', '.join(metadata['source_data_review_pending_families']) or 'none'}"
    )
    summary = QLabel(
        f"{metadata['record_count']} source records · {metadata['source_pdf_count']} PDFs · "
        f"{owner_review} · {validation} · {approval}"
    )
    summary.setWordWrap(True)
    layout.addWidget(summary)
    workflow = QLabel(
        "RELEASE WORKFLOW —\n"
        + "\n".join(
            f"{index}. {step}"
            for index, step in enumerate(metadata["approval_workflow"], start=1)
        )
        + "\nThis screen is read-only: source review is not supplier verification or engineering approval."
    )
    workflow.setWordWrap(True)
    layout.addWidget(workflow)
    if metadata["source_definition_warnings"]:
        definition_warnings = QLabel(
            "Source-definition warnings:\n" + "\n".join(metadata["source_definition_warnings"])
        )
        definition_warnings.setWordWrap(True)
        layout.addWidget(definition_warnings)

    filters = QHBoxLayout()
    search = QLineEdit()
    search.setPlaceholderText("Search model, size, raw value, PDF, table, review note or source row…")
    family = QComboBox()
    family.addItem("All families")
    for value in sorted({str(row["family"]) for row in rows if row["family"]}):
        family.addItem(value)
    filters.addWidget(search, 1)
    filters.addWidget(family)
    layout.addLayout(filters)

    headers = [
        "Family", "Model", "Size", "An (ft²)", "AK (ft²)", "Vn (FPM)", "CFM", "Pv (in.w.g.)", "Pt (in.w.g.)", "Th (raw)", "NC (raw)", "Source PDF", "PDF page", "Printed page", "Table", "Source row", "Owner review", "Status", "Review notes", "Engineering diagnostics (not selection values)",
    ]
    table = QTableWidget(0, len(headers), dialog)
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.setAlternatingRowColors(True)
    table.setSortingEnabled(True)
    layout.addWidget(table, 1)

    count = QLabel()
    layout.addWidget(count)

    def refresh():
        query = search.text().strip().casefold()
        selected_family = family.currentText()
        filtered = [
            row for row in rows
            if (selected_family == "All families" or row["family"] == selected_family)
            and (not query or query in " ".join(str(value) for value in row.values()).casefold())
        ]
        table.setSortingEnabled(False)
        table.setRowCount(len(filtered))
        columns = (
            "family", "model", "size", "an", "ak", "neck_velocity", "airflow", "velocity_pressure", "pressure",
            "throw", "sound", "pdf", "pdf_page", "printed_page", "table", "row", "owner_review_status", "verification_status", "notes", "engineering_diagnostics",
        )
        for row_index, row in enumerate(filtered):
            for column_index, key in enumerate(columns):
                item = QTableWidgetItem(str(row.get(key, "")))
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                table.setItem(row_index, column_index, item)
        table.setSortingEnabled(True)
        count.setText(f"Showing {len(filtered)} of {len(rows)} records")

    search.textChanged.connect(refresh)
    family.currentTextChanged.connect(refresh)
    refresh()

    close_button = QPushButton("Close")
    close_button.clicked.connect(dialog.accept)
    footer = QHBoxLayout()
    footer.addStretch(1)
    footer.addWidget(close_button)
    layout.addLayout(footer)
    return dialog
