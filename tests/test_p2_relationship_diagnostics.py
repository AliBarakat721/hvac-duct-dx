import pytest

from integration.project_relationships import (
    ProjectRelationshipRegistry,
    RelationshipDiagnostic,
    RelationshipSeverity,
)
from integration.relationship_diagnostics import (
    DiagnosticCategory,
    category_for_code,
    summarize_report,
)
from integration.referential_integrity import validate_project_relationships


def test_categories_preserve_machine_codes_without_double_counting():
    assert category_for_code("duplicate_relationship_id") is DiagnosticCategory.DUPLICATE_ID
    assert (
        category_for_code("stale_cad_geometry_signature") is DiagnosticCategory.STALE_RELATIONSHIP
    )
    assert (
        category_for_code("air_terminal_kind_mismatch") is DiagnosticCategory.ENTITY_TYPE_MISMATCH
    )
    assert category_for_code("missing_network") is DiagnosticCategory.INVALID_ENTITY_REFERENCE


def test_panel_displays_validator_diagnostic_and_canonical_identity_read_only():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QTableWidget
    from duct_design.cad.qt_page import RelationshipDiagnosticsPanel

    app = QApplication.instance() or QApplication([])
    registry = ProjectRelationshipRegistry.empty().with_diagnostics(
        (
            RelationshipDiagnostic(
                code="missing_network",
                severity=RelationshipSeverity.ERROR,
                message="Network NET-1 is unavailable.",
                relationship_id="REL-1",
                entity_id="NET-1",
            ),
        )
    )
    before = registry.to_dict()
    panel = RelationshipDiagnosticsPanel()
    panel.set_context(
        {
            "relationships": registry,
            "project_rooms": (),
            "project_components": {},
        },
        project_token="PROJECT-1",
    )

    report = panel.validate_now()

    assert report is not None
    assert panel.table.rowCount() == 1
    assert panel.table.item(0, 2).text() == "missing_network"
    assert panel.table.item(0, 3).text() == "REL-1"
    assert panel.table.item(0, 4).text() == "NET-1"
    panel.table.selectRow(0)
    assert "Code: missing_network" in panel.details.toPlainText()
    assert "Network NET-1 is unavailable." in panel.details.toPlainText()
    assert registry.to_dict() == before
    assert panel.table.editTriggers() == QTableWidget.NoEditTriggers
    panel.deleteLater()
    app.processEvents()


def test_empty_report_is_clean_and_summary_is_zero():
    report = validate_project_relationships(ProjectRelationshipRegistry.empty())
    summary = summarize_report(report)
    assert report.is_valid
    assert summary.total == 0
    assert summary.diagnostics == ()
