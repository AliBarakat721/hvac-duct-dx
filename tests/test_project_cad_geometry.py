"""Deferred geometry-generation tests for Unified Project CAD Export."""
from __future__ import annotations

import pytest

from integration.project_cad_export import (
    CadSpatialGeometryRef,
    DataAvailability,
    DuctNetworkExportSnapshot,
    DuctNodeSnapshot,
    DuctSegmentSnapshot,
    EquipmentPlacementSnapshot,
    ProjectCadExportSnapshot,
    RelationshipExportSnapshot,
    RoomExportSnapshot,
    SpatialPlacement,
    TerminalPlacementSnapshot,
)
from integration.project_cad_geometry import (
    LAYER_DUCT_ROUTE,
    LAYER_EQUIPMENT_POINT,
    LAYER_ROOM_BOUNDARY,
    LAYER_ROOM_HOLE,
    LAYER_TERMINAL_POINT,
    ProjectCadGeometryError,
    generate_project_cad_geometry,
)


def _room():
    return RoomExportSnapshot(
        project_room_id="ROOM-1",
        system_id="SYS-1",
        name="Office",
        exterior_polygon_m=((0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)),
        interior_holes_m=(
            ((1.0, 1.0), (2.0, 1.0), (2.0, 2.0), (1.0, 2.0)),
        ),
    )


def _snapshot(**kwargs):
    return ProjectCadExportSnapshot(
        project_key="PROJECT-1",
        rooms=(_room(),),
        **kwargs,
    )


def _route_ref(handle="ROUTE-H1"):
    return CadSpatialGeometryRef(
        cad_handle=handle,
        entity_kind="LWPOLYLINE",
        layer="HVAC_ROUTE",
        points_m=((0.0, 0.0), (2.0, 0.0), (2.0, 1.0)),
        closed=False,
        source_units="millimeters",
        source_to_m_scale=0.001,
        drawing_id="DRAW-1",
    )


def _segment_relationship(segment_id, route, relationship_id=None):
    return RelationshipExportSnapshot(
        relationship_id=relationship_id or f"REL-{segment_id}",
        relationship_type="cad_segment_network",
        status="resolved",
        source="manual",
        network_id="SUP-1",
        cad_handle=route.cad_handle,
        segment_ids=(segment_id,),
        metadata={"source_metadata": {"cad_drawing_id": route.drawing_id}},
    )


def test_geometry_generation_preserves_room_boundary_and_every_hole():
    geometry = generate_project_cad_geometry(_snapshot())

    room_entities = [item for item in geometry.entities if item.key[0] == "room"]
    assert len(room_entities) == 2
    boundary = next(item for item in room_entities if item.key[2] == "boundary")
    hole = next(item for item in room_entities if item.key[2] == "hole:0")
    assert boundary.layer == LAYER_ROOM_BOUNDARY
    assert boundary.closed
    assert boundary.points_m == _room().exterior_polygon_m
    assert hole.layer == LAYER_ROOM_HOLE
    assert hole.closed
    assert hole.points_m == _room().interior_holes_m[0]


def test_geometry_generation_emits_points_only_for_explicit_placements():
    equipment = EquipmentPlacementSnapshot(
        equipment_role="indoor_unit",
        persistent_id="IDU-1",
        identity_availability=DataAvailability.AVAILABLE,
        system_id="SYS-1",
        room_id="ROOM-1",
        placement=SpatialPlacement(
            availability=DataAvailability.AVAILABLE,
            x_m=0.0,
            y_m=0.0,
            source="verified_layout",
        ),
    )
    terminal = TerminalPlacementSnapshot(
        air_terminal_id="AT-1",
        identity_availability=DataAvailability.AVAILABLE,
        air_terminal_kind="diffuser",
        project_room_id="ROOM-1",
        system_id="SYS-1",
        placement=SpatialPlacement(
            availability=DataAvailability.AVAILABLE,
            x_m=2.0,
            y_m=1.5,
            source="verified_terminal_layout",
        ),
    )

    geometry = generate_project_cad_geometry(
        _snapshot(equipment=(equipment,), terminals=(terminal,))
    )

    equipment_point = next(item for item in geometry.entities if item.key[0] == "equipment")
    terminal_point = next(item for item in geometry.entities if item.key[0] == "air_terminal")
    assert equipment_point.geometry_kind == "POINT"
    assert equipment_point.layer == LAYER_EQUIPMENT_POINT
    assert equipment_point.points_m == ((0.0, 0.0),)
    assert terminal_point.geometry_kind == "POINT"
    assert terminal_point.layer == LAYER_TERMINAL_POINT
    assert terminal_point.points_m == ((2.0, 1.5),)


def test_geometry_generation_emits_only_verified_network_route_geometry():
    route = _route_ref()
    network = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="N0",
        nodes=(
            DuctNodeSnapshot("N0", "SOURCE"),
            DuctNodeSnapshot("N1", "TERMINAL"),
        ),
        segments=(
            DuctSegmentSnapshot(
                segment_id="S1",
                start_node_id="N0",
                end_node_id="N1",
                length_ft=8.0,
                cad_ref=route,
                geometry_availability=DataAvailability.AVAILABLE,
            ),
        ),
    )
    snapshot = _snapshot(
        networks=(network,),
        relationships=(_segment_relationship("S1", route),),
        cad_references=(route,),
    )

    geometry = generate_project_cad_geometry(snapshot)

    route_entities = [item for item in geometry.entities if item.key[0] == "cad_entity"]
    assert len(route_entities) == 1
    assert route_entities[0].layer == LAYER_DUCT_ROUTE
    assert route_entities[0].points_m == route.points_m
    assert route_entities[0].sources[0].entity_id == "S1"
    assert route_entities[0].source_to_m_scale == 0.001


def test_one_verified_cad_entity_is_not_duplicated_when_multiple_segments_reference_it():
    route = _route_ref()
    network = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="N0",
        nodes=(
            DuctNodeSnapshot("N0", "SOURCE"),
            DuctNodeSnapshot("N1", "JUNCTION"),
            DuctNodeSnapshot("N2", "TERMINAL"),
        ),
        segments=(
            DuctSegmentSnapshot(
                segment_id="S1",
                start_node_id="N0",
                end_node_id="N1",
                length_ft=4.0,
                cad_ref=route,
                geometry_availability=DataAvailability.AVAILABLE,
            ),
            DuctSegmentSnapshot(
                segment_id="S2",
                start_node_id="N1",
                end_node_id="N2",
                length_ft=4.0,
                cad_ref=route,
                geometry_availability=DataAvailability.AVAILABLE,
            ),
        ),
    )

    geometry = generate_project_cad_geometry(
        _snapshot(
            networks=(network,),
            relationships=(
                _segment_relationship("S1", route),
                _segment_relationship("S2", route),
            ),
            cad_references=(route,),
        )
    )
    route_entities = [item for item in geometry.entities if item.cad_handle == "ROUTE-H1"]

    assert len(route_entities) == 1
    assert {source.entity_id for source in route_entities[0].sources} == {"S1", "S2"}


def test_topology_without_spatial_route_remains_unavailable():
    network = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="N0",
        nodes=(DuctNodeSnapshot("N0", "SOURCE"),),
        segments=(
            DuctSegmentSnapshot(
                segment_id="S1",
                start_node_id="N0",
                end_node_id="N0",
                length_ft=12.0,
            ),
        ),
    )

    geometry = generate_project_cad_geometry(_snapshot(networks=(network,)))

    assert not any(item.layer == LAYER_DUCT_ROUTE for item in geometry.entities)
    assert any(item.entity_id == "S1" for item in geometry.unavailable)


def test_invalid_topology_and_non_finite_routes_are_not_generated():
    network = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="MISSING",
        nodes=(DuctNodeSnapshot("N0", "SOURCE"),),
        segments=(
            DuctSegmentSnapshot(
                segment_id="S1",
                start_node_id="N0",
                end_node_id="MISSING",
                length_ft=12.0,
                cad_ref=_route_ref(),
                geometry_availability=DataAvailability.AVAILABLE,
            ),
        ),
    )

    with pytest.raises(ProjectCadGeometryError):
        generate_project_cad_geometry(_snapshot(networks=(network,)))


def test_unsupported_cad_kind_is_recorded_not_approximated():
    circle = CadSpatialGeometryRef(
        cad_handle="CIRCLE-H1",
        entity_kind="CIRCLE",
        layer="HVAC",
        points_m=((1.0, 1.0),),
        source_units="meters",
        source_to_m_scale=1.0,
        drawing_id="DRAW-1",
    )

    terminal = TerminalPlacementSnapshot(
        air_terminal_id="AT-1",
        identity_availability=DataAvailability.AVAILABLE,
        air_terminal_kind="diffuser",
        project_room_id="ROOM-1",
        system_id="SYS-1",
        terminal_id="T-1",
        placement=SpatialPlacement.unavailable(),
        cad_ref=circle,
        metadata={"relationship_id": "REL-1"},
    )
    relationship = RelationshipExportSnapshot(
        relationship_id="REL-1",
        relationship_type="room_terminal",
        status="resolved",
        source="manual",
        room_id="ROOM-1",
        terminal_id="T-1",
        air_terminal_id="AT-1",
        cad_handle=circle.cad_handle,
        metadata={"source_metadata": {"cad_drawing_id": circle.drawing_id}},
    )
    geometry = generate_project_cad_geometry(_snapshot(
        terminals=(terminal,),
        relationships=(relationship,),
        cad_references=(circle,),
    ))

    assert not any(item.cad_handle == "CIRCLE-H1" for item in geometry.entities)
    assert any(
        item.entity_id == "CIRCLE-H1"
        and "unsupported" in item.reason
        for item in geometry.unavailable
    )


def test_stale_node_relationship_does_not_authorize_cad_geometry():
    ref = _route_ref("NODE-H1")
    node = DuctNodeSnapshot(
        node_id="NODE-1",
        node_type="junction",
        cad_ref=ref,
    )
    network = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="NODE-1",
        nodes=(node,),
    )
    relationship = RelationshipExportSnapshot(
        relationship_id="REL-NODE-1",
        relationship_type="cad_entity_assignment",
        status="stale",
        source="manual",
        network_id="SUP-1",
        node_id="NODE-1",
        cad_handle=ref.cad_handle,
        metadata={"source_metadata": {"cad_drawing_id": ref.drawing_id}},
    )
    geometry = generate_project_cad_geometry(_snapshot(
        networks=(network,),
        relationships=(relationship,),
        cad_references=(ref,),
    ))

    assert not any(item.cad_handle == ref.cad_handle for item in geometry.entities)
    assert any(item.entity_id == ref.cad_handle for item in geometry.unavailable)


def test_cad_reference_session_must_match_resolved_relationship():
    source_ref = _route_ref("SESSION-H1")
    ref = CadSpatialGeometryRef(
        cad_handle=source_ref.cad_handle,
        entity_kind=source_ref.entity_kind,
        layer=source_ref.layer,
        points_m=source_ref.points_m,
        source_units=source_ref.source_units,
        source_to_m_scale=source_ref.source_to_m_scale,
        drawing_id=source_ref.drawing_id,
        drawing_session_id="SESSION-CURRENT",
    )
    relationship = RelationshipExportSnapshot(
        relationship_id="REL-SESSION-1",
        relationship_type="cad_entity_assignment",
        status="resolved",
        source="manual",
        network_id="SUP-1",
        node_id="NODE-1",
        cad_handle=ref.cad_handle,
        metadata={"source_metadata": {
            "cad_drawing_id": ref.drawing_id,
            "cad_session_id": "SESSION-OLD",
        }},
    )
    network = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="NODE-1",
        nodes=(DuctNodeSnapshot("NODE-1", "junction", cad_ref=ref),),
    )
    geometry = generate_project_cad_geometry(_snapshot(
        networks=(network,),
        relationships=(relationship,),
        cad_references=(ref,),
    ))

    assert not any(item.cad_handle == ref.cad_handle for item in geometry.entities)
    assert any(item.entity_id == ref.cad_handle for item in geometry.unavailable)


def test_verified_cad_session_is_retained_in_generated_geometry():
    source_ref = _route_ref("SESSION-VERIFIED-H1")
    ref = CadSpatialGeometryRef(
        cad_handle=source_ref.cad_handle,
        entity_kind=source_ref.entity_kind,
        layer=source_ref.layer,
        points_m=source_ref.points_m,
        source_units=source_ref.source_units,
        source_to_m_scale=source_ref.source_to_m_scale,
        drawing_id=source_ref.drawing_id,
        drawing_session_id="SESSION-1",
        drawing_revision="REV-1",
        import_fingerprint="FINGERPRINT-1",
    )
    relationship = RelationshipExportSnapshot(
        relationship_id="REL-SESSION-VERIFIED",
        relationship_type="cad_entity_assignment",
        status="resolved",
        source="manual",
        network_id="SUP-1",
        node_id="NODE-1",
        cad_handle=ref.cad_handle,
        import_fingerprint="FINGERPRINT-1",
        metadata={"source_metadata": {
            "cad_drawing_id": ref.drawing_id,
            "cad_session_id": "SESSION-1",
            "cad_revision": "REV-1",
            "cad_import_fingerprint": "FINGERPRINT-1",
        }},
    )
    network = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="NODE-1",
        nodes=(DuctNodeSnapshot("NODE-1", "junction", cad_ref=ref),),
    )
    geometry = generate_project_cad_geometry(_snapshot(
        networks=(network,),
        relationships=(relationship,),
        cad_references=(ref,),
    ))

    entity = next(item for item in geometry.entities if item.cad_handle == ref.cad_handle)
    assert entity.drawing_session_id == "SESSION-1"
    assert entity.drawing_revision == "REV-1"
    assert entity.import_fingerprint == "FINGERPRINT-1"


@pytest.mark.parametrize(
    ("reference_fields", "source_fields", "relationship_fingerprint"),
    [
        (
            {"drawing_revision": "REV-CURRENT"},
            {"cad_revision": "REV-OLD"},
            None,
        ),
        (
            {"import_fingerprint": "FINGERPRINT-CURRENT"},
            {"cad_import_fingerprint": "FINGERPRINT-OLD"},
            "FINGERPRINT-OLD",
        ),
    ],
)
def test_cad_reference_revision_and_fingerprint_must_match(
    reference_fields, source_fields, relationship_fingerprint
):
    source_ref = _route_ref("REVISION-H1")
    ref = CadSpatialGeometryRef(
        cad_handle=source_ref.cad_handle,
        entity_kind=source_ref.entity_kind,
        layer=source_ref.layer,
        points_m=source_ref.points_m,
        source_units=source_ref.source_units,
        source_to_m_scale=source_ref.source_to_m_scale,
        drawing_id=source_ref.drawing_id,
        **reference_fields,
    )
    relationship = RelationshipExportSnapshot(
        relationship_id="REL-REVISION-1",
        relationship_type="cad_entity_assignment",
        status="resolved",
        source="manual",
        network_id="SUP-1",
        node_id="NODE-1",
        cad_handle=ref.cad_handle,
        import_fingerprint=relationship_fingerprint,
        metadata={"source_metadata": {
            "cad_drawing_id": ref.drawing_id,
            **source_fields,
        }},
    )
    network = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="NODE-1",
        nodes=(DuctNodeSnapshot("NODE-1", "junction", cad_ref=ref),),
    )
    geometry = generate_project_cad_geometry(_snapshot(
        networks=(network,),
        relationships=(relationship,),
        cad_references=(ref,),
    ))

    assert not any(item.cad_handle == ref.cad_handle for item in geometry.entities)
    assert any(item.entity_id == ref.cad_handle for item in geometry.unavailable)


def test_unmatched_cad_reference_is_not_attached_to_explicit_equipment_placement():
    ref = _route_ref("EQUIPMENT-H1")
    equipment = EquipmentPlacementSnapshot(
        equipment_role="indoor_unit",
        persistent_id="IDU-1",
        identity_availability=DataAvailability.AVAILABLE,
        system_id="SYS-1",
        room_id="ROOM-1",
        placement=SpatialPlacement(
            availability=DataAvailability.AVAILABLE,
            x_m=1.0,
            y_m=2.0,
            source="verified_layout",
        ),
        cad_ref=ref,
    )

    geometry = generate_project_cad_geometry(_snapshot(
        equipment=(equipment,),
        cad_references=(ref,),
    ))

    placement = next(item for item in geometry.entities if item.key[0] == "equipment")
    assert placement.points_m == ((1.0, 2.0),)
    assert placement.cad_handle is None


def test_unresolved_p2_relationship_does_not_authorize_cad_geometry_export():
    ref = _route_ref("UNRESOLVED-H1")
    relationship = RelationshipExportSnapshot(
        relationship_id="REL-1",
        relationship_type="cad_entity_assignment",
        status="stale",
        source="manual",
        node_id="NODE-1",
        cad_handle=ref.cad_handle,
        metadata={"source_metadata": {"cad_drawing_id": ref.drawing_id}},
    )

    geometry = generate_project_cad_geometry(
        _snapshot(relationships=(relationship,), cad_references=(ref,))
    )

    assert not any(item.cad_handle == ref.cad_handle for item in geometry.entities)
    assert any(item.entity_id == ref.cad_handle for item in geometry.unavailable)


def test_geometry_generation_is_deterministic_and_does_not_mutate_snapshot():
    room = _room()
    snapshot = _snapshot()
    before = (
        snapshot.project_key,
        snapshot.rooms,
        snapshot.networks,
        snapshot.unsupported_items,
        dict(snapshot.metadata),
    )

    first = generate_project_cad_geometry(snapshot)
    second = generate_project_cad_geometry(snapshot)

    assert first == second
    assert (
        snapshot.project_key,
        snapshot.rooms,
        snapshot.networks,
        snapshot.unsupported_items,
        dict(snapshot.metadata),
    ) == before
    assert room == snapshot.rooms[0]
