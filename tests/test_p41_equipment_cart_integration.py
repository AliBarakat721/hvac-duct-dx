"""P4.1 tests: Equipment selection, cart lifecycle, identity, and rollback."""
from __future__ import annotations

import copy
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from airflow_utils import resolve_diffuser_airflow
from equipment_selection.persistence import ConfirmedSelection
from integration.equipment_cart_integration import (
    EquipmentCartError,
    ProjectEquipmentContext,
    confirm_equipment_selection,
    remove_equipment_selection,
    replace_equipment_selection,
    replace_outdoor_unit,
    require_confirmed_cart_item,
    stage_cart_equipment,
)
from integration.dependency_invalidation import default_dependency_graph
from integration.project_relationships import (
    ProjectRelationship,
    ProjectRelationshipRegistry,
    RelationshipSource,
    RelationshipStatus,
    RelationshipType,
)
from integration.project_room_service import ProjectRoomService, RoomCandidate
from integration.referential_integrity import validate_project_relationships
from project_components import OutdoorUnitPlacement
from project_persistence import (
    create_project_document,
    load_project,
    restore_project_components,
    restore_project_relationships,
    restore_project_state,
    restore_room_registry,
    restore_selections,
    save_project,
)
from room_engineering import RoomEngineering


SQUARE = ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0))


def _approved_room_service(project_key="PROJ-1", system_id="SYS-1", name="Main Office", hap_id="HAP-1"):
    service = ProjectRoomService()
    service.set_project_context(project_key)
    room = service.accept(
        system_id,
        [RoomCandidate("CAD-1", name, SQUARE, source_drawing="plan.dxf", source_identifiers={"handle": "H1"})],
    ).accepted[0]
    hap = RoomEngineering(
        room_id=hap_id, room_name=name, system_id=system_id, validation_status="passed",
    )
    service.confirm_source_mapping(
        room.room_id, "hap", hap.room_id, source_name=hap.room_name,
        source_system_id=system_id, actor="Reviewer", reason="HAP mapped",
        engineering=hap.to_dict(),
    )
    service.approve(room.room_id, actor="Reviewer", reason="Ready for engineering")
    return service, room


def _ctx(service=None, project_key="PROJ-1"):
    return ProjectEquipmentContext(
        cart={},
        confirmed_selections={},
        project_components={"outdoor_units": []},
        project_relationships=ProjectRelationshipRegistry.empty(project_key=project_key),
        project_room_service=service or ProjectRoomService(),
        unified_dependencies=default_dependency_graph(),
        project_key=project_key,
    )


def _selection(
    room_id: str,
    system_id: str = "SYS-1",
    *,
    selection_id: str = "SEL-1",
    equipment_id: str = "EQ-1",
    model: str = "53QDMT60-518",
    catalog_airflow_cfm: float | None = 992.0,
    required_airflow_cfm: float | None = 396.0,
) -> ConfirmedSelection:
    return ConfirmedSelection(
        selection_id=selection_id,
        room_id=room_id,
        room_name="Main Office",
        system_id=system_id,
        quantity=1,
        catalog_id="qdmt",
        catalog_version="1",
        catalog_name="QDMT",
        catalog_sha256="sha256-qdmt",
        manufacturer="Carrier",
        model=model,
        equipment_id=equipment_id,
        category="duct_split",
        required_total_capacity_btuh=14000.0,
        required_sensible_capacity_btuh=10500.0,
        required_heating_capacity_btuh=None,
        required_airflow_cfm=required_airflow_cfm,
        catalog_total_capacity_btuh=45920.0,
        catalog_sensible_capacity_btuh=36075.0,
        catalog_airflow_cfm=catalog_airflow_cfm,
        catalog_max_esp_inwg=0.4,
        available_esp_inwg=0.04,
        status="compatible_with_warnings",
        warnings=(),
        ranking_explanation="Test candidate",
        policy_version="phase3-policy-1",
        confirmed_at_utc="2026-12-08T00:00:00Z",
        confirmed_by="user",
        design_conditions={"required_esp_inwg": 0.04, "outdoor_db_c": 43},
        catalog_record={
            "indoor_model": "42QDMT60-718",
            "outdoor_model": "38QDMT60-518",
            "nominal_class_kbtu": 60,
            "fan_speed": "Medium",
        },
    )


def _settings():
    return {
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
    }


def test_unconfirmed_cart_item_does_not_become_confirmed_and_is_blocked():
    service, room = _approved_room_service()
    ctx = _ctx(service)
    staged = stage_cart_equipment(ctx, "SYS-1", {
        "model": "53QDMT60-518",
        "rated_capacity": 45920.0,
        "catalog_airflow_cfm": 992.0,
        "cfm": 396.0,
        "airflow_unit": "CFM",
    })

    assert staged["selection_confirmed"] is False
    assert ctx.confirmed_selections == {}
    assert ctx.project_relationships.relationships == ()

    resolved = resolve_diffuser_airflow(staged)
    assert resolved["diffuser_design_airflow_cfm"] is None
    assert resolved["airflow_provenance"] == "unconfirmed_equipment_selection"

    with pytest.raises(EquipmentCartError, match="unconfirmed temporary cart item"):
        require_confirmed_cart_item(staged)


def test_confirm_registers_identities_airflow_contract_and_indoor_outdoor_links():
    service, room = _approved_room_service()
    ctx = _ctx(service)
    outdoor = OutdoorUnitPlacement(component_id="ODU-1", x_m=10.0, y_m=2.0)
    sel = _selection(room.room_id, "SYS-1")

    res = confirm_equipment_selection(
        ctx, sel, indoor_unit_id="IDU-1", outdoor_unit=outdoor,
    )

    assert res["indoor_unit_id"] == "IDU-1"
    assert res["outdoor_component_id"] == "ODU-1"
    cart_item = ctx.cart["SYS-1"]
    assert cart_item["selection_confirmed"] is True
    assert cart_item["confirmed_selection_id"] == "SEL-1"
    assert cart_item["equipment_id"] == "EQ-1"
    assert cart_item["indoor_unit_id"] == "IDU-1"
    assert cart_item["outdoor_component_id"] == "ODU-1"
    assert cart_item["canonical_room_id"] == room.room_id
    assert cart_item["catalog_airflow_cfm"] == pytest.approx(992.0)
    assert cart_item["selected_operating_airflow_cfm"] == pytest.approx(992.0)
    assert cart_item["required_airflow_cfm"] == pytest.approx(396.0)
    assert cart_item["airflow_unit"] == "CFM"
    assert cart_item["available_unit_cfm_status"] == "unverified_catalog_point"
    assert cart_item["airflow_provenance"] == "missing_catalog_point_approval"
    assert cart_item["esp_provenance"] == "UNAVAILABLE"
    assert require_confirmed_cart_item(cart_item, confirmed_selections=ctx.confirmed_selections, require_confirmed=True) == pytest.approx(992.0)

    assert ctx.project_components["outdoor_units"][0]["connected_indoor_unit_ids"] == ["IDU-1"]
    room_rels = ctx.project_relationships.for_room(room.room_id)
    assert any(r.relationship_type is RelationshipType.ROOM_INDOOR_UNIT and r.indoor_unit_id == "IDU-1" for r in room_rels)
    out_rels = ctx.project_relationships.for_component("ODU-1")
    assert any(r.relationship_type is RelationshipType.OUTDOOR_INDOOR_UNIT and r.indoor_unit_id == "IDU-1" for r in out_rels)

    report = validate_project_relationships(
        ctx.project_relationships,
        project_key="PROJ-1",
        project_rooms=service,
        project_components=ctx.project_components,
    )
    assert report.is_valid


def test_confirmation_preserves_legacy_persisted_room_unit_relationship_id():
    service, room = _approved_room_service()
    ctx = _ctx(service)
    legacy = ProjectRelationship(
        relationship_id="legacy-room-unit-id",
        relationship_type=RelationshipType.ROOM_INDOOR_UNIT,
        status=RelationshipStatus.RESOLVED,
        source=RelationshipSource.MANUAL,
        room_id=room.room_id,
        indoor_unit_id="IDU-1",
        system_id="SYS-1",
        actor="user",
        reason="Restored from a saved project",
    )
    ctx.project_relationships = ProjectRelationshipRegistry(
        (legacy,),
        project_key="PROJ-1",
    )

    confirm_equipment_selection(
        ctx,
        _selection(room.room_id, "SYS-1"),
        indoor_unit_id="IDU-1",
    )

    room_links = [
        rel
        for rel in ctx.project_relationships.for_room(room.room_id)
        if rel.relationship_type is RelationshipType.ROOM_INDOOR_UNIT
    ]
    assert len(room_links) == 1
    assert room_links[0].relationship_id == "legacy-room-unit-id"


def test_duplicate_selection_and_missing_airflow_and_bad_outdoor_links_rejected():
    service, room = _approved_room_service()
    ctx = _ctx(service)
    sel = _selection(room.room_id, "SYS-1")
    confirm_equipment_selection(ctx, sel, indoor_unit_id="IDU-1")

    # Duplicate confirmation without replace_existing
    with pytest.raises(EquipmentCartError, match="already exists"):
        confirm_equipment_selection(ctx, _selection(room.room_id, "SYS-1", selection_id="SEL-2"), indoor_unit_id="IDU-1")

    # Missing airflow (cooling capacity must never substitute)
    with pytest.raises(EquipmentCartError, match="no valid positive catalog airflow"):
        confirm_equipment_selection(
            ctx, _selection(room.room_id, "SYS-1", selection_id="SEL-NOFLOW", catalog_airflow_cfm=None),
            replace_existing=True,
        )

    # Unknown connected indoor unit ID on OutdoorUnitPlacement
    bad_outdoor = OutdoorUnitPlacement(
        component_id="ODU-BAD", x_m=1.0, y_m=1.0,
        connected_indoor_unit_ids=("IDU-UNKNOWN",),
    )
    with pytest.raises(EquipmentCartError, match="unknown Indoor Unit"):
        confirm_equipment_selection(
            ctx, _selection(room.room_id, "SYS-1", selection_id="SEL-2"),
            indoor_unit_id="IDU-1", outdoor_unit=bad_outdoor, replace_existing=True,
        )

    # Duplicate connected_indoor_unit_ids
    dup_outdoor = OutdoorUnitPlacement(
        component_id="ODU-DUP", x_m=1.0, y_m=1.0,
        connected_indoor_unit_ids=("IDU-1", "IDU-1"),
    )
    with pytest.raises(EquipmentCartError, match="duplicate connected_indoor_unit_ids"):
        confirm_equipment_selection(
            ctx, _selection(room.room_id, "SYS-1", selection_id="SEL-2"),
            indoor_unit_id="IDU-1", outdoor_unit=dup_outdoor, replace_existing=True,
        )


def test_failed_confirmation_rolls_back_all_project_state():
    service, room = _approved_room_service()
    ctx = _ctx(service)
    confirm_equipment_selection(
        ctx,
        _selection(room.room_id, "SYS-1", selection_id="SEL-ORIG", equipment_id="EQ-ORIG"),
        indoor_unit_id="IDU-ORIG",
        outdoor_unit=OutdoorUnitPlacement("ODU-ORIG", 5.0, 5.0),
    )
    before_cart = copy.deepcopy(ctx.cart)
    before_sels = dict(ctx.confirmed_selections)
    before_comps = copy.deepcopy(ctx.project_components)
    before_rels = ctx.project_relationships.to_dict()
    before_deps = copy.deepcopy(ctx.unified_dependencies)
    before_room_deps = copy.deepcopy(service.dependency_state(room.room_id))

    with pytest.raises(EquipmentCartError):
        confirm_equipment_selection(
            ctx,
            _selection(room.room_id, "SYS-1", selection_id="SEL-FAIL", equipment_id="EQ-FAIL"),
            indoor_unit_id="IDU-NEW",
            outdoor_unit=OutdoorUnitPlacement("ODU-BAD", 1.0, 1.0, connected_indoor_unit_ids=("MISSING-IDU",)),
            replace_existing=True,
        )

    assert ctx.cart == before_cart
    assert ctx.confirmed_selections == before_sels
    assert ctx.project_components == before_comps
    assert ctx.project_relationships.to_dict() == before_rels
    assert ctx.unified_dependencies == before_deps
    assert service.dependency_state(room.room_id) == before_room_deps


def test_replace_and_remove_update_relationships_and_invalidate_downstream():
    service, room = _approved_room_service()
    ctx = _ctx(service)
    confirm_equipment_selection(
        ctx,
        _selection(room.room_id, "SYS-1", selection_id="SEL-1", equipment_id="EQ-1"),
        indoor_unit_id="IDU-1",
        outdoor_unit=OutdoorUnitPlacement("ODU-1", 5.0, 5.0),
    )
    # Simulate downstream diffuser & duct results on the room
    service.record_dependency(room.room_id, "diffuser", revision=1, input_value={"d": 1}, result_value={"d": 1})
    service.record_dependency(room.room_id, "duct", revision=1, input_value={"n": 1}, result_value={"n": 1})

    # Replace Indoor Unit and selection
    replace_equipment_selection(
        ctx,
        _selection(room.room_id, "SYS-1", selection_id="SEL-2", equipment_id="EQ-2", model="53QDMT36-718", catalog_airflow_cfm=1005.0),
        indoor_unit_id="IDU-2",
        outdoor_component_id="ODU-1",
    )
    assert ctx.cart["SYS-1"]["indoor_unit_id"] == "IDU-2"
    assert ctx.cart["SYS-1"]["catalog_airflow_cfm"] == pytest.approx(1005.0)
    assert ctx.project_components["outdoor_units"][0]["connected_indoor_unit_ids"] == ["IDU-2"]
    assert ctx.project_relationships.for_indoor_unit("IDU-1") == ()
    assert len(ctx.project_relationships.for_indoor_unit("IDU-2")) == 2
    assert service.dependency_state(room.room_id)["diffuser"]["status"] == "STALE"
    assert service.dependency_state(room.room_id)["duct"]["status"] == "STALE"

    # Replace Outdoor Unit atomically
    replace_outdoor_unit(
        ctx, "ODU-1",
        OutdoorUnitPlacement("ODU-2", 8.0, 3.0, connected_indoor_unit_ids=("IDU-2",)),
        system_id="SYS-1",
    )
    assert ctx.cart["SYS-1"]["outdoor_component_id"] == "ODU-2"
    assert ctx.project_relationships.for_component("ODU-1") == ()
    assert len(ctx.project_relationships.for_component("ODU-2")) == 1

    # Remove equipment selection
    removed = remove_equipment_selection(ctx, "SYS-1")
    assert "IDU-2" in removed["removed_indoor_unit_ids"]
    assert "SYS-1" not in ctx.cart
    assert ctx.confirmed_selections == {}
    assert ctx.project_components["outdoor_units"][0]["connected_indoor_unit_ids"] == []
    assert ctx.project_relationships.relationships == ()


def test_save_reopen_preserves_p41_identities_and_legacy_projects_stay_compatible(tmp_path):
    service, room = _approved_room_service()
    ctx = _ctx(service)
    confirm_equipment_selection(
        ctx,
        _selection(room.room_id, "SYS-1"),
        indoor_unit_id="IDU-SAVED",
        outdoor_unit=OutdoorUnitPlacement("ODU-SAVED", 3.0, 4.0),
    )

    doc = create_project_document(
        ctx.cart,
        _settings(),
        systems=[{"system_id": "SYS-1", "name": "SYS-1"}],
        project_name="P4.1 Roundtrip",
        selections=list(ctx.confirmed_selections.values()),
        engineering_data={
            "unified_dependencies": ctx.unified_dependencies,
            "unified_room_registry": service.to_dict(),
            "project_components": ctx.project_components,
            "project_relationships": ctx.project_relationships.to_dict(),
        },
    )
    path = tmp_path / "p41.ductdx"
    save_project(path, doc)
    loaded = load_project(path)

    restored_cart, _, _, _ = restore_project_state(loaded)
    restored_sels = restore_selections(loaded)
    restored_comps = restore_project_components(loaded)
    restored_rels = restore_project_relationships(loaded)
    restored_rooms = ProjectRoomService()
    restored_rooms.restore_dict(restore_room_registry(loaded), project_key="PROJ-1")

    assert restored_cart["SYS-1"]["indoor_unit_id"] == "IDU-SAVED"
    assert restored_cart["SYS-1"]["outdoor_component_id"] == "ODU-SAVED"
    assert restored_cart["SYS-1"]["selection_confirmed"] is True
    assert restored_cart["SYS-1"]["catalog_airflow_cfm"] == pytest.approx(992.0)
    assert restored_sels[0].selection_id == "SEL-1"
    assert restored_comps["outdoor_units"][0]["connected_indoor_unit_ids"] == ["IDU-SAVED"]
    assert len(restored_rels.for_indoor_unit("IDU-SAVED")) == 2
    assert restored_rooms.is_ready_for_calculation(room.room_id)

    # Legacy compatibility: v1/v6 minimal project still loads cleanly
    legacy_doc = create_project_document({}, _settings(), systems=[], project_name="Legacy")
    assert restore_selections(legacy_doc) == []
    assert restore_project_components(legacy_doc) == {"outdoor_units": []}
    assert restore_project_relationships(legacy_doc).relationships == ()
