"""P4.2 tests: Multi-room and multi-equipment airflow allocation contracts."""
from __future__ import annotations

import math

import pytest

from airflow_utils import convert_airflow
from equipment_selection.persistence import ConfirmedSelection
from integration.airflow_allocation import (
    AirflowAllocationError,
    AirflowAllocationRecord,
    apply_room_airflow_allocations,
    validate_multi_room_allocations,
)
from integration.dependency_invalidation import default_dependency_graph
from integration.cad_relationship_adapters import CadDrawingIdentity
from integration.cad_room_synchronization import (
    CadRoomMapping, CadRoomSynchronization, synchronize_cad_rooms,
)
from duct_design.cad.models import CadEntity, CadEntityKind, CadImport
from integration.equipment_cart_integration import (
    ProjectEquipmentContext,
    confirm_equipment_selection,
    replace_equipment_selection,
)
from integration.project_relationships import ProjectRelationshipRegistry
from integration.project_room_service import ProjectRoomService, RoomCandidate
from project_persistence import (
    create_project_document, load_project, restore_project_relationships,
    restore_project_state, restore_room_registry, restore_selections, save_project,
)
from room_engineering import RoomEngineering


SQ_A = ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0))
SQ_B = ((6.0, 0.0), (10.0, 0.0), (10.0, 4.0), (6.0, 4.0))
SQ_C = ((12.0, 0.0), (16.0, 0.0), (16.0, 4.0), (12.0, 4.0))


def _setup_rooms(project_key="PROJ-1"):
    service = ProjectRoomService()
    service.set_project_context(project_key)
    room_a, room_b = service.accept(
        "SYS-1",
        [
            RoomCandidate("CAD-A", "Office A", SQ_A, source_drawing="p.dxf", source_identifiers={"handle": "A"}),
            RoomCandidate("CAD-B", "Office B", SQ_B, source_drawing="p.dxf", source_identifiers={"handle": "B"}),
        ],
    ).accepted
    room_c = service.accept(
        "SYS-2",
        [RoomCandidate("CAD-C", "Lobby", SQ_C, source_drawing="p.dxf", source_identifiers={"handle": "C"})],
    ).accepted[0]

    for idx, room in enumerate((room_a, room_b, room_c), start=1):
        hap = RoomEngineering(
            room_id=f"HAP-{idx}", room_name=room.name, system_id=room.system_id, validation_status="passed",
        )
        service.confirm_source_mapping(
            room.room_id, "hap", hap.room_id, source_name=hap.room_name,
            source_system_id=room.system_id, actor="Reviewer", reason="Mapped",
            engineering=hap.to_dict(),
        )
        service.approve(room.room_id, actor="Reviewer", reason="Approved")

    ctx = ProjectEquipmentContext(
        cart={},
        confirmed_selections={},
        project_components={"outdoor_units": []},
        project_relationships=ProjectRelationshipRegistry.empty(project_key=project_key),
        project_room_service=service,
        unified_dependencies=default_dependency_graph(),
        project_key=project_key,
    )
    return service, ctx, room_a, room_b, room_c


def _selection(room_id: str, system_id: str, *, sel_id: str, eq_id: str, cfm: float):
    return ConfirmedSelection(
        selection_id=sel_id,
        room_id=room_id,
        room_name=room_id,
        system_id=system_id,
        quantity=1,
        catalog_id="qdmt",
        catalog_version="1",
        catalog_name="QDMT",
        catalog_sha256="sha",
        manufacturer="Carrier",
        model="53QDMT60-518",
        equipment_id=eq_id,
        category="duct_split",
        required_total_capacity_btuh=24000.0,
        required_sensible_capacity_btuh=18000.0,
        required_heating_capacity_btuh=None,
        required_airflow_cfm=cfm,
        catalog_total_capacity_btuh=45920.0,
        catalog_sensible_capacity_btuh=36075.0,
        catalog_airflow_cfm=cfm,
        catalog_max_esp_inwg=0.4,
        available_esp_inwg=0.04,
        status="compatible",
        warnings=(),
        ranking_explanation="ok",
        policy_version="phase3-policy-1",
        confirmed_at_utc="2026-12-08T00:00:00Z",
        confirmed_by="user",
    )


def test_one_equipment_serving_multiple_rooms_valid_and_unallocated_remainder():
    service, ctx, room_a, room_b, _ = _setup_rooms()
    confirm_equipment_selection(
        ctx,
        _selection(room_a.room_id, "SYS-1", sel_id="SEL-1", eq_id="EQ-1", cfm=992.0),
        indoor_unit_id="IDU-1",
        served_room_ids=(room_a.room_id, room_b.room_id),
    )

    report = apply_room_airflow_allocations(
        ctx,
        [
            AirflowAllocationRecord(
                equipment_id="EQ-1", project_room_id=room_a.room_id,
                allocated_airflow=396.0, airflow_unit="CFM", system_id="SYS-1",
                room_required_airflow_cfm=396.0,
            ),
            AirflowAllocationRecord(
                equipment_id="EQ-1", project_room_id=room_b.room_id,
                allocated_airflow=500.0, airflow_unit="CFM", system_id="SYS-1",
                room_required_airflow_cfm=480.0,
            ),
        ],
        expected_rooms_by_equipment={"EQ-1": (room_a.room_id, room_b.room_id)},
    )

    assert report.valid is True
    eq_sum = report.equipment_summaries["EQ-1"]
    assert eq_sum.equipment_total_airflow_cfm == pytest.approx(992.0)
    assert eq_sum.allocated_airflow_cfm == pytest.approx(896.0)
    assert eq_sum.unallocated_airflow_cfm == pytest.approx(96.0)
    assert report.room_summaries[room_a.room_id].allocated_airflow_cfm == pytest.approx(396.0)
    assert report.room_summaries[room_b.room_id].delta_from_required_cfm == pytest.approx(20.0)


def test_cart_equipment_without_indoor_unit_identity_is_blocked():
    service, ctx, room_a, _, _ = _setup_rooms()
    confirm_equipment_selection(
        ctx,
        _selection(room_a.room_id, "SYS-1", sel_id="SEL-1", eq_id="EQ-1", cfm=500.0),
        indoor_unit_id="IDU-1",
    )
    broken_cart = dict(ctx.cart)
    broken_item = dict(broken_cart["SYS-1"])
    broken_item.pop("indoor_unit_id", None)
    broken_cart["SYS-1"] = broken_item
    report = validate_multi_room_allocations(
        [AirflowAllocationRecord("EQ-1", room_a.room_id, 400.0, "CFM", system_id="SYS-1")],
        project_room_service=service,
        confirmed_selections=ctx.confirmed_selections,
        cart=broken_cart,
        project_relationships=ctx.project_relationships,
    )
    assert not report.valid
    assert any(item.code == "missing_indoor_unit_identity" for item in report.diagnostics)


def test_multiple_equipment_serving_one_room():
    service, ctx, room_a, _, _ = _setup_rooms()
    confirm_equipment_selection(
        ctx, _selection(room_a.room_id, "SYS-1", sel_id="SEL-1", eq_id="EQ-1", cfm=600.0),
        indoor_unit_id="IDU-1",
    )
    # Second confirmed equipment registered for the same room/system (different selection key via room/system or multi-unit)
    sel_2 = _selection(room_a.room_id + ":AUX", "SYS-1-AUX", sel_id="SEL-2", eq_id="EQ-2", cfm=500.0)
    ctx.confirmed_selections[sel_2.key] = sel_2

    report = validate_multi_room_allocations(
        [
            AirflowAllocationRecord("EQ-1", room_a.room_id, 400.0, "CFM", system_id="SYS-1"),
            AirflowAllocationRecord("EQ-2", room_a.room_id, 300.0, "CFM", system_id="SYS-1-AUX"),
        ],
        project_room_service=service,
        confirmed_selections=ctx.confirmed_selections,
        cart=ctx.cart,
        project_relationships=ctx.project_relationships,
        project_key="PROJ-1",
        allow_cross_system=True,
    )

    assert report.valid is True
    assert report.room_summaries[room_a.room_id].allocated_airflow_cfm == pytest.approx(700.0)
    assert report.room_summaries[room_a.room_id].equipment_contributions == {
        "EQ-1": pytest.approx(400.0),
        "EQ-2": pytest.approx(300.0),
    }


    # The same room must have one authoritative required-airflow value,
    # regardless of how many confirmed equipment units contribute to it.
    conflicting = validate_multi_room_allocations(
        [
            AirflowAllocationRecord(
                "EQ-1", room_a.room_id, 400.0, "CFM",
                system_id="SYS-1", room_required_airflow_cfm=500.0,
            ),
            AirflowAllocationRecord(
                "EQ-2", room_a.room_id, 300.0, "CFM",
                system_id="SYS-1-AUX", room_required_airflow_cfm=600.0,
            ),
        ],
        project_room_service=service,
        confirmed_selections=ctx.confirmed_selections,
        cart=ctx.cart,
        project_relationships=ctx.project_relationships,
        project_key="PROJ-1",
        allow_cross_system=True,
    )
    assert not conflicting.valid
    assert any(
        item.code == "conflicting_room_required_airflow"
        and item.project_room_id == room_a.room_id
        for item in conflicting.diagnostics
    )


def test_negative_controls_for_allocations():
    service, ctx, room_a, room_b, room_c = _setup_rooms()
    confirm_equipment_selection(
        ctx,
        _selection(room_a.room_id, "SYS-1", sel_id="SEL-1", eq_id="EQ-1", cfm=992.0),
        indoor_unit_id="IDU-1",
        served_room_ids=(room_a.room_id, room_b.room_id),
    )

    # 1. Missing room allocation
    missing = validate_multi_room_allocations(
        [AirflowAllocationRecord("EQ-1", room_a.room_id, 396.0, "CFM", system_id="SYS-1")],
        project_room_service=service, confirmed_selections=ctx.confirmed_selections,
        cart=ctx.cart, project_relationships=ctx.project_relationships,
        expected_rooms_by_equipment={"EQ-1": (room_a.room_id, room_b.room_id)},
    )
    assert not missing.valid
    assert any(d.code == "missing_room_allocation" and d.project_room_id == room_b.room_id for d in missing.diagnostics)

    # Completeness is derived from the confirmed Indoor Unit relationships;
    # callers cannot accidentally bypass it by omitting expected_rooms_by_equipment.
    relationship_derived_missing = validate_multi_room_allocations(
        [AirflowAllocationRecord("EQ-1", room_a.room_id, 396.0, "CFM", system_id="SYS-1")],
        project_room_service=service,
        confirmed_selections=ctx.confirmed_selections,
        cart=ctx.cart,
        project_relationships=ctx.project_relationships,
        project_key="PROJ-1",
    )
    assert not relationship_derived_missing.valid
    assert any(
        d.code == "missing_room_allocation" and d.project_room_id == room_b.room_id
        for d in relationship_derived_missing.diagnostics
    )

    # 2. Unknown project_room_id
    unknown = validate_multi_room_allocations(
        [AirflowAllocationRecord("EQ-1", "UNKNOWN-ROOM", 396.0, "CFM", system_id="SYS-1")],
        project_room_service=service, confirmed_selections=ctx.confirmed_selections,
    )
    assert not unknown.valid
    assert any(d.code == "unknown_project_room_id" for d in unknown.diagnostics)

    # 3. Duplicate allocation record
    dup = validate_multi_room_allocations(
        [
            AirflowAllocationRecord("EQ-1", room_a.room_id, 396.0, "CFM", system_id="SYS-1"),
            AirflowAllocationRecord("EQ-1", room_a.room_id, 200.0, "CFM", system_id="SYS-1"),
        ],
        project_room_service=service, confirmed_selections=ctx.confirmed_selections,
    )
    assert not dup.valid
    assert any(d.code == "duplicate_allocation_record" for d in dup.diagnostics)

    # 4. Zero and negative allocations
    for bad_val in (0.0, -50.0, math.nan, math.inf):
        bad = validate_multi_room_allocations(
            [{"equipment_id": "EQ-1", "project_room_id": room_a.room_id, "allocated_airflow": bad_val, "airflow_unit": "CFM"}],
            project_room_service=service, confirmed_selections=ctx.confirmed_selections,
        )
        assert not bad.valid
        assert any(d.code == "non_positive_airflow" for d in bad.diagnostics)

    # Invalid room-required airflow must be rejected independently of the
    # allocated airflow value.
    for required in (math.nan, math.inf, -100.0, True, "invalid"):
        invalid_required = validate_multi_room_allocations(
            [{
                "equipment_id": "EQ-1", "project_room_id": room_a.room_id,
                "allocated_airflow": 100.0, "airflow_unit": "CFM",
                "room_required_airflow_cfm": required,
            }],
            project_room_service=service,
            confirmed_selections=ctx.confirmed_selections,
            cart=ctx.cart,
            project_relationships=ctx.project_relationships,
        )
        assert not invalid_required.valid
        assert any(d.code == "invalid_required_airflow" for d in invalid_required.diagnostics)

    # 5. Over-capacity allocation (never auto-adjusted!)
    over = validate_multi_room_allocations(
        [
            AirflowAllocationRecord("EQ-1", room_a.room_id, 600.0, "CFM", system_id="SYS-1"),
            AirflowAllocationRecord("EQ-1", room_b.room_id, 500.0, "CFM", system_id="SYS-1"),
        ],
        project_room_service=service, confirmed_selections=ctx.confirmed_selections,
    )
    assert not over.valid
    assert any(d.code == "over_capacity_allocation" and d.equipment_id == "EQ-1" for d in over.diagnostics)

    # 6. Unsupported unit
    bad_unit = validate_multi_room_allocations(
        [{"equipment_id": "EQ-1", "project_room_id": room_a.room_id, "allocated_airflow": 396.0, "airflow_unit": "furlongs/fortnight"}],
        project_room_service=service, confirmed_selections=ctx.confirmed_selections,
    )
    assert not bad_unit.valid
    assert any(d.code == "invalid_airflow_unit" for d in bad_unit.diagnostics)

    # 7. Cross-project and cross-system ownership
    cross_proj = validate_multi_room_allocations(
        [AirflowAllocationRecord("EQ-1", room_a.room_id, 396.0, "CFM", system_id="SYS-1", project_key="OTHER-PROJ")],
        project_room_service=service, confirmed_selections=ctx.confirmed_selections, project_key="PROJ-1",
    )
    assert not cross_proj.valid
    assert any(d.code == "cross_project_allocation" for d in cross_proj.diagnostics)

    cross_sys = validate_multi_room_allocations(
        [AirflowAllocationRecord("EQ-1", room_c.room_id, 396.0, "CFM", system_id="SYS-1")],
        project_room_service=service, confirmed_selections=ctx.confirmed_selections, project_key="PROJ-1",
    )
    assert not cross_sys.valid
    assert any(d.code == "cross_system_allocation" for d in cross_sys.diagnostics)


def test_unit_conversion_stale_room_replacement_and_removal():
    service, ctx, room_a, room_b, _ = _setup_rooms()
    confirm_equipment_selection(
        ctx,
        _selection(room_a.room_id, "SYS-1", sel_id="SEL-1", eq_id="EQ-1", cfm=992.0),
        indoor_unit_id="IDU-1",
        served_room_ids=(room_a.room_id, room_b.room_id),
    )

    # Unit conversion: 100 L/s = 211.888... CFM, 1000 m³/h = 588.577... CFM (total 800.466 <= 992)
    converted = apply_room_airflow_allocations(
        ctx,
        [
            AirflowAllocationRecord("EQ-1", room_a.room_id, 100.0, "L/s", system_id="SYS-1"),
            AirflowAllocationRecord("EQ-1", room_b.room_id, 1000.0, "m³/h", system_id="SYS-1"),
        ],
    )
    assert converted.valid is True
    assert converted.room_summaries[room_a.room_id].allocated_airflow_cfm == pytest.approx(convert_airflow(100.0, "L/s", "CFM"))
    assert converted.room_summaries[room_b.room_id].allocated_airflow_cfm == pytest.approx(convert_airflow(1000.0, "m³/h", "CFM"))

    # Stale room mapping after geometry edit blocks allocation
    service.update_geometry("SYS-1", room_b.room_id, ((6.0, 0.0), (11.0, 0.0), (11.0, 4.0), (6.0, 4.0)))
    stale = validate_multi_room_allocations(
        [
            AirflowAllocationRecord("EQ-1", room_a.room_id, 396.0, "CFM", system_id="SYS-1"),
            AirflowAllocationRecord("EQ-1", room_b.room_id, 500.0, "CFM", system_id="SYS-1"),
        ],
        project_room_service=service, confirmed_selections=ctx.confirmed_selections, project_key="PROJ-1",
    )
    assert not stale.valid
    assert any(d.code == "stale_or_unapproved_room_mapping" and d.project_room_id == room_b.room_id for d in stale.diagnostics)

    # Room removal invalidates allocations referencing that room
    assert service.remove("SYS-1", room_b.room_id) is True
    removed = validate_multi_room_allocations(
        [AirflowAllocationRecord("EQ-1", room_b.room_id, 500.0, "CFM", system_id="SYS-1")],
        project_room_service=service, confirmed_selections=ctx.confirmed_selections, project_key="PROJ-1",
    )
    assert not removed.valid
    assert any(d.code == "unknown_project_room_id" for d in removed.diagnostics)

    # Equipment replacement invalidates downstream allocations
    replace_equipment_selection(
        ctx,
        _selection(room_a.room_id, "SYS-1", sel_id="SEL-2", eq_id="EQ-2", cfm=508.0),
        indoor_unit_id="IDU-2",
    )
    with pytest.raises(AirflowAllocationError, match="not a confirmed project equipment selection"):
        apply_room_airflow_allocations(
            ctx,
            [AirflowAllocationRecord("EQ-1", room_a.room_id, 396.0, "CFM", system_id="SYS-1")],
        )


def test_hap_cad_equipment_allocation_save_reopen_end_to_end(tmp_path):
    service = ProjectRoomService()
    service.set_project_context("PROJ-E2E")
    cad_import = CadImport(
        path="office.dxf", version="AC1027", units="meters",
        scale_to_target=1.0, target_units="meters",
        entities=(
            CadEntity("A", CadEntityKind.LWPOLYLINE, "ROOM", SQ_A, closed=True),
            CadEntity("B", CadEntityKind.LWPOLYLINE, "ROOM", SQ_B, closed=True),
        ),
        layers=("ROOM",),
    )
    identity = CadDrawingIdentity(
        drawing_id="DWG-OFFICE", session_id="SESSION-1",
        revision="REV-1", import_fingerprint="sha256:cad-office",
    )
    cad_mappings = (
        CadRoomMapping(
            source_room_id="CAD-A", project_room_id="ROOM-A", name="Office A",
            exterior_polygon_m=SQ_A, source_entity_handles=("A",),
            source_identifiers={"handle": "A"}, metadata={
                "ceiling_height_status": "missing",
                "missing_engineering_fields": ["ceiling_height_m"],
            },
        ),
        CadRoomMapping(
            source_room_id="CAD-B", project_room_id="ROOM-B", name="Office B",
            exterior_polygon_m=SQ_B, source_entity_handles=("B",),
            source_identifiers={"handle": "B"}, metadata={
                "ceiling_height_status": "missing",
                "missing_engineering_fields": ["ceiling_height_m"],
            },
        ),
    )
    synchronize_cad_rooms(
        CadRoomSynchronization(
            identity=identity, cad_import=cad_import, system_id="SYS-E2E",
            mappings=cad_mappings, project_key="PROJ-E2E",
        ),
        service,
    )
    room_a = service.get("SYS-E2E", "ROOM-A")
    room_b = service.get("SYS-E2E", "ROOM-B")
    assert room_a is not None and room_b is not None
    assert room_a.ceiling_height_m is None and room_b.ceiling_height_m is None

    for room, hap_id in ((room_a, "HAP-A"), (room_b, "HAP-B")):
        hap = RoomEngineering(
            room_id=hap_id, room_name=room.name, system_id=room.system_id,
            validation_status="passed",
        )
        service.confirm_source_mapping(
            room.room_id, "hap", hap.room_id, source_name=hap.room_name,
            source_system_id=room.system_id, actor="Reviewer",
            reason="HAP room explicitly mapped to CAD canonical room",
            engineering=hap.to_dict(),
        )
        service.approve(
            room.room_id, actor="Reviewer",
            reason="HAP and CAD room mapping reviewed",
        )

    ctx = ProjectEquipmentContext(
        cart={}, confirmed_selections={}, project_components={"outdoor_units": []},
        project_relationships=ProjectRelationshipRegistry.empty(project_key="PROJ-E2E"),
        project_room_service=service, unified_dependencies=default_dependency_graph(),
        project_key="PROJ-E2E",
    )
    confirm_equipment_selection(
        ctx,
        _selection(room_a.room_id, "SYS-E2E", sel_id="SEL-E2E", eq_id="EQ-E2E", cfm=992.0),
        indoor_unit_id="IDU-E2E",
        served_room_ids=(room_a.room_id, room_b.room_id),
    )
    apply_room_airflow_allocations(
        ctx,
        [
            AirflowAllocationRecord(
                "EQ-E2E", room_a.room_id, 396.0, "CFM",
                system_id="SYS-E2E", room_required_airflow_cfm=396.0,
            ),
            AirflowAllocationRecord(
                "EQ-E2E", room_b.room_id, 500.0, "CFM",
                system_id="SYS-E2E", room_required_airflow_cfm=480.0,
            ),
        ],
    )

    settings = {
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
    document = create_project_document(
        ctx.cart, settings, systems=[{"system_id": "SYS-E2E", "name": "Office"}],
        selections=list(ctx.confirmed_selections.values()),
        engineering_data={
            "unified_room_registry": service.to_dict(),
            "project_relationships": ctx.project_relationships.to_dict(),
            "unified_dependencies": ctx.unified_dependencies,
        },
    )
    project_path = tmp_path / "source_to_calculation.ductdx"
    save_project(project_path, document)
    loaded = load_project(project_path)
    restored_cart, _, _, _ = restore_project_state(loaded)
    restored_registry = ProjectRoomService()
    restored_registry.restore_dict(
        restore_room_registry(loaded), project_key="PROJ-E2E",
    )
    restored_relationships = restore_project_relationships(loaded)
    restored_selections = {item.key: item for item in restore_selections(loaded)}
    restored_records = [
        AirflowAllocationRecord.from_dict(item)
        for item in restored_cart["SYS-E2E"]["room_allocation_records"]
    ]
    assert restored_registry.get("SYS-E2E", "ROOM-A").ceiling_height_m is None
    assert restored_registry.get("SYS-E2E", "ROOM-B").ceiling_height_m is None
    assert restored_cart["SYS-E2E"]["room_airflow_allocations"] == {
        "ROOM-A": pytest.approx(396.0), "ROOM-B": pytest.approx(500.0),
    }
    restored_report = validate_multi_room_allocations(
        restored_records, project_room_service=restored_registry,
        confirmed_selections=restored_selections, cart=restored_cart,
        project_relationships=restored_relationships, project_key="PROJ-E2E",
    )
    assert restored_report.valid


def test_allocations_save_reopen_and_legacy_project_compatibility(tmp_path):
    service, ctx, room_a, room_b, _ = _setup_rooms()
    confirm_equipment_selection(
        ctx,
        _selection(room_a.room_id, "SYS-1", sel_id="SEL-1", eq_id="EQ-1", cfm=992.0),
        indoor_unit_id="IDU-1",
        served_room_ids=(room_a.room_id, room_b.room_id),
    )
    apply_room_airflow_allocations(
        ctx,
        [
            AirflowAllocationRecord("EQ-1", room_a.room_id, 396.0, "CFM", system_id="SYS-1", room_required_airflow_cfm=396.0),
            AirflowAllocationRecord("EQ-1", room_b.room_id, 500.0, "CFM", system_id="SYS-1", room_required_airflow_cfm=480.0),
        ],
    )
    settings = {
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
    doc = create_project_document(
        ctx.cart,
        settings,
        systems=[
            {"system_id": "SYS-1", "name": "SYS-1"},
            {"system_id": "SYS-2", "name": "SYS-2"},
        ],
        selections=list(ctx.confirmed_selections.values()),
        engineering_data={
            "unified_dependencies": ctx.unified_dependencies,
            "unified_room_registry": service.to_dict(),
            "project_relationships": ctx.project_relationships.to_dict(),
        },
    )
    path = tmp_path / "p42_alloc.ductdx"
    save_project(path, doc)
    loaded = load_project(path)
    restored_cart, _, _, _ = restore_project_state(loaded)
    restored_registry_payload = restore_room_registry(loaded)
    restored_rooms = ProjectRoomService()
    restored_rooms.restore_dict(restored_registry_payload, project_key="PROJ-1")
    restored_relationships = restore_project_relationships(loaded)
    assert restored_rooms.get("SYS-1", room_a.room_id) is not None
    assert restored_rooms.get("SYS-1", room_b.room_id) is not None
    assert any(
        rel.indoor_unit_id == "IDU-1"
        and rel.room_id in {room_a.room_id, room_b.room_id}
        for rel in restored_relationships.relationships
    )

    assert restored_cart["SYS-1"]["equipment_served_systems"] == [room_a.room_id, room_b.room_id]
    assert restored_cart["SYS-1"]["room_airflow_allocations"] == {
        room_a.room_id: pytest.approx(396.0),
        room_b.room_id: pytest.approx(500.0),
    }
    assert len(restored_cart["SYS-1"]["room_allocation_records"]) == 2

    # Re-validate restored allocation records against restored rooms and selections
    restored_recs = [AirflowAllocationRecord.from_dict(r) for r in restored_cart["SYS-1"]["room_allocation_records"]]
    restored_selections = {item.key: item for item in restore_selections(loaded)}
    revalidated = validate_multi_room_allocations(
        restored_recs,
        project_room_service=restored_rooms,
        confirmed_selections=restored_selections,
        cart=restored_cart,
        project_relationships=restored_relationships,
        project_key="PROJ-1",
    )
    assert revalidated.valid is True

    # Legacy project with no room_allocation_records remains readable
    legacy_doc = create_project_document({}, settings, systems=[], project_name="Legacy")
    legacy_cart, _, _, _ = restore_project_state(legacy_doc)
    assert legacy_cart == {}



def test_removing_last_equipment_allocation_clears_cart_and_keeps_downstream_stale():
    service, ctx, room_a, room_b, _ = _setup_rooms()
    confirm_equipment_selection(
        ctx,
        _selection(room_a.room_id, "SYS-1", sel_id="SEL-1", eq_id="EQ-1", cfm=992.0),
        indoor_unit_id="IDU-1",
        served_room_ids=(room_a.room_id, room_b.room_id),
    )
    cart_item = ctx.cart.setdefault("SYS-1", {})
    cart_item.update({
        "equipment_id": "EQ-1",
        "equipment_served_systems": [room_a.room_id, room_b.room_id],
        "room_airflow_allocations": {room_a.room_id: 396.0, room_b.room_id: 500.0},
        "room_allocation_records": [
            {"equipment_id": "EQ-1", "project_room_id": room_a.room_id, "system_id": "SYS-1"},
            {"equipment_id": "EQ-1", "project_room_id": room_b.room_id, "system_id": "SYS-1"},
        ],
        "room_airflow_allocation_cfm": 396.0,
        "allocated_airflow_cfm": 396.0,
        "diffuser_design_airflow_cfm": 396.0,
    })
    previous = [
        AirflowAllocationRecord(
            "EQ-1", room_a.room_id, 396.0, "CFM", system_id="SYS-1",
        ),
        AirflowAllocationRecord(
            "EQ-1", room_b.room_id, 500.0, "CFM", system_id="SYS-1",
        ),
    ]
    applied = apply_room_airflow_allocations(ctx, previous)
    assert applied.valid is True

    removed = apply_room_airflow_allocations(
        ctx, [], previous_allocations=previous,
    )

    assert removed.valid is True
    assert cart_item["equipment_served_systems"] == []
    assert cart_item["room_airflow_allocations"] == {}
    assert cart_item["room_allocation_records"] == []
    for field_name in (
        "room_airflow_allocation_cfm",
        "allocated_airflow_cfm",
        "diffuser_design_airflow_cfm",
    ):
        assert field_name not in cart_item

    graph = ctx.unified_dependencies
    assert graph["equipment"]["status"] == "CURRENT"
    for kind in ("diffuser", "duct", "report"):
        assert graph[kind]["status"] == "STALE"
        assert graph[kind]["reason"] == "Multi-room airflow allocation changed."
    for room in (room_a, room_b):
        room_graph = service.dependency_state(room.room_id)
        assert room_graph["diffuser"]["status"] == "STALE"
        assert room_graph["duct"]["status"] == "STALE"
