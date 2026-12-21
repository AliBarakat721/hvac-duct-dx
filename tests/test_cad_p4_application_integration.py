from types import SimpleNamespace

import pytest

from duct_design.engine import DuctDesignOptions
from duct_design.fan.boundary import (
    EQUIPMENT_BOUNDARY_COMPONENT_TYPES,
    FanBoundaryInventory,
    FanEquipmentArrangement,
)
from duct_design.network import NetworkType
from duct_design.network.pressure_analysis import (
    CriticalPathAnalysisResult,
    PressureAnalysisStatus,
    PressureSegmentResult,
    PressureTerminalPath,
)
from duct_design.orchestrator import FanBoundaryInput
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
    CadP4ApplicationResult,
    integrate_cad_network_into_p4,
    recalculate_p4_system,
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


def test_p4_system_recalculation_composes_supply_and_independent_return_fan_budget(monkeypatch):
    ctx = _context()
    ctx.confirmed_selections["EQ-1"] = SimpleNamespace(
        system_id="SYSTEM-1",
        equipment_id="EQ-1",
        available_esp_provenance={
            "status": "VERIFIED_CATALOG_OPERATING_POINT",
            "airflow_cfm": 1000.0,
        },
    )
    supply_network = SimpleNamespace(network_id="SUP-1", network_type=NetworkType.SUPPLY)
    return_network = SimpleNamespace(network_id="RET-1", network_type=NetworkType.RETURN)
    networks = (supply_network, return_network)
    entries = {
        "SUP-1": {"network": {}, "result_snapshot": {}},
        "RET-1": {"network": {}, "result_snapshot": {}},
    }
    boundary = FanBoundaryInput(
        fan_id="FAN-1",
        inlet_reference="fan inlet plane",
        outlet_reference="fan outlet plane",
        inlet_velocity_fpm=0.0,
        outlet_velocity_fpm=0.0,
        boundaries_defined=False,
        inventory=FanBoundaryInventory(
            fan_id="FAN-1",
            arrangement=FanEquipmentArrangement.DRAW_THROUGH,
            inlet_reference="fan inlet plane",
            outlet_reference="fan outlet plane",
            reviewed_component_types=EQUIPMENT_BOUNDARY_COMPONENT_TYPES,
            components=(),
        ),
    )

    def critical(network_id, network_type, airflow, straight, terminal_loss):
        segment = PressureSegmentResult(
            segment_id=f"{network_id}:SEG",
            airflow_cfm=airflow,
            straight_loss_inwg=straight,
            fitting_loss_inwg=0.0,
            total_loss_inwg=straight,
        )
        terminal = PressureTerminalPath(
            terminal_id=f"{network_id}:TERM",
            node_id=f"{network_id}:NODE",
            segment_ids=(segment.segment_id,),
            segment_losses=(segment,),
            straight_loss_inwg=straight,
            fitting_loss_inwg=0.0,
            total_loss_inwg=straight + terminal_loss,
            terminal_pressure_loss_inwg=terminal_loss,
            terminal_pressure_data_source="CALCULATED",
            terminal_pressure_source_reference="Verified test pressure point",
            terminal_pressure_source_revision="fixture-v1",
        )
        return CriticalPathAnalysisResult(
            network_id=network_id,
            network_type=network_type,
            pressure_unit="in.w.g.",
            critical_terminal_id=terminal.terminal_id,
            critical_path_segment_ids=(segment.segment_id,),
            critical_path_pressure_loss_inwg=straight + terminal_loss,
            critical_path_segments=(segment,),
            terminal_paths=(terminal,),
            diagnostics=(),
            status=PressureAnalysisStatus.COMPLETE,
            pressure_budget_complete=True,
        )

    supply_critical = critical("SUP-1", NetworkType.SUPPLY, 1000.0, 0.40, 0.05)
    return_critical = critical("RET-1", NetworkType.RETURN, 770.0, 0.30, 0.04)

    monkeypatch.setattr(
        cad_p4_application,
        "_persisted_networks",
        lambda _state: (networks, {"SUP-1": "SYSTEM-1", "RET-1": "SYSTEM-1"}),
    )
    monkeypatch.setattr(
        cad_p4_application,
        "_saved_calculation_inputs",
        lambda _entry: (DuctDesignOptions(), (), boundary),
    )

    def fake_recalculate(_ctx, state, *, network_id, **_kwargs):
        is_supply = network_id == "SUP-1"
        critical_path = supply_critical if is_supply else return_critical
        airflow = 1000.0 if is_supply else 770.0
        calc = SimpleNamespace(
            critical_path=critical_path,
            network_result=SimpleNamespace(calculated_airflow_cfm=airflow),
        )
        outcome = SimpleNamespace(
            engineering_result=calc,
            dependency_status="CURRENT",
            input_fingerprint=f"{network_id}-fingerprint",
        )
        next_state = dict(state)
        next_state["networks"] = dict(entries)
        return CadP4ApplicationResult(
            network=supply_network if is_supply else return_network,
            outcome=outcome,
            relationships=_ctx.project_relationships,
            p4_state=next_state,
        )

    monkeypatch.setattr(cad_p4_application, "recalculate_p4_network", fake_recalculate)
    result = recalculate_p4_system(
        ctx,
        {"networks": entries},
        network_id="SUP-1",
    )

    assert result is not None
    assert result.fan_result.design_airflow_cfm == pytest.approx(1000.0)
    assert result.fan_result.return_design_airflow_cfm == pytest.approx(770.0)
    assert result.fan_result.supply_pressure_loss_inwg == pytest.approx(0.45)
    assert result.fan_result.return_pressure_loss_inwg == pytest.approx(0.34)
    assert result.fan_result.component_pressure_loss_inwg == pytest.approx(0.79)
    saved = result.p4_state["system_fan_budgets"]["SYSTEM-1"]
    assert saved["supply_network_id"] == "SUP-1"
    assert saved["return_network_id"] == "RET-1"
    assert saved["dependency_status"] == "CURRENT"
