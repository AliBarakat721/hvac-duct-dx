from types import SimpleNamespace

import pytest

from duct_design.engine import DuctDesignOptions
from duct_design.cad.models import (
    CadEntity,
    CadEntityKind,
    CadImport,
    CadNetworkMapping,
    CadTerminalMapping,
    EngineeringCategory,
    LayerMapping,
)
import integration.cad_p4_application as cad_p4_application
from integration.duct_network_integration import DuctNetworkIntegrationError
from integration.cad_p4_application import (
    CadP4ApplicationError,
    integrate_cad_network_into_p4,
)
from integration.cad_relationship_adapters import CadDrawingIdentity
from integration.equipment_cart_integration import ProjectEquipmentContext
from integration.p4_dependency_coordinator import empty_p4_state
from integration.project_relationships import ProjectRelationshipRegistry, RelationshipStatus
from integration.project_room_service import ProjectRoomService


def _inputs(room_id="ROOM-1"):
    cad = CadImport(
        path="drawing.dxf",
        version="AC1027",
        units="inches",
        scale_to_target=1.0,
        target_units="inches",
        entities=(
            CadEntity("DUCT-1", CadEntityKind.LINE, "SUPPLY", ((0.0, 0.0), (10.0, 0.0))),
            CadEntity(
                "TERM-1", CadEntityKind.INSERT, "DIFFUSER", ((10.0, 0.0),), block_name="DIFF"
            ),
        ),
        layers=("SUPPLY", "DIFFUSER"),
    )
    mapping = CadNetworkMapping(
        network_id="NET-1",
        network_type="SUPPLY",
        source_or_sink_coordinate=(0.0, 0.0),
        segment_handles=("DUCT-1",),
        terminal_mappings=(
            CadTerminalMapping(
                handle="TERM-1",
                terminal_id="TERM-1",
                airflow_cfm=100.0,
                node_coordinate=(10.0, 0.0),
                category=EngineeringCategory.DIFFUSER,
                room_id=room_id,
            ),
        ),
    )
    layers = LayerMapping({
        "SUPPLY": EngineeringCategory.SUPPLY_DUCT,
        "DIFFUSER": EngineeringCategory.DIFFUSER,
    })
    return cad, mapping, layers


def _context():
    return ProjectEquipmentContext(
        cart={},
        confirmed_selections={},
        project_components={},
        project_relationships=ProjectRelationshipRegistry.empty(project_key="PROJECT-1"),
        project_room_service=ProjectRoomService(),
        unified_dependencies={},
        project_key="PROJECT-1",
    )


def test_application_handoff_rejects_unassigned_cad_terminal_before_relationship_import():
    cad, mapping, layers = _inputs(room_id=None)
    ctx = _context()
    before = ctx.project_relationships.to_dict()

    with pytest.raises(CadP4ApplicationError, match="no canonical room assignment"):
        integrate_cad_network_into_p4(
            ctx,
            empty_p4_state(),
            cad_import=cad,
            mapping=mapping,
            layer_mapping=layers,
            identity=CadDrawingIdentity("DRAWING-1", "SESSION-1", "rev-1", "fp-1"),
            system_id="SYSTEM-1",
        )

    assert ctx.project_relationships.to_dict() == before


def test_application_handoff_requires_an_explicit_system():
    cad, mapping, layers = _inputs()
    with pytest.raises(CadP4ApplicationError, match="Select a confirmed project system"):
        integrate_cad_network_into_p4(
            _context(),
            empty_p4_state(),
            cad_import=cad,
            mapping=mapping,
            layer_mapping=layers,
            identity=CadDrawingIdentity("DRAWING-1", "SESSION-1", "rev-1", "fp-1"),
            system_id="",
        )


def test_p4_failure_rolls_back_all_mutable_project_context(monkeypatch):
    cad, mapping, layers = _inputs()
    ctx = _context()
    ctx.cart["existing"] = {"equipment_id": "EQ-1"}
    ctx.confirmed_selections["existing"] = "confirmed"
    ctx.project_components["existing"] = [{"component_id": "COMP-1"}]
    ctx.unified_dependencies["existing"] = {"status": "CURRENT"}
    before = {
        "cart": dict(ctx.cart),
        "confirmed_selections": dict(ctx.confirmed_selections),
        "project_components": [dict(row) for row in ctx.project_components["existing"]],
        "relationships": ctx.project_relationships.to_dict(),
        "dependencies": dict(ctx.unified_dependencies),
    }

    def fail_after_relationship_import(working_ctx, *_args, **_kwargs):
        assert any(
            item.relationship_type.value == "room_network"
            for item in working_ctx.project_relationships.relationships
        )
        working_ctx.cart["partial"] = {"equipment_id": "EQ-PARTIAL"}
        working_ctx.confirmed_selections["partial"] = "partial"
        working_ctx.project_components["partial"] = [{"component_id": "COMP-PARTIAL"}]
        working_ctx.unified_dependencies["partial"] = {"status": "STALE"}
        raise DuctNetworkIntegrationError("forced P4 failure after CAD relationship import")

    monkeypatch.setattr(
        cad_p4_application, "run_integrated_duct_network", fail_after_relationship_import
    )
    with pytest.raises(CadP4ApplicationError, match="forced P4 failure"):
        integrate_cad_network_into_p4(
            ctx,
            empty_p4_state(),
            cad_import=cad,
            mapping=mapping,
            layer_mapping=layers,
            identity=CadDrawingIdentity("DRAWING-1", "SESSION-1", "rev-1", "fp-1"),
            system_id="SYSTEM-1",
            options=DuctDesignOptions(),
        )

    assert ctx.cart == before["cart"]
    assert ctx.confirmed_selections == before["confirmed_selections"]
    assert ctx.project_components["existing"] == before["project_components"]
    assert "partial" not in ctx.project_components
    assert ctx.project_relationships.to_dict() == before["relationships"]
    assert ctx.unified_dependencies == before["dependencies"]



def test_changed_cad_relationships_are_staged_for_review_after_atomic_failure(monkeypatch):
    cad, mapping, layers = _inputs()
    ctx = _context()
    original_import = cad_p4_application.import_cad_relationships
    staged = {}

    def import_with_stale_geometry(*args, **kwargs):
        imported = original_import(*args, **kwargs)
        relationship = next(
            item for item in imported.registry.relationships if item.cad_handle
        )
        registry = imported.registry.with_status(
            relationship.relationship_id,
            RelationshipStatus.STALE,
            actor="cad-sync",
            reason="Source CAD geometry changed and requires review.",
            stale_reasons=("source_entity_geometry_changed",),
        )
        staged["registry"] = registry
        return SimpleNamespace(registry=registry)

    def fail_calculation(*_args, **_kwargs):
        raise DuctNetworkIntegrationError("stale CAD relationship requires review")

    monkeypatch.setattr(
        cad_p4_application, "import_cad_relationships", import_with_stale_geometry
    )
    monkeypatch.setattr(
        cad_p4_application, "run_integrated_duct_network", fail_calculation
    )

    with pytest.raises(CadP4ApplicationError, match="stale CAD relationship") as caught:
        integrate_cad_network_into_p4(
            ctx,
            empty_p4_state(),
            cad_import=cad,
            mapping=mapping,
            layer_mapping=layers,
            identity=CadDrawingIdentity("DRAWING-1", "SESSION-1", "rev-2", "fp-2"),
            system_id="SYSTEM-1",
            options=DuctDesignOptions(),
        )

    error = caught.value
    assert error.review_registry is staged["registry"]
    assert error.staged_p4_state["networks"]["NET-1"]["network"]["network_id"] == "NET-1"
    assert error.staged_p4_state["networks"]["NET-1"]["result_snapshot"]["dependency_status"] == "BLOCKED"
    assert error.affected_room_ids == ("ROOM-1",)
    assert error.affected_cad_handles
    assert ctx.project_relationships.relationships == ()


def test_unexpected_p4_failure_rolls_back_context_and_preserves_exception_type(monkeypatch):
    cad, mapping, layers = _inputs()
    ctx = _context()
    before_relationships = ctx.project_relationships.to_dict()
    before_dependencies = dict(ctx.unified_dependencies)

    def fail_unexpectedly(working_ctx, *_args, **_kwargs):
        working_ctx.cart["partial"] = {"equipment_id": "EQ-PARTIAL"}
        working_ctx.unified_dependencies["partial"] = {"status": "STALE"}
        raise RuntimeError("unexpected integration defect")

    monkeypatch.setattr(
        cad_p4_application, "run_integrated_duct_network", fail_unexpectedly
    )
    with pytest.raises(RuntimeError, match="unexpected integration defect"):
        integrate_cad_network_into_p4(
            ctx,
            empty_p4_state(),
            cad_import=cad,
            mapping=mapping,
            layer_mapping=layers,
            identity=CadDrawingIdentity("DRAWING-1", "SESSION-1", "rev-3", "fp-3"),
            system_id="SYSTEM-1",
            options=DuctDesignOptions(),
        )

    assert ctx.cart == {}
    assert ctx.unified_dependencies == before_dependencies
    assert ctx.project_relationships.to_dict() == before_relationships


def test_repository_real_dxf_fixture_is_not_promoted_without_explicit_hvac_mapping():
    from pathlib import Path

    from duct_design.cad.io import import_dxf

    fixture = Path(__file__).parent / "fixtures" / "dxf" / "SchoolProjectEngineersHouse.dxf"
    cad = import_dxf(fixture, target_units="meters")
    mapping = CadNetworkMapping(
        network_id="FIXTURE-UNMAPPED",
        network_type="SUPPLY",
        source_or_sink_coordinate=(0.0, 0.0),
        segment_handles=(),
        terminal_mappings=(),
    )

    with pytest.raises(CadP4ApplicationError, match="At least one confirmed duct centerline"):
        integrate_cad_network_into_p4(
            _context(),
            empty_p4_state(),
            cad_import=cad,
            mapping=mapping,
            layer_mapping=LayerMapping({}),
            identity=CadDrawingIdentity("FIXTURE", "FIXTURE-SESSION", "fixture-revision"),
            system_id="SYSTEM-1",
        )
