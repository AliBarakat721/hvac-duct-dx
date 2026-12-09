import pytest

from duct_design.network.models import (
    DuctNetwork,
    DuctNetworkSegment,
    DuctNode,
    DuctTerminal,
    NetworkType,
    NodeType,
)
from duct_design.orchestrator import to_primitive
from integration.project_relationships import (
    ProjectRelationshipRegistry,
    RelationshipDiagnostic,
    RelationshipSeverity,
)
from integration.project_room_service import ProjectRoomService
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


def _network(network_id):
    return DuctNetwork(
        network_id=network_id,
        network_type=NetworkType.SUPPLY,
        nodes=(
            DuctNode(f"{network_id}-SRC", NodeType.SOURCE),
            DuctNode(f"{network_id}-TERM-NODE", NodeType.TERMINAL),
        ),
        segments=(
            DuctNetworkSegment(
                f"{network_id}-SEG",
                f"{network_id}-SRC",
                f"{network_id}-TERM-NODE",
                10.0,
            ),
        ),
        terminals=(
            DuctTerminal(f"{network_id}-TERM", f"{network_id}-TERM-NODE", 100.0),
        ),
        source_node_id=f"{network_id}-SRC",
    )


def test_app_relationship_context_includes_all_persisted_networks_and_drawings(tmp_path):
    from hashlib import sha256
    from types import SimpleNamespace

    import ezdxf
    import main

    network_a = _network("NET-A")
    network_b = _network("NET-B")
    active_network = _network("NET-ACTIVE")
    persisted_sources = []
    for drawing_id, session_id in (("DRAWING-A", "SESSION-A"), ("DRAWING-B", "SESSION-B")):
        source = tmp_path / f"{drawing_id}.dxf"
        document = ezdxf.new("R2013")
        document.header["$INSUNITS"] = 6
        document.modelspace().add_point((1.0, 2.0))
        document.saveas(source)
        fingerprint = sha256(source.read_bytes()).hexdigest()
        persisted_sources.append({
            "drawing_id": drawing_id,
            "session_id": session_id,
            "revision": f"sha256:{fingerprint}",
            "import_fingerprint": fingerprint,
            "source_path": str(source),
        })
    drawing_sources, drawing_contexts = main.App._restore_cad_drawing_sources(
        persisted_sources
    )

    app = main.App.__new__(main.App)
    app._project_path = None
    app.project_relationships = ProjectRelationshipRegistry.empty()
    app.project_room_service = ProjectRoomService()
    app.cart = {}
    app.project_components = {"outdoor_units": []}
    app._p4_state = {
        "networks": {
            "NET-A": {"network": to_primitive(network_a)},
            "NET-B": {"network": to_primitive(network_b)},
        },
    }
    app.cad_page = SimpleNamespace(_network=active_network)
    app._cad_drawing_sources = drawing_sources
    app._cad_drawing_contexts = drawing_contexts

    context = app._relationship_validation_context()

    assert {network.network_id for network in context["networks"]} == {
        "NET-A", "NET-B", "NET-ACTIVE",
    }
    assert {
        (drawing.drawing_id, drawing.session_id)
        for drawing in context["cad_drawings"]
    } == {
        ("DRAWING-A", "SESSION-A"),
        ("DRAWING-B", "SESSION-B"),
    }


def test_persisted_cad_drawings_reload_only_when_fingerprint_matches(tmp_path):
    from hashlib import sha256

    import ezdxf
    import main
    from project_persistence import (
        create_project_document,
        load_project,
        restore_engineering_data,
        save_project,
    )

    source = tmp_path / "source.dxf"
    document = ezdxf.new("R2013")
    document.header["$INSUNITS"] = 6
    document.modelspace().add_point((1.0, 2.0))
    document.saveas(source)
    fingerprint = sha256(source.read_bytes()).hexdigest()
    persisted = [{
        "drawing_id": "DRAWING-1",
        "session_id": "SESSION-1",
        "revision": f"sha256:{fingerprint}",
        "import_fingerprint": fingerprint,
        "source_path": str(source),
    }]

    sources, contexts = main.App._restore_cad_drawing_sources(persisted)

    assert set(sources) == {("DRAWING-1", "SESSION-1")}
    assert set(contexts) == {("DRAWING-1", "SESSION-1")}
    assert contexts[("DRAWING-1", "SESSION-1")].cad_import.path == str(source.resolve())

    app = main.App.__new__(main.App)
    app._cad_drawing_sources = sources
    project = tmp_path / "drawing-contexts.ductdx"
    project_document = create_project_document(
        {},
        {
            "diffuser_application": "Office (Private)",
            "diffuser_type": "Circular (CCD)",
            "diffuser_max_nc": 35.0,
            "diffuser_max_dp_inwg": 0.20,
            "energy_hours_per_year": 2000,
            "energy_tariff": "0.20",
            "energy_currency": "USD",
            "diffuser_room_width_ft": 20.0,
            "diffuser_room_length_ft": 20.0,
            "diffuser_ceiling_height_ft": 10.0,
        },
        systems=[],
        engineering_data={
            "cad_drawing_sources": app._cad_drawing_sources_for_save(),
        },
    )
    save_project(project, project_document)
    reopened_sources = restore_engineering_data(load_project(project))[
        "cad_drawing_sources"
    ]
    assert reopened_sources == persisted
    sources, contexts = main.App._restore_cad_drawing_sources(reopened_sources)
    assert set(contexts) == {("DRAWING-1", "SESSION-1")}

    document.modelspace().add_point((3.0, 4.0))
    document.saveas(source)
    sources, contexts = main.App._restore_cad_drawing_sources(reopened_sources)

    assert set(sources) == {("DRAWING-1", "SESSION-1")}
    assert contexts == {}
