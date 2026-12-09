"""Deferred validation and readiness tests for Unified Project CAD Export."""
from __future__ import annotations

import math

from integration.project_cad_export import (
    CadSpatialGeometryRef,
    ConfirmedSelectionSummary,
    DataAvailability,
    DuctNetworkExportSnapshot,
    DuctNodeSnapshot,
    DuctSegmentSnapshot,
    EquipmentPlacementSnapshot,
    ExportReadiness,
    ExportValidationCode,
    ExportValidationSeverity,
    ExportUnsupportedEntry,
    NetworkSpatialAvailability,
    ProjectCadExportRequest,
    ProjectCadExportSnapshot,
    RelationshipExportSnapshot,
    RoomExportSnapshot,
    SpatialPlacement,
)
from integration.project_cad_export_workflow import build_project_cad_export_workflow
from integration.project_cad_export_validation import validate_project_cad_export_snapshot
from integration.project_relationships import ProjectRelationshipRegistry
from integration.project_room_service import ProjectRoomService, RoomCandidate


def _room(room_id="ROOM-1", *, exterior=None, holes=()):
    return RoomExportSnapshot(
        project_room_id=room_id,
        system_id="SYS-1",
        name="Office",
        exterior_polygon_m=exterior or (
            (0.0, 0.0), (8.0, 0.0), (8.0, 6.0), (0.0, 6.0),
        ),
        interior_holes_m=holes,
    )


def _snapshot(*, rooms=None, **kwargs):
    return ProjectCadExportSnapshot(
        project_key="PROJECT-1",
        rooms=tuple(rooms if rooms is not None else (_room(),)),
        **kwargs,
    )


def _findings(snapshot):
    return validate_project_cad_export_snapshot(snapshot)


def _service():
    service = ProjectRoomService()
    service.set_project_context("PROJECT-1")
    service.accept(
        "SYS-1",
        [RoomCandidate(
            "ROOM-CAD-1",
            "Office",
            ((0.0, 0.0), (8.0, 0.0), (8.0, 6.0), (0.0, 6.0)),
            interior_holes_m=(
                ((1.0, 1.0), (2.0, 1.0), (2.0, 2.0), (1.0, 2.0)),
            ),
        )],
    )
    return service


def _codes(findings):
    return {finding.code for finding in findings}


def test_validation_accepts_valid_room_geometry_and_is_deterministic():
    snapshot = _snapshot(rooms=(
        _room(holes=(
            ((1.0, 1.0), (2.0, 1.0), (2.0, 2.0), (1.0, 2.0)),
        )),
    ))

    findings = _findings(snapshot)

    assert findings == _findings(snapshot)
    assert findings == ()


def test_validation_rejects_self_intersecting_exterior_and_invalid_holes():
    snapshot = _snapshot(rooms=(
        _room(
            exterior=((0.0, 0.0), (4.0, 4.0), (0.0, 4.0), (4.0, 0.0)),
            holes=(((10.0, 10.0), (11.0, 10.0), (11.0, 11.0)),),
        ),
    ))

    findings = _findings(snapshot)

    assert ExportValidationCode.INVALID_ROOM_GEOMETRY in _codes(findings)
    assert any(f.severity is ExportValidationSeverity.ERROR for f in findings)


def test_validation_reports_unknown_units_and_duplicate_canonical_ids():
    snapshot = ProjectCadExportSnapshot(
        project_key="PROJECT-1",
        units="drawing-units",
        rooms=(_room(), _room()),
    )

    findings = _findings(snapshot)

    assert ExportValidationCode.INVALID_UNITS in _codes(findings)
    assert ExportValidationCode.DUPLICATE_IDENTITY in _codes(findings)


def test_validation_blocks_resolved_relationship_with_stale_room_geometry_revision():
    equipment = EquipmentPlacementSnapshot(
        equipment_role="indoor_unit",
        persistent_id="IDU-1",
        identity_availability=DataAvailability.AVAILABLE,
        system_id="SYS-1",
        room_id="ROOM-1",
        placement=SpatialPlacement.unavailable(),
    )
    relationship = RelationshipExportSnapshot(
        relationship_id="REL-ROOM-IDU-1",
        relationship_type="room_indoor_unit",
        status="resolved",
        source="manual",
        room_id="ROOM-1",
        indoor_unit_id="IDU-1",
        room_geometry_revision=1,
    )
    findings = _findings(_snapshot(
        equipment=(equipment,),
        relationships=(relationship,),
    ))

    stale = [
        finding for finding in findings
        if finding.code is ExportValidationCode.STALE_DEPENDENCY
        and finding.entity_id == "REL-ROOM-IDU-1"
    ]
    assert len(stale) == 1
    assert stale[0].severity is ExportValidationSeverity.ERROR


def test_validation_rejects_conflicting_cad_import_fingerprint_metadata():
    equipment = EquipmentPlacementSnapshot(
        equipment_role="indoor_unit",
        persistent_id="IDU-1",
        identity_availability=DataAvailability.AVAILABLE,
        system_id="SYS-1",
        room_id="ROOM-1",
        placement=SpatialPlacement.unavailable(),
    )
    relationship = RelationshipExportSnapshot(
        relationship_id="REL-IMPORT-1",
        relationship_type="room_indoor_unit",
        status="resolved",
        source="imported",
        room_id="ROOM-1",
        indoor_unit_id="IDU-1",
        import_fingerprint="FINGERPRINT-A",
        metadata={"source_metadata": {"cad_import_fingerprint": "FINGERPRINT-B"}},
    )

    findings = _findings(_snapshot(
        equipment=(equipment,),
        relationships=(relationship,),
    ))

    mismatch = [
        finding for finding in findings
        if finding.entity_id == "REL-IMPORT-1"
        and "import fingerprint" in finding.message
    ]
    assert len(mismatch) == 1
    assert mismatch[0].code is ExportValidationCode.INVALID_RELATIONSHIP_REFERENCE
    assert mismatch[0].severity is ExportValidationSeverity.ERROR


def test_validation_blocks_conflicting_canonical_project_identity_sources():
    snapshot = ProjectCadExportSnapshot(
        project_key=None,
        rooms=(_room(),),
        metadata={
            "project_identity_candidates": {
                "room_service": "PROJECT-A",
                "relationship_registry": "PROJECT-B",
            },
        },
    )

    findings = _findings(snapshot)

    assert ExportValidationCode.PROJECT_IDENTITY_CONFLICT in _codes(findings)
    assert any(
        finding.code is ExportValidationCode.PROJECT_IDENTITY_CONFLICT
        and finding.severity is ExportValidationSeverity.ERROR
        for finding in findings
    )


def test_validation_warns_when_no_canonical_project_identity_is_available():
    findings = _findings(ProjectCadExportSnapshot(
        project_key=None,
        rooms=(_room(),),
    ))

    identity_findings = [
        finding
        for finding in findings
        if finding.code is ExportValidationCode.MISSING_PERSISTENT_IDENTITY
    ]
    assert len(identity_findings) == 1
    assert identity_findings[0].severity is ExportValidationSeverity.WARNING


def test_validation_reports_broken_equipment_and_terminal_room_references():
    equipment = EquipmentPlacementSnapshot(
        equipment_role="indoor_unit",
        persistent_id="IDU-1",
        identity_availability=DataAvailability.AVAILABLE,
        system_id="SYS-1",
        room_id="UNKNOWN-ROOM",
        placement=SpatialPlacement.unavailable(),
    )
    from integration.project_cad_export import TerminalPlacementSnapshot

    terminal = TerminalPlacementSnapshot(
        air_terminal_id="AT-1",
        identity_availability=DataAvailability.AVAILABLE,
        air_terminal_kind="diffuser",
        project_room_id="UNKNOWN-ROOM",
        system_id="SYS-1",
    )
    findings = _findings(_snapshot(equipment=(equipment,), terminals=(terminal,)))

    assert ExportValidationCode.INVALID_RELATIONSHIP_REFERENCE in _codes(findings)
    assert ExportValidationCode.INVALID_PLACEMENT in _codes(findings)


def test_validation_warns_for_confirmed_selection_without_physical_placement():
    selected = EquipmentPlacementSnapshot(
        equipment_role="indoor_unit",
        persistent_id="IDU-1",
        identity_availability=DataAvailability.AVAILABLE,
        system_id="SYS-1",
        room_id="ROOM-1",
        placement=SpatialPlacement.unavailable(
            DataAvailability.PLACEMENT_NOT_CONFIRMED,
            source="confirmed_selection",
        ),
        confirmed_selection=ConfirmedSelectionSummary(
            selection_id="SEL-1",
            equipment_id="EQ-1",
            system_id="SYS-1",
            room_id="ROOM-1",
            selection_confirmed=True,
            confirmation_status="confirmed",
        ),
    )

    findings = _findings(_snapshot(equipment=(selected,)))

    assert ExportValidationCode.UNCONFIRMED_EQUIPMENT_SELECTION in _codes(findings)
    assert all(f.severity is not ExportValidationSeverity.ERROR for f in findings)


def test_validation_reports_invalid_network_topology_and_missing_spatial_route():
    network = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="MISSING",
        nodes=(DuctNodeSnapshot("N1", "SOURCE"),),
        segments=(
            DuctSegmentSnapshot(
                segment_id="S1",
                start_node_id="N1",
                end_node_id="MISSING",
                length_ft=8.0,
            ),
        ),
    )

    findings = _findings(_snapshot(networks=(network,)))

    assert ExportValidationCode.INVALID_NETWORK_TOPOLOGY in _codes(findings)
    assert ExportValidationCode.MISSING_SPATIAL_NETWORK_GEOMETRY in _codes(findings)
    assert network.spatial_availability is NetworkSpatialAvailability.UNAVAILABLE


def test_validation_reports_stale_relationships_and_invalid_endpoints():
    relationship = RelationshipExportSnapshot(
        relationship_id="REL-1",
        relationship_type="room_terminal",
        status="stale",
        source="manual",
        room_id="MISSING-ROOM",
        terminal_id="T1",
        air_terminal_id="AT1",
        stale_reasons=("room revision changed",),
    )

    findings = _findings(_snapshot(relationships=(relationship,)))

    assert ExportValidationCode.STALE_DEPENDENCY in _codes(findings)
    assert ExportValidationCode.INVALID_RELATIONSHIP_REFERENCE in _codes(findings)
    assert any(f.entity_id == "REL-1" for f in findings)


def test_validation_reports_invalid_allocations_and_missing_damper_identity():
    snapshot = _snapshot(
        unsupported_items=(
            ExportUnsupportedEntry(
                entity_type="damper",
                entity_id=None,
                field_name="persistent_identity",
                reason="No persistent damper identity is present.",
                availability=DataAvailability.IDENTITY_UNAVAILABLE,
            ),
        ),
        metadata={
            "source_p4_state": {
                "airflow_allocations": [
                    {
                        "equipment_id": "EQ-1",
                        "project_room_id": "UNKNOWN-ROOM",
                        "allocated_airflow": -1.0,
                        "airflow_unit": "",
                        "allocation_status": "invalid",
                    },
                ],
            },
        },
    )

    findings = _findings(snapshot)

    assert ExportValidationCode.INVALID_NETWORK_TOPOLOGY in _codes(findings)
    assert ExportValidationCode.INVALID_UNITS in _codes(findings)
    assert ExportValidationCode.INVALID_RELATIONSHIP_REFERENCE in _codes(findings)
    assert any(
        finding.entity_type == "damper"
        and finding.code is ExportValidationCode.UNSUPPORTED_EXPORT_METADATA
        for finding in findings
    )


def test_validation_rejects_current_dependency_without_fingerprint_provenance():
    room = RoomExportSnapshot(
        project_room_id="ROOM-1",
        system_id="SYS-1",
        name="Office",
        exterior_polygon_m=_room().exterior_polygon_m,
        dependency_status="CURRENT",
        metadata={
            "dependency_graph": {
                "room_geometry": {
                    "status": "CURRENT",
                    "revision": 1,
                    "upstream": {},
                },
            },
        },
    )

    findings = _findings(_snapshot(rooms=(room,)))

    assert ExportValidationCode.STALE_DEPENDENCY in _codes(findings)
    assert any(
        finding.code is ExportValidationCode.STALE_DEPENDENCY
        and finding.severity is ExportValidationSeverity.ERROR
        for finding in findings
    )


def test_validation_flags_missing_cad_context_bad_conversion_and_unsupported_geometry():
    missing_context = RelationshipExportSnapshot(
        relationship_id="CAD-REL",
        relationship_type="cad_segment_network",
        status="resolved",
        source="manual",
        network_id="SUP-1",
        cad_handle="H1",
        segment_ids=("S1",),
        metadata={"source_metadata": {"cad_drawing_id": "DRAW-1"}},
    )
    unsupported = CadSpatialGeometryRef(
        cad_handle="H2",
        entity_kind="CIRCLE",
        layer="HVAC",
        points_m=((1.0, 1.0),),
        source_units="unitless",
        source_to_m_scale=2.0,
        drawing_id="DRAW-2",
    )

    findings = _findings(_snapshot(
        relationships=(missing_context,),
        cad_references=(unsupported,),
    ))

    assert ExportValidationCode.MISSING_CAD_CONTEXT in _codes(findings)
    assert ExportValidationCode.INVALID_CAD_CONVERSION in _codes(findings)
    assert ExportValidationCode.UNSUPPORTED_GEOMETRY in _codes(findings)


def test_validation_catches_non_finite_coordinates_and_preserves_input_snapshot():
    ref = CadSpatialGeometryRef(
        cad_handle="H1",
        entity_kind="LINE",
        layer="HVAC",
        points_m=((0.0, 0.0), (1.0, 0.0)),
        source_units="meters",
        source_to_m_scale=1.0,
        drawing_id="DRAW-1",
    )
    object.__setattr__(ref, "points_m", ((math.inf, 0.0), (1.0, 0.0)))
    snapshot = _snapshot(cad_references=(ref,))
    metadata_before = dict(snapshot.metadata)

    findings = _findings(snapshot)

    assert ExportValidationCode.INVALID_COORDINATES in _codes(findings)
    assert dict(snapshot.metadata) == metadata_before


def test_readiness_distinguishes_partial_export_from_missing_spatial_routes(tmp_path):
    room_service = _service()
    relationships = ProjectRelationshipRegistry((), project_key="PROJECT-1")
    request = ProjectCadExportRequest(
        destination_path=tmp_path / "project.dxf",
        project_key="PROJECT-1",
    )
    original = room_service.to_dict()

    workflow = build_project_cad_export_workflow(
        request,
        project_room_service=room_service,
        project_relationships=relationships,
        p4_state={
            "networks": {
                "SUP-1": {
                    "system_id": "SYS-1",
                    "network": {
                        "network_id": "SUP-1",
                        "network_type": "SUPPLY",
                        "source_node_id": "N0",
                        "nodes": [{"node_id": "N0", "node_type": "SOURCE"}],
                        "segments": [],
                        "terminals": [],
                    },
                    "result_snapshot": {},
                },
            },
        },
    )

    assert workflow.readiness.snapshot_built
    assert workflow.readiness.structurally_valid
    assert workflow.readiness.dxf_export_possible
    assert not workflow.readiness.full_spatial_coverage
    assert workflow.readiness.state is ExportReadiness.READY_WITH_WARNINGS
    assert workflow.result.readiness is workflow.readiness.state
    assert room_service.to_dict() == original


def test_readiness_blocks_snapshot_with_no_supported_geometry(tmp_path):
    room_service = ProjectRoomService()
    relationships = ProjectRelationshipRegistry((), project_key=None)
    request = ProjectCadExportRequest(destination_path=tmp_path / "empty.dxf")

    workflow = build_project_cad_export_workflow(
        request,
        project_room_service=room_service,
        project_relationships=relationships,
    )

    assert workflow.readiness.snapshot_built
    assert workflow.readiness.structurally_valid
    assert not workflow.readiness.dxf_export_possible
    assert workflow.readiness.state is ExportReadiness.NOT_READY
    assert ExportValidationCode.MISSING_EXPORT_GEOMETRY in _codes(
        workflow.readiness.findings
    )
