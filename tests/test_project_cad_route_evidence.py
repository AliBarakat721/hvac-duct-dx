from integration.project_cad_export import (
    CadSpatialGeometryRef,
    DataAvailability,
    DuctNetworkExportSnapshot,
    DuctNodeSnapshot,
    DuctSegmentSnapshot,
    ProjectCadExportSnapshot,
    RelationshipExportSnapshot,
)
from integration.project_cad_export_workflow import _object_readiness
from integration.project_cad_geometry import (
    LAYER_DUCT_ROUTE,
    generate_project_cad_geometry,
)


def _snapshot(entity_kind):
    fingerprint = "drawing-fingerprint"
    ref = CadSpatialGeometryRef(
        cad_handle="H-ROUTE",
        entity_kind=entity_kind,
        layer="HVAC",
        points_m=((0.0, 0.0), (1.0, 0.0)),
        source_units="meters",
        source_to_m_scale=1.0,
        drawing_id="DRAW-1",
        drawing_session_id="SESSION-1",
        drawing_revision="REV-1",
        import_fingerprint=fingerprint,
    )
    relationship = RelationshipExportSnapshot(
        relationship_id="REL-1",
        relationship_type="cad_segment_network",
        status="resolved",
        source="manual",
        network_id="NET-1",
        cad_handle=ref.cad_handle,
        segment_ids=("SEG-1",),
        import_fingerprint=fingerprint,
        metadata={
            "source_metadata": {
                "cad_drawing_id": "DRAW-1",
                "cad_session_id": "SESSION-1",
                "cad_revision": "REV-1",
                "cad_import_fingerprint": fingerprint,
            },
        },
    )
    segment = DuctSegmentSnapshot(
        segment_id="SEG-1",
        start_node_id="NODE-1",
        end_node_id="NODE-2",
        length_ft=3.28084,
        cad_ref=ref,
        geometry_availability=DataAvailability.AVAILABLE,
    )
    network = DuctNetworkExportSnapshot(
        network_id="NET-1",
        network_type="SUPPLY",
        source_node_id="NODE-1",
        sink_node_id="NODE-2",
        nodes=(
            DuctNodeSnapshot("NODE-1", "SOURCE"),
            DuctNodeSnapshot("NODE-2", "SINK"),
        ),
        segments=(segment,),
    )
    return ProjectCadExportSnapshot(
        project_key="PROJECT-1",
        relationships=(relationship,),
        networks=(network,),
    )


def test_line_is_not_accepted_as_duct_route_geometry():
    snapshot = _snapshot("LINE")

    route_readiness = next(
        item for item in _object_readiness(snapshot)
        if item.entity_type == "duct_segment"
    )
    geometry = generate_project_cad_geometry(snapshot)

    assert not route_readiness.exportable
    assert "POLYLINE or LWPOLYLINE" in route_readiness.reason
    assert not any(entity.layer == LAYER_DUCT_ROUTE for entity in geometry.entities)
    assert any(
        item.entity_type == "duct_segment"
        and item.availability is DataAvailability.UNSUPPORTED_GEOMETRY
        for item in geometry.unavailable
    )


def test_verified_lwpolyline_remains_exportable_as_duct_route():
    snapshot = _snapshot("LWPOLYLINE")

    route_readiness = next(
        item for item in _object_readiness(snapshot)
        if item.entity_type == "duct_segment"
    )
    geometry = generate_project_cad_geometry(snapshot)

    assert route_readiness.exportable
    assert any(entity.layer == LAYER_DUCT_ROUTE for entity in geometry.entities)
