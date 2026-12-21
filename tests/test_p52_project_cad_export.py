"""P5.2-B/C tests: Immutable models and snapshot construction."""
from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from integration.project_cad_export import (
    CadSpatialGeometryRef,
    ConfirmedSelectionSummary,
    DataAvailability,
    DuctNetworkExportSnapshot,
    DuctNodeSnapshot,
    DuctSegmentSnapshot,
    EquipmentDimensions,
    EquipmentPlacementSnapshot,
    ExportReadiness,
    ExportUnsupportedEntry,
    ExportValidationCode,
    ExportValidationFinding,
    ExportValidationSeverity,
    NetworkSpatialAvailability,
    ProjectCadExportRequest,
    ProjectCadExportResult,
    ProjectCadExportSnapshot,
    RelationshipExportSnapshot,
    RoomExportSnapshot,
    SpatialPlacement,
    TerminalPlacementSnapshot,
    VerifiedCadDrawingContext,
    VerifiedSpatialPlacement,
    build_project_cad_export_snapshot,
)
from duct_design.cad.models import CadEntity, CadEntityKind, CadImport
from duct_design.cad.workflow import geometry_signature
from integration.project_relationships import (
    AirTerminalKind,
    ProjectRelationship,
    ProjectRelationshipRegistry,
    RelationshipSource,
    RelationshipStatus,
    RelationshipType,
)
from integration.project_room_service import ProjectRoomService, RoomCandidate
from integration.referential_integrity import CadDrawingContext

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_export_request_construction_and_validation(tmp_path):
    target = tmp_path / "out" / "unified.dxf"
    req = ProjectCadExportRequest(
        destination_path=str(target),
        project_key="proj-001",
        overwrite=True,
    )
    assert req.destination_path == target
    assert isinstance(req.destination_path, Path)
    assert req.project_key == "proj-001"
    assert req.overwrite is True

    default_req = ProjectCadExportRequest(destination_path=target)
    assert default_req.project_key is None
    assert default_req.overwrite is False

    with pytest.raises(ValueError):
        ProjectCadExportRequest(destination_path="   ")
    with pytest.raises(TypeError):
        ProjectCadExportRequest(destination_path=target, overwrite="yes")  # type: ignore[arg-type]


def test_multi_room_snapshot_preserves_canonical_ids_and_equipment_identities():
    room_1 = RoomExportSnapshot(
        project_room_id="canonical-room-101",
        system_id="SYS-1",
        name="Living Room",
        exterior_polygon_m=[(0.0, 0.0), (6.0, 0.0), (6.0, 5.0), (0.0, 5.0)],  # type: ignore[arg-type]
        interior_holes_m=[[(1.0, 1.0), (2.0, 1.0), (2.0, 2.0), (1.0, 2.0)]],  # type: ignore[arg-type]
        area_m2=29.0,
        perimeter_m=22.0,
        ceiling_height_m=3.2,
        geometry_revision=4,
        validation_status="valid",
        source="cad",
        source_drawing="floor1.dxf",
        source_identifiers={"handle": "A10"},
        source_layers=["A-AREA"],
        metadata={"tag": "LR-1"},
    )
    room_2 = RoomExportSnapshot(
        project_room_id="canonical-room-102",
        system_id="SYS-1",
        name="Bedroom",
        exterior_polygon_m=((6.0, 0.0), (11.0, 0.0), (11.0, 4.0), (6.0, 4.0)),
        area_m2=20.0,
        perimeter_m=18.0,
        ceiling_height_m=3.0,
        geometry_revision=2,
        validation_status="valid",
    )

    confirmed = ConfirmedSelectionSummary(
        selection_id="sel-55",
        equipment_id="eq-55",
        system_id="SYS-1",
        room_id="canonical-room-101",
        catalog_id="cat-1",
        catalog_version="2026.1",
        catalog_sha256="abc123",
        manufacturer="Carrier",
        model="53QDMT60-518",
        catalog_airflow_cfm=992.0,
        selected_operating_airflow_cfm=992.0,
        available_esp_inwg=0.04,
        selection_confirmed=True,
        confirmation_status="confirmed",
        dependency_status="CURRENT",
    )
    idu = EquipmentPlacementSnapshot(
        equipment_role="indoor_unit",
        persistent_id="IDU-PERSIST-01",
        identity_availability=DataAvailability.AVAILABLE,
        system_id="SYS-1",
        room_id="canonical-room-101",
        served_room_ids=("canonical-room-101", "canonical-room-102"),
        placement=SpatialPlacement(
            availability=DataAvailability.AVAILABLE,
            x_m=3.0,
            y_m=2.5,
            rotation_deg=90.0,
            anchor="center",
            source="room_designer",
        ),
        confirmed_selection=confirmed,
    )
    odu = EquipmentPlacementSnapshot(
        equipment_role="outdoor_unit",
        persistent_id="ODU-PERSIST-01",
        identity_availability=DataAvailability.AVAILABLE,
        system_id="SYS-1",
        room_id=None,
        connected_indoor_unit_ids=("IDU-PERSIST-01",),
        placement=SpatialPlacement(
            availability=DataAvailability.AVAILABLE,
            x_m=15.0,
            y_m=-3.0,
            rotation_deg=180.0,
            source="project_components",
        ),
        dimensions=EquipmentDimensions(
            availability=DataAvailability.AVAILABLE,
            width_m=1.008,
            depth_m=0.962,
            height_m=0.414,
        ),
    )
    snap = ProjectCadExportSnapshot(
        project_key="proj-key-1",
        project_name="Demo Villa",
        schema_version=8,
        dependency_status="CURRENT",
        rooms=(room_1, room_2),
        equipment=(idu, odu),
    )

    assert [r.project_room_id for r in snap.rooms] == [
        "canonical-room-101",
        "canonical-room-102",
    ]
    assert snap.equipment[0].persistent_id == "IDU-PERSIST-01"
    assert snap.equipment[0].confirmed_selection is confirmed
    assert snap.equipment[1].persistent_id == "ODU-PERSIST-01"
    assert snap.equipment[1].connected_indoor_unit_ids == ("IDU-PERSIST-01",)


def test_preserves_relationships_and_duct_networks():
    rel = RelationshipExportSnapshot(
        relationship_id="rel-room-idu-1",
        relationship_type="room_indoor_unit",
        status="resolved",
        source="manual",
        room_id="canonical-room-101",
        indoor_unit_id="IDU-PERSIST-01",
        system_id="SYS-1",
        room_geometry_revision=4,
    )
    cad_seg_ref = CadSpatialGeometryRef(
        cad_handle="SEG-HANDLE-1",
        entity_kind="LINE",
        layer="M-HVAC-SUP-DUCT",
        availability=DataAvailability.AVAILABLE,
        points_m=((3.0, 2.5), (5.0, 2.5)),
        source_units="meters",
        drawing_id="dwg-1",
        drawing_revision="r1",
    )
    node_src = DuctNodeSnapshot(
        node_id="N-SRC",
        node_type="SOURCE",
        placement=SpatialPlacement(
            availability=DataAvailability.AVAILABLE, x_m=3.0, y_m=2.5,
        ),
    )
    node_term = DuctNodeSnapshot(
        node_id="N-T1",
        node_type="TERMINAL",
        placement=SpatialPlacement.unavailable(DataAvailability.COORDINATE_UNAVAILABLE),
    )
    seg = DuctSegmentSnapshot(
        segment_id="SEG-1",
        start_node_id="N-SRC",
        end_node_id="N-T1",
        length_ft=12.5,
        airflow_cfm=396.0,
        width_in=12.0,
        height_in=10.0,
        cad_ref=cad_seg_ref,
        geometry_availability=DataAvailability.AVAILABLE,
    )
    net = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="N-SRC",
        system_id="SYS-1",
        source_airflow_cfm=992.0,
        mapped_room_ids=("canonical-room-101",),
        nodes=(node_src, node_term),
        segments=(seg,),
        spatial_availability=NetworkSpatialAvailability.AVAILABLE,
        dependency_status="CURRENT",
        input_fingerprint="in-fp-1",
        result_fingerprint="out-fp-1",
    )
    term = TerminalPlacementSnapshot(
        air_terminal_id="RG-101",
        identity_availability=DataAvailability.AVAILABLE,
        air_terminal_kind="return_grille",
        project_room_id="canonical-room-101",
        system_id="SYS-1",
        terminal_id="T-RET-1",
        network_id="RET-1",
        node_id="N-RET-1",
        airflow_cfm=396.0,
        placement=SpatialPlacement.unavailable(DataAvailability.COORDINATE_UNAVAILABLE),
        dependency_status="CURRENT",
    )
    snap = ProjectCadExportSnapshot(
        project_key="proj-key-1",
        relationships=(rel,),
        networks=(net,),
        terminals=(term,),
        cad_references=(cad_seg_ref,),
    )

    assert snap.relationships[0].relationship_id == "rel-room-idu-1"
    assert snap.relationships[0].status == "resolved"
    assert snap.networks[0].network_id == "SUP-1"
    assert snap.networks[0].segments[0].cad_ref is cad_seg_ref
    assert snap.terminals[0].placement.availability is DataAvailability.COORDINATE_UNAVAILABLE


def test_distinguishes_missing_coordinates_from_valid_zero_and_unavailable_cad():
    valid_origin = SpatialPlacement(
        availability=DataAvailability.AVAILABLE,
        x_m=0.0,
        y_m=0.0,
        rotation_deg=0.0,
    )
    assert valid_origin.has_coordinates is True
    assert valid_origin.x_m == 0.0
    assert valid_origin.y_m == 0.0
    assert valid_origin.rotation_deg == 0.0

    missing_coords = SpatialPlacement.unavailable(
        DataAvailability.COORDINATE_UNAVAILABLE,
        detail="No physical coordinate assigned",
    )
    assert missing_coords.has_coordinates is False
    assert missing_coords.x_m is None
    assert missing_coords.y_m is None
    assert missing_coords.rotation_deg is None

    unconfirmed_place = SpatialPlacement.unavailable(DataAvailability.PLACEMENT_NOT_CONFIRMED)
    assert unconfirmed_place.availability is DataAvailability.PLACEMENT_NOT_CONFIRMED
    assert unconfirmed_place.x_m is None

    missing_cad = CadSpatialGeometryRef(
        cad_handle="H-MISSING",
        entity_kind="LWPOLYLINE",
        layer="A-WALL",
        availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
        points_m=(),
    )
    assert missing_cad.availability is DataAvailability.CAD_GEOMETRY_UNAVAILABLE
    assert missing_cad.points_m == ()

    with pytest.raises(ValueError):
        SpatialPlacement(availability=DataAvailability.AVAILABLE, x_m=None, y_m=0.0)
    with pytest.raises(ValueError):
        SpatialPlacement(availability=DataAvailability.COORDINATE_UNAVAILABLE, x_m=0.0, y_m=0.0)
    with pytest.raises(ValueError):
        CadSpatialGeometryRef(
            cad_handle="H-BAD",
            entity_kind="LINE",
            layer="0",
            availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
            points_m=((0.0, 0.0), (1.0, 1.0)),
        )
    with pytest.raises(ValueError):
        EquipmentPlacementSnapshot(
            equipment_role="indoor_unit",
            persistent_id="IDU-UNEXPECTED",
            identity_availability=DataAvailability.IDENTITY_UNAVAILABLE,
        )


def test_nested_immutability_prevents_mutation_of_caller_or_snapshot_data():
    caller_poly = [(0.0, 0.0), (4.0, 0.0), (4.0, 4.0)]
    caller_holes = [[(1.0, 1.0), (2.0, 1.0), (2.0, 2.0)]]
    caller_ids = {"dxf_handle": "H1"}
    caller_meta = {"nested": {"items": [1, 2], "label": "orig"}}

    room = RoomExportSnapshot(
        project_room_id="r-immut",
        system_id="S1",
        name="Room 1",
        exterior_polygon_m=caller_poly,  # type: ignore[arg-type]
        interior_holes_m=caller_holes,  # type: ignore[arg-type]
        source_identifiers=caller_ids,
        metadata=caller_meta,  # type: ignore[arg-type]
    )
    caller_poly.append((99.0, 99.0))
    caller_holes[0].append((3.0, 3.0))
    caller_ids["dxf_handle"] = "MUTATED"
    caller_meta["nested"]["items"].append(999)
    caller_meta["nested"]["label"] = "MUTATED"

    assert len(room.exterior_polygon_m) == 3
    assert isinstance(room.exterior_polygon_m, tuple)
    assert len(room.interior_holes_m[0]) == 3
    assert isinstance(room.interior_holes_m, tuple)
    assert room.source_identifiers["dxf_handle"] == "H1"
    assert room.metadata["nested"]["items"] == (1, 2)  # type: ignore[index]
    assert room.metadata["nested"]["label"] == "orig"  # type: ignore[index]

    with pytest.raises(TypeError):
        room.source_identifiers["x"] = "y"  # type: ignore[index]
    with pytest.raises(TypeError):
        room.metadata["k"] = "v"  # type: ignore[index]
    with pytest.raises(TypeError):
        room.metadata["nested"]["label"] = "bad"  # type: ignore[index]


def test_snapshot_freezes_set_metadata_in_deterministic_order():
    snapshot = ProjectCadExportSnapshot(
        metadata={"source_values": {"zeta", "alpha", "middle"}}
    )

    assert snapshot.metadata["source_values"] == ("alpha", "middle", "zeta")


def test_validation_finding_codes_and_export_result_readiness(tmp_path):
    assert {c.value for c in ExportValidationCode} == {
        "MISSING_ROOM_GEOMETRY",
        "INVALID_ROOM_GEOMETRY",
        "MISSING_PERSISTENT_IDENTITY",
        "INVALID_RELATIONSHIP_REFERENCE",
        "STALE_DEPENDENCY",
        "UNCONFIRMED_EQUIPMENT_SELECTION",
        "MISSING_SPATIAL_NETWORK_GEOMETRY",
        "UNSUPPORTED_EXPORT_METADATA",
        "DUPLICATE_IDENTITY",
        "INVALID_UNITS",
        "INVALID_PLACEMENT",
        "INVALID_COORDINATES",
        "INVALID_NETWORK_TOPOLOGY",
        "INVALID_RELATIONSHIP_STATUS",
        "MISSING_CAD_CONTEXT",
        "INVALID_CAD_CONVERSION",
        "UNSUPPORTED_GEOMETRY",
        "MISSING_EXPORT_GEOMETRY",
        "PROJECT_IDENTITY_CONFLICT",
    }

    req = ProjectCadExportRequest(destination_path=tmp_path / "p5.dxf")
    err_finding = ExportValidationFinding(
        code=ExportValidationCode.STALE_DEPENDENCY,
        severity=ExportValidationSeverity.ERROR,
        entity_type="duct_network",
        entity_id="SUP-1",
        message="Supply network result is STALE.",
    )
    warn_finding = ExportValidationFinding(
        code=ExportValidationCode.UNSUPPORTED_EXPORT_METADATA,
        severity=ExportValidationSeverity.WARNING,
        entity_type="room",
        entity_id="r-1",
        message="Custom metadata field omitted.",
    )
    snap = ProjectCadExportSnapshot(
        project_key="proj-1",
        unsupported_items=(
            ExportUnsupportedEntry("room", "r-1", "legacy_note", "Not supported in CAD"),
        ),
    )

    blocked = ProjectCadExportResult(
        request=req,
        snapshot=snap,
        findings=(err_finding,),
        readiness=ExportReadiness.NOT_READY,
    )
    assert blocked.is_ready is False
    assert blocked.findings[0].code is ExportValidationCode.STALE_DEPENDENCY

    ready_warn = ProjectCadExportResult(
        request=req,
        snapshot=snap,
        findings=(warn_finding,),
        readiness=ExportReadiness.READY_WITH_WARNINGS,
    )
    assert ready_warn.is_ready is True

    with pytest.raises(ValueError):
        ProjectCadExportResult(request=req, snapshot=None, readiness=ExportReadiness.READY)
    with pytest.raises(ValueError):
        ProjectCadExportResult(
            request=req,
            snapshot=snap,
            findings=(err_finding,),
            readiness=ExportReadiness.READY,
        )


def test_cad_coordinate_unit_contract_and_conversion_provenance():
    # 1. Metre source with scale 1.0 (defaulted or explicit)
    m_default = CadSpatialGeometryRef(
        cad_handle="H-M1",
        entity_kind="LINE",
        layer="M-DUCT",
        source_units="meters",
        points_m=((0.0, 0.0), (5.0, 0.0)),
    )
    assert m_default.source_to_m_scale == 1.0

    m_explicit = CadSpatialGeometryRef(
        cad_handle="H-M2",
        entity_kind="LINE",
        layer="M-DUCT",
        source_units="metres",
        source_to_m_scale=1.0,
        points_m=((0.0, 0.0), (5.0, 0.0)),
    )
    assert m_explicit.source_to_m_scale == 1.0
    with pytest.raises(ValueError):
        CadSpatialGeometryRef(
            cad_handle="H-M-BAD",
            entity_kind="LINE",
            layer="M-DUCT",
            source_units="meters",
            source_to_m_scale=0.0254,
            points_m=((0.0, 0.0), (5.0, 0.0)),
        )

    # 2 & 6. Non-metre source with explicit positive scale preserves points_m verbatim (provenance only)
    in_ref = CadSpatialGeometryRef(
        cad_handle="H-IN",
        entity_kind="LINE",
        layer="M-DUCT",
        source_units="inches",
        source_to_m_scale=0.0254,
        points_m=((1.0, 2.0), (3.0, 4.0)),
    )
    assert in_ref.source_units == "inches"
    assert in_ref.source_to_m_scale == pytest.approx(0.0254)
    assert in_ref.points_m == ((1.0, 2.0), (3.0, 4.0))

    # 3. Missing conversion factor or identity 1.0 scale for non-metre source rejected
    with pytest.raises(ValueError):
        CadSpatialGeometryRef(
            cad_handle="H-IN-MISSING",
            entity_kind="LINE",
            layer="M-DUCT",
            source_units="inches",
            points_m=((10.0, 0.0), (20.0, 0.0)),
        )
    with pytest.raises(ValueError):
        CadSpatialGeometryRef(
            cad_handle="H-IN-ONE",
            entity_kind="LINE",
            layer="M-DUCT",
            source_units="inches",
            source_to_m_scale=1.0,
            points_m=((10.0, 0.0), (20.0, 0.0)),
        )

    # 4. Zero, negative, NaN, inf, bool scales rejected
    for bad_scale in (0.0, -0.0254, float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            CadSpatialGeometryRef(
                cad_handle="H-BAD-SCALE",
                entity_kind="LINE",
                layer="M-DUCT",
                source_units="inches",
                source_to_m_scale=bad_scale,
                points_m=((0.0, 0.0), (1.0, 0.0)),
            )
    with pytest.raises(TypeError):
        CadSpatialGeometryRef(
            cad_handle="H-BOOL-SCALE",
            entity_kind="LINE",
            layer="M-DUCT",
            source_units="inches",
            source_to_m_scale=True,  # type: ignore[arg-type]
            points_m=((0.0, 0.0), (1.0, 0.0)),
        )

    # 5. Unknown/unitless source units cannot claim AVAILABLE without explicit verified scale
    for unit_name in ("unitless", "unknown", "custom_units"):
        with pytest.raises(ValueError):
            CadSpatialGeometryRef(
                cad_handle="H-UNITLESS",
                entity_kind="LINE",
                layer="M-DUCT",
                source_units=unit_name,
                availability=DataAvailability.AVAILABLE,
                points_m=((0.0, 0.0), (1.0, 0.0)),
            )
        unavail = CadSpatialGeometryRef(
            cad_handle="H-UNITLESS-OFF",
            entity_kind="LINE",
            layer="M-DUCT",
            source_units=unit_name,
            availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
        )
        assert unavail.availability is DataAvailability.CAD_GEOMETRY_UNAVAILABLE

    verified_unitless = CadSpatialGeometryRef(
        cad_handle="H-UNITLESS-OK",
        entity_kind="LINE",
        layer="M-DUCT",
        source_units="unitless",
        source_to_m_scale=0.001,
        availability=DataAvailability.AVAILABLE,
        points_m=((0.0, 0.0), (2.5, 0.0)),
    )
    assert verified_unitless.source_to_m_scale == pytest.approx(0.001)


def test_availability_and_geometry_consistency_rules():
    # RoomExportSnapshot: AVAILABLE requires >= 3 valid vertices; unavailable forbids polygons
    with pytest.raises(ValueError):
        RoomExportSnapshot(
            project_room_id="r-empty",
            system_id="S1",
            name="Empty",
            geometry_availability=DataAvailability.AVAILABLE,
            exterior_polygon_m=(),
        )
    with pytest.raises(ValueError):
        RoomExportSnapshot(
            project_room_id="r-two",
            system_id="S1",
            name="LineRoom",
            geometry_availability=DataAvailability.AVAILABLE,
            exterior_polygon_m=((0.0, 0.0), (5.0, 0.0)),
        )
    with pytest.raises(ValueError):
        RoomExportSnapshot(
            project_room_id="r-unavail-poly",
            system_id="S1",
            name="Contradiction",
            geometry_availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
            exterior_polygon_m=((0.0, 0.0), (5.0, 0.0), (5.0, 4.0)),
        )
    unavail_room = RoomExportSnapshot(
        project_room_id="r-unavail-ok",
        system_id="S1",
        name="HAP Only Room",
        geometry_availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
    )
    assert unavail_room.exterior_polygon_m == ()

    # CadSpatialGeometryRef: AVAILABLE requires non-empty points_m
    with pytest.raises(ValueError):
        CadSpatialGeometryRef(
            cad_handle="H-EMPTY",
            entity_kind="LINE",
            layer="0",
            source_units="meters",
            availability=DataAvailability.AVAILABLE,
            points_m=(),
        )

    # DuctSegmentSnapshot & DuctNetworkExportSnapshot consistency
    cad_ok = CadSpatialGeometryRef(
        cad_handle="H-SEG",
        entity_kind="LINE",
        layer="M-SUP",
        source_units="meters",
        points_m=((0.0, 0.0), (4.0, 0.0)),
    )
    seg_ok = DuctSegmentSnapshot(
        segment_id="SEG-OK",
        start_node_id="N1",
        end_node_id="N2",
        length_ft=10.0,
        cad_ref=cad_ok,
        geometry_availability=DataAvailability.AVAILABLE,
    )
    seg_no = DuctSegmentSnapshot(
        segment_id="SEG-NO",
        start_node_id="N2",
        end_node_id="N3",
        length_ft=8.0,
        cad_ref=None,
        geometry_availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
    )

    with pytest.raises(ValueError):
        DuctSegmentSnapshot(
            segment_id="SEG-BAD1",
            start_node_id="N1",
            end_node_id="N2",
            length_ft=10.0,
            cad_ref=None,
            geometry_availability=DataAvailability.AVAILABLE,
        )
    with pytest.raises(ValueError):
        DuctSegmentSnapshot(
            segment_id="SEG-BAD2",
            start_node_id="N1",
            end_node_id="N2",
            length_ft=10.0,
            cad_ref=cad_ok,
            geometry_availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
        )

    # Contradictory network availability combinations rejected
    with pytest.raises(ValueError):
        DuctNetworkExportSnapshot(
            network_id="NET-1",
            network_type="SUPPLY",
            source_node_id="N1",
            segments=(seg_ok,),
            spatial_availability=NetworkSpatialAvailability.UNAVAILABLE,
        )
    with pytest.raises(ValueError):
        DuctNetworkExportSnapshot(
            network_id="NET-2",
            network_type="SUPPLY",
            source_node_id="N1",
            segments=(seg_no,),
            spatial_availability=NetworkSpatialAvailability.AVAILABLE,
        )
    with pytest.raises(ValueError):
        DuctNetworkExportSnapshot(
            network_id="NET-EMPTY",
            network_type="SUPPLY",
            source_node_id="N1",
            segments=(),
            spatial_availability=NetworkSpatialAvailability.AVAILABLE,
        )
    with pytest.raises(ValueError):
        DuctNetworkExportSnapshot(
            network_id="NET-PARTIAL-AS-FULL",
            network_type="SUPPLY",
            source_node_id="N1",
            segments=(seg_ok, seg_no),
            spatial_availability=NetworkSpatialAvailability.AVAILABLE,
        )
    with pytest.raises(ValueError):
        DuctNetworkExportSnapshot(
            network_id="NET-FULL-AS-PARTIAL",
            network_type="SUPPLY",
            source_node_id="N1",
            segments=(seg_ok,),
            spatial_availability=NetworkSpatialAvailability.PARTIAL,
        )

    partial_net = DuctNetworkExportSnapshot(
        network_id="NET-PARTIAL",
        network_type="SUPPLY",
        source_node_id="N1",
        segments=(seg_ok, seg_no),
    )
    assert partial_net.spatial_availability is NetworkSpatialAvailability.PARTIAL


def test_source_adapter_diagnostics_are_part_of_export_readiness(tmp_path):
    from integration.project_cad_export_service import ProjectCadExportService

    rooms = _builder_room_service()
    relationships = _builder_registry()
    request = ProjectCadExportRequest(destination_path=tmp_path / "source-warning.dxf")

    workflow = ProjectCadExportService().prepare(
        request,
        project_room_service=rooms,
        project_relationships=relationships,
        source_diagnostics=(
            "Diffuser AT-7 does not match the current canonical room revision.",
            "CAD source fingerprint does not match the persisted drawing identity.",
        ),
    )

    diagnostics = [
        finding
        for finding in workflow.readiness.findings
        if finding.entity_type == "source_evidence"
    ]
    assert len(diagnostics) == 2
    assert all(finding.severity is ExportValidationSeverity.WARNING for finding in diagnostics)
    assert workflow.readiness.state is ExportReadiness.READY_WITH_WARNINGS
    assert workflow.readiness.dxf_export_possible is True
    assert workflow.readiness.full_spatial_coverage is False
    assert workflow.result.findings == workflow.readiness.findings

    with pytest.raises(ValueError, match="source_diagnostics"):
        ProjectCadExportService().prepare(
            request,
            project_room_service=rooms,
            project_relationships=relationships,
            source_diagnostics=(" ",),
        )


def test_export_result_readiness_invariants(tmp_path):
    req = ProjectCadExportRequest(destination_path=tmp_path / "readiness.dxf")
    snap = ProjectCadExportSnapshot(project_key="proj-r")
    info_f = ExportValidationFinding(
        code=ExportValidationCode.MISSING_SPATIAL_NETWORK_GEOMETRY,
        severity=ExportValidationSeverity.INFO,
        entity_type="network",
        entity_id="SUP-1",
        message="Informational note.",
    )
    warn_f = ExportValidationFinding(
        code=ExportValidationCode.UNSUPPORTED_EXPORT_METADATA,
        severity=ExportValidationSeverity.WARNING,
        entity_type="room",
        entity_id="R-1",
        message="Warning note.",
    )
    err_f = ExportValidationFinding(
        code=ExportValidationCode.STALE_DEPENDENCY,
        severity=ExportValidationSeverity.ERROR,
        entity_type="room",
        entity_id="R-1",
        message="Stale blocker.",
    )

    # Valid combinations + derivation
    res_info = ProjectCadExportResult(request=req, snapshot=snap, findings=(info_f,))
    assert res_info.readiness is ExportReadiness.READY
    assert res_info.is_ready is True

    res_warn_info = ProjectCadExportResult(request=req, snapshot=snap, findings=(warn_f, info_f))
    assert res_warn_info.readiness is ExportReadiness.READY_WITH_WARNINGS
    assert res_warn_info.is_ready is True

    res_not_ready_no_snap = ProjectCadExportResult(request=req, snapshot=None)
    assert res_not_ready_no_snap.readiness is ExportReadiness.NOT_READY
    assert res_not_ready_no_snap.is_ready is False

    res_not_ready_warn = ProjectCadExportResult(
        request=req, snapshot=snap, findings=(warn_f,), readiness=ExportReadiness.NOT_READY
    )
    assert res_not_ready_warn.readiness is ExportReadiness.NOT_READY
    assert res_not_ready_warn.is_ready is False

    # Rejected invalid combinations
    with pytest.raises(ValueError):
        ProjectCadExportResult(
            request=req, snapshot=snap, findings=(warn_f,), readiness=ExportReadiness.READY
        )
    with pytest.raises(ValueError):
        ProjectCadExportResult(
            request=req, snapshot=snap, findings=(info_f,), readiness=ExportReadiness.READY_WITH_WARNINGS
        )
    with pytest.raises(ValueError):
        ProjectCadExportResult(
            request=req, snapshot=snap, findings=(err_f, warn_f), readiness=ExportReadiness.READY_WITH_WARNINGS
        )
    with pytest.raises(ValueError):
        ProjectCadExportResult(
            request=req, snapshot=None, findings=(warn_f,), readiness=ExportReadiness.READY_WITH_WARNINGS
        )


def test_string_and_identity_safety_rejects_arbitrary_objects_and_preserves_ids():
    live_obj = SimpleNamespace(create_snapshot=lambda: None)
    arbitrary_obj = object()

    # 1. Live object or int in string collection
    with pytest.raises(TypeError):
        RoomExportSnapshot(
            project_room_id="room-1",
            system_id="SYS-1",
            name="Room",
            exterior_polygon_m=((0.0, 0.0), (4.0, 0.0), (4.0, 4.0)),
            source_layers=[live_obj],  # type: ignore[list-item]
        )
    with pytest.raises(TypeError):
        RelationshipExportSnapshot(
            relationship_id="rel-1",
            relationship_type="room_terminal",
            status="resolved",
            source="manual",
            segment_ids=[123],  # type: ignore[list-item]
        )

    # 2 & 4. Live object or numeric ID in relationship ID or other required IDs
    for bad_id in (live_obj, arbitrary_obj, 42, True, ["x"], {"id": "x"}):
        with pytest.raises(TypeError):
            RelationshipExportSnapshot(
                relationship_id=bad_id,  # type: ignore[arg-type]
                relationship_type="room_indoor_unit",
                status="resolved",
                source="manual",
            )
        with pytest.raises(TypeError):
            RelationshipExportSnapshot(
                relationship_id="rel-1",
                relationship_type="room_indoor_unit",
                status="resolved",
                source="manual",
                room_id=bad_id,  # type: ignore[arg-type]
            )
        with pytest.raises(TypeError):
            DuctNodeSnapshot(node_id="N1", node_type=bad_id)  # type: ignore[arg-type]

    # 3. Live object or non-string in source_identifiers / metadata keys
    with pytest.raises(TypeError):
        RoomExportSnapshot(
            project_room_id="room-1",
            system_id="SYS-1",
            name="Room",
            exterior_polygon_m=((0.0, 0.0), (4.0, 0.0), (4.0, 4.0)),
            source_identifiers={"handle": live_obj},  # type: ignore[dict-item]
        )
    with pytest.raises(TypeError):
        RoomExportSnapshot(
            project_room_id="room-1",
            system_id="SYS-1",
            name="Room",
            exterior_polygon_m=((0.0, 0.0), (4.0, 0.0), (4.0, 4.0)),
            source_identifiers={123: "H1"},  # type: ignore[dict-item]
        )
    with pytest.raises(TypeError):
        ProjectCadExportSnapshot(metadata={arbitrary_obj: "val"})  # type: ignore[dict-item]

    # 5. Blank required ID rejected
    with pytest.raises(ValueError):
        RoomExportSnapshot(
            project_room_id="   ",
            system_id="SYS-1",
            name="Room",
            exterior_polygon_m=((0.0, 0.0), (4.0, 0.0), (4.0, 4.0)),
        )

    # 6 & 7. Optional None accepted; valid canonical ID preserved verbatim without stripping/rewriting
    canonical_with_ws = " canonical-room:A1 "
    rel = RelationshipExportSnapshot(
        relationship_id="rel-exact:01 ",
        relationship_type="room_terminal",
        status="resolved",
        source="manual",
        room_id=canonical_with_ws,
        indoor_unit_id=None,
    )
    assert rel.relationship_id == "rel-exact:01 "
    assert rel.room_id == canonical_with_ws
    assert rel.indoor_unit_id is None


def test_models_reject_live_application_objects_and_have_no_ezdxf_or_qt_imports(tmp_path):
    fake_live_service = SimpleNamespace(create_snapshot=lambda: None)
    fake_live_ctx = SimpleNamespace(
        project_room_service=object(),
        project_relationships=object(),
    )

    with pytest.raises(TypeError):
        ProjectCadExportRequest(destination_path=fake_live_service)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        ProjectCadExportSnapshot(metadata={"ctx": fake_live_ctx})

    source = (REPO_ROOT / "integration" / "project_cad_export.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_roots.add(node.module.split(".")[0])

    assert "ezdxf" not in imported_roots
    assert "PySide6" not in imported_roots
    assert "PyQt5" not in imported_roots
    assert "integration" not in imported_roots
    assert "duct_design" not in imported_roots
    assert "symbols" not in imported_roots


def _builder_room_service(*, project_key="project-1"):
    service = ProjectRoomService()
    service.set_project_context(project_key)
    service.accept(
        "SYS-1",
        [
            RoomCandidate(
                "cad-room-1",
                "Office",
                ((0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)),
                interior_holes_m=(((1.0, 1.0), (2.0, 1.0), (2.0, 2.0), (1.0, 2.0)),),
                source_identifiers={"handle": "ROOM-1"},
                metadata={"source_note": "canonical"},
            ),
            RoomCandidate(
                "cad-room-2",
                "Bedroom",
                ((6.0, 0.0), (10.0, 0.0), (10.0, 4.0), (6.0, 4.0)),
                source_identifiers={"handle": "ROOM-2"},
            ),
        ],
    )
    return service


def _builder_registry(*relationships, project_key="project-1"):
    return ProjectRelationshipRegistry(relationships, project_key=project_key)


def _builder_relationship(
    relationship_type,
    *,
    status=RelationshipStatus.RESOLVED,
    **fields,
):
    return ProjectRelationship.create(
        relationship_type,
        status=status,
        source=RelationshipSource.IMPORTED,
        **fields,
    )


def _builder_selection(*, system_id="SYS-1", room_id="room-1", equipment_id="EQ-1"):
    fields = {
        "selection_id": "SEL-1",
        "system_id": system_id,
        "room_id": room_id,
        "quantity": 1,
        "catalog_id": "CAT-1",
        "catalog_version": "v1",
        "catalog_sha256": "abc123",
        "manufacturer": "Example",
        "model": "Model-1",
        "equipment_id": equipment_id,
        "category": "indoor_unit",
        "catalog_airflow_cfm": 400.0,
        "available_esp_inwg": 0.5,
        "dependency_status": "CURRENT",
        "input_fingerprint": "in-1",
        "result_fingerprint": "out-1",
    }
    return SimpleNamespace(**fields, to_dict=lambda: dict(fields))


def _builder_cad_context(
    entities,
    *,
    units="millimeters",
    target_units="inches",
    scale_to_target=1.0 / 25.4,
    drawing_id="DRAW-1",
    session_id="SESSION-1",
):
    cad = CadImport(
        path="plan.dxf",
        version="AC1027",
        units=units,
        scale_to_target=scale_to_target,
        entities=tuple(entities),
        layers=tuple(sorted({entity.layer for entity in entities})),
        target_units=target_units,
    )
    return CadDrawingContext(drawing_id, cad, session_id)


def _builder_network(network_id, network_type, room_id, terminal_id):
    return {
        "network_id": network_id,
        "network_type": network_type,
        "nodes": [
            {"node_id": f"{network_id}-N0", "node_type": "SOURCE", "name": "Source"},
            {"node_id": f"{network_id}-N1", "node_type": "TERMINAL", "name": "Terminal"},
        ],
        "segments": [
            {
                "segment_id": f"{network_id}-S1",
                "start_node_id": f"{network_id}-N0",
                "end_node_id": f"{network_id}-N1",
                "length_ft": 12.0,
                "airflow_cfm": 240.0,
                "width_in": 10.0,
                "height_in": 8.0,
            },
        ],
        "terminals": [
            {
                "terminal_id": terminal_id,
                "node_id": f"{network_id}-N1",
                "required_airflow_cfm": 240.0,
                "room_id": room_id,
            },
        ],
        "source_node_id": f"{network_id}-N0",
        "sink_node_id": None,
        "source_airflow_cfm": 240.0,
    }


def test_snapshot_builder_preserves_multiple_canonical_rooms_holes_and_is_deterministic():
    service = _builder_room_service()
    before = service.to_dict()
    registry = _builder_registry()

    snapshot = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=registry,
        metadata={"project_name": "Demo", "schema_version": 8},
    )
    repeated = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=registry,
        metadata={"project_name": "Demo", "schema_version": 8},
    )

    assert snapshot == repeated
    assert [room.project_room_id for room in snapshot.rooms] == [
        room.project_room_id for room in service.list_all_rooms()
    ]
    assert snapshot.project_name == "Demo"
    assert snapshot.schema_version == 8
    office = next(room for room in snapshot.rooms if room.name == "Office")
    assert office.interior_holes_m == (
        ((1.0, 1.0), (2.0, 1.0), (2.0, 2.0), (1.0, 2.0)),
    )
    assert office.source_identifiers["handle"] == "ROOM-1"
    assert office.metadata["source_metadata"]["source_note"] == "canonical"
    assert service.to_dict() == before


def test_snapshot_builder_promotes_p4_terminal_pressure_loss_evidence():
    service = _builder_room_service()
    room_id = service.list_rooms("SYS-1")[0].project_room_id
    registry = _builder_registry(
        _builder_relationship(
            RelationshipType.ROOM_TERMINAL,
            room_id=room_id,
            system_id="SYS-1",
            terminal_id="T-1",
            air_terminal_id="DIFF-1",
            air_terminal_kind=AirTerminalKind.DIFFUSER,
        ),
        _builder_relationship(
            RelationshipType.TERMINAL_NETWORK,
            system_id="SYS-1",
            terminal_id="T-1",
            network_id="SUP-1",
            node_id="SUP-1-N1",
        ),
    )
    network = _builder_network("SUP-1", "SUPPLY", room_id, "T-1")
    network["terminals"][0].update({
        "pressure_loss_inwg": 0.05,
        "pressure_loss_provenance": {
            "source": "manufacturer_submittal",
            "reference": "DIFF-1",
        },
    })
    snapshot = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=registry,
        p4_state={
            "networks": {
                "SUP-1": {
                    "system_id": "SYS-1",
                    "network": network,
                },
            },
        },
    )
    terminal = snapshot.terminals[0]
    assert terminal.pressure_loss_inwg == 0.05
    assert terminal.pressure_loss_provenance == {
        "source": "manufacturer_submittal",
        "reference": "DIFF-1",
    }


def test_snapshot_builder_reports_project_identity_conflicts_without_selecting_one():
    service = _builder_room_service(project_key="project-a")
    registry = _builder_registry(project_key="project-b")

    snapshot = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=registry,
        project_key="project-c",
    )

    assert snapshot.project_key is None
    conflicts = [
        item for item in snapshot.unsupported_items
        if item.entity_type == "project" and item.field_name == "project_key"
    ]
    assert len(conflicts) == 1
    assert all(value in conflicts[0].reason for value in ("project-a", "project-b", "project-c"))
    assert snapshot.metadata["project_identity_candidates"] == {
        "explicit": "project-c",
        "room_service": "project-a",
        "relationship_registry": "project-b",
    }


def test_snapshot_builder_separates_indoor_identity_selection_and_verified_placement():
    service = _builder_room_service()
    room_id = service.list_rooms("SYS-1")[0].project_room_id
    registry = _builder_registry()
    selection = _builder_selection(room_id=room_id)
    cart = {
        "SYS-1": {
            "system_id": "SYS-1",
            "canonical_room_id": room_id,
            "indoor_unit_id": "IDU-1",
            "equipment_id": "EQ-1",
            "model": "Model-1",
        }
    }

    unplaced = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=registry,
        cart=cart,
        confirmed_selections={("SYS-1", room_id): selection},
    )
    indoor = next(item for item in unplaced.equipment if item.persistent_id == "IDU-1")
    assert indoor.identity_availability is DataAvailability.AVAILABLE
    assert indoor.placement.availability is DataAvailability.COORDINATE_UNAVAILABLE
    assert indoor.confirmed_selection is not None
    assert indoor.confirmed_selection.selection_confirmed is True

    placed = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=registry,
        cart=cart,
        confirmed_selections={("SYS-1", room_id): selection},
        verified_placements=(
            VerifiedSpatialPlacement(
                entity_type="indoor_unit",
                entity_id="IDU-1",
                system_id="SYS-1",
                room_id=room_id,
                x_m=0.0,
                y_m=0.0,
                source="verified_layout",
            ),
        ),
    )
    placed_indoor = next(item for item in placed.equipment if item.persistent_id == "IDU-1")
    assert placed_indoor.placement.has_coordinates
    assert (placed_indoor.placement.x_m, placed_indoor.placement.y_m) == (0.0, 0.0)


def test_snapshot_builder_keeps_selection_without_physical_equipment_identity():
    service = _builder_room_service()
    room_id = service.list_rooms("SYS-1")[0].project_room_id
    snapshot = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=_builder_registry(),
        confirmed_selections={("SYS-1", room_id): _builder_selection(room_id=room_id)},
    )
    selected = next(item for item in snapshot.equipment if item.confirmed_selection is not None)
    assert selected.persistent_id is None
    assert selected.identity_availability is DataAvailability.IDENTITY_UNAVAILABLE
    assert selected.placement.availability is DataAvailability.PLACEMENT_NOT_CONFIRMED


def test_snapshot_builder_preserves_outdoor_unit_identity_and_real_placement():
    service = _builder_room_service()
    registry = _builder_registry()
    snapshot = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=registry,
        project_components={
            "outdoor_units": [
                {
                    "component_id": "ODU-1",
                    "x_m": 12.5,
                    "y_m": -1.0,
                    "rotation_deg": 90.0,
                    "rotation_verified": True,
                    "width_m": 1.0,
                    "depth_m": 0.8,
                    "height_m": 0.5,
                    "connected_indoor_unit_ids": ["IDU-1"],
                },
            ],
        },
    )
    outdoor = next(item for item in snapshot.equipment if item.persistent_id == "ODU-1")
    assert outdoor.identity_availability is DataAvailability.AVAILABLE
    assert (outdoor.placement.x_m, outdoor.placement.y_m) == (12.5, -1.0)
    assert outdoor.placement.rotation_deg == 90.0
    assert outdoor.dimensions.width_m == 1.0
    assert outdoor.connected_indoor_unit_ids == ("IDU-1",)


def test_snapshot_builder_omits_and_reports_unverified_outdoor_rotation():
    snapshot = build_project_cad_export_snapshot(
        project_room_service=_builder_room_service(),
        project_relationships=_builder_registry(),
        project_components={
            "outdoor_units": [{
                "component_id": "ODU-UNVERIFIED-ROTATION",
                "x_m": 2.0,
                "y_m": 3.0,
                "rotation_deg": 90.0,
            }],
        },
    )

    outdoor = next(
        item for item in snapshot.equipment
        if item.persistent_id == "ODU-UNVERIFIED-ROTATION"
    )
    assert outdoor.placement.rotation_deg is None
    assert any(
        item.entity_type == "outdoor_unit"
        and item.entity_id == "ODU-UNVERIFIED-ROTATION"
        and item.field_name == "rotation_deg"
        for item in snapshot.unsupported_items
    )


def test_snapshot_builder_preserves_outdoor_identity_when_placement_is_unavailable():
    snapshot = build_project_cad_export_snapshot(
        project_room_service=_builder_room_service(),
        project_relationships=_builder_registry(),
        project_components={
            "outdoor_units": [
                {"component_id": "ODU-UNPLACED", "connected_indoor_unit_ids": []},
            ],
        },
    )
    outdoor = next(item for item in snapshot.equipment if item.persistent_id == "ODU-UNPLACED")

    assert outdoor.identity_availability is DataAvailability.AVAILABLE
    assert outdoor.placement.availability is DataAvailability.COORDINATE_UNAVAILABLE
    assert outdoor.dimensions.availability is DataAvailability.METADATA_UNSUPPORTED
    assert any(
        item.entity_id == "ODU-UNPLACED" and item.field_name == "placement"
        for item in snapshot.unsupported_items
    )


def test_snapshot_builder_preserves_terminal_identities_and_withholds_mismatched_placements():
    service = _builder_room_service()
    room_id = service.list_rooms("SYS-1")[0].project_room_id
    diffuser = _builder_relationship(
        RelationshipType.ROOM_TERMINAL,
        room_id=room_id,
        system_id="SYS-1",
        terminal_id="SUP-T1",
        air_terminal_id="DIFF-1",
        air_terminal_kind=AirTerminalKind.DIFFUSER,
    )
    unresolved_return = _builder_relationship(
        RelationshipType.ROOM_TERMINAL,
        status=RelationshipStatus.UNRESOLVED,
        room_id=room_id,
        system_id="SYS-1",
        terminal_id="RET-T1",
        air_terminal_id="RET-1",
        air_terminal_kind=AirTerminalKind.RETURN_GRILLE,
    )
    registry = _builder_registry(diffuser, unresolved_return)
    snapshot = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=registry,
        p4_state={
            "return_terminals": [
                {
                    "return_grille_id": "RET-1",
                    "project_room_id": room_id,
                    "system_id": "SYS-1",
                    "return_airflow_cfm": 120.0,
                },
            ],
        },
        verified_placements=(
            VerifiedSpatialPlacement(
                entity_type="air_terminal",
                entity_id="OTHER-DIFFUSER",
                system_id="SYS-1",
                room_id=room_id,
                x_m=2.0,
                y_m=2.0,
            ),
            VerifiedSpatialPlacement(
                entity_type="air_terminal",
                entity_id="OTHER-RETURN",
                system_id="SYS-1",
                room_id=room_id,
                x_m=3.0,
                y_m=3.0,
            ),
        ),
    )
    by_id = {item.air_terminal_id: item for item in snapshot.terminals}
    assert by_id["DIFF-1"].placement.availability is DataAvailability.COORDINATE_UNAVAILABLE
    assert by_id["RET-1"].air_terminal_kind == "return_grille"
    assert by_id["RET-1"].airflow_cfm == 120.0
    assert by_id["RET-1"].placement.availability is DataAvailability.COORDINATE_UNAVAILABLE
    assert by_id["RET-1"].dependency_status == "NOT_CHECKED"
    assert {item.status for item in snapshot.relationships} == {"resolved", "unresolved"}


def test_snapshot_builder_does_not_match_anonymous_network_terminal_to_return_identity():
    service = _builder_room_service()
    room_id = service.list_rooms("SYS-1")[0].project_room_id
    snapshot = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=_builder_registry(),
        p4_state={
            "return_terminals": [{
                "return_grille_id": "RET-1",
                "project_room_id": room_id,
                "system_id": "SYS-1",
                "placement_id": None,
            }],
            "networks": {
                "SUP-1": {
                    "system_id": "SYS-1",
                    "network": _builder_network("SUP-1", "SUPPLY", room_id, "P4-T1"),
                    "result_snapshot": {},
                },
            },
        },
    )

    return_terminal = next(
        item for item in snapshot.terminals if item.air_terminal_id == "RET-1"
    )
    anonymous_network_terminal = next(
        item for item in snapshot.terminals if item.air_terminal_id is None
    )
    assert return_terminal.air_terminal_kind == "return_grille"
    assert anonymous_network_terminal.terminal_id == "P4-T1"
    assert anonymous_network_terminal.air_terminal_kind != "return_grille"


def test_snapshot_builder_preserves_incorrect_canonical_room_reference_without_placing_terminal():
    service = _builder_room_service()
    relationship = _builder_relationship(
        RelationshipType.ROOM_TERMINAL,
        room_id="missing-canonical-room",
        system_id="SYS-1",
        terminal_id="T-MISSING",
        air_terminal_id="AT-MISSING",
        air_terminal_kind=AirTerminalKind.DIFFUSER,
    )
    snapshot = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=_builder_registry(relationship),
        verified_placements=(
            VerifiedSpatialPlacement(
                entity_type="air_terminal",
                entity_id="AT-MISSING",
                system_id="SYS-1",
                room_id="missing-canonical-room",
                x_m=1.0,
                y_m=1.0,
            ),
        ),
    )
    terminal = snapshot.terminals[0]
    assert terminal.project_room_id == "missing-canonical-room"
    assert terminal.placement.availability is DataAvailability.COORDINATE_UNAVAILABLE
    assert any(
        finding.entity_type == "relationship"
        and finding.entity_id == relationship.relationship_id
        and finding.field_name == "room_id"
        for finding in snapshot.unsupported_items
    )


def test_snapshot_builder_preserves_supply_and_return_topology_without_inventing_routes():
    service = _builder_room_service()
    room_id = service.list_rooms("SYS-1")[0].project_room_id
    relationships = (
        _builder_relationship(
            RelationshipType.ROOM_TERMINAL,
            room_id=room_id,
            system_id="SYS-1",
            terminal_id="SUP-T1",
            air_terminal_id="DIFF-1",
            air_terminal_kind=AirTerminalKind.DIFFUSER,
        ),
        _builder_relationship(
            RelationshipType.TERMINAL_NETWORK,
            system_id="SYS-1",
            terminal_id="SUP-T1",
            network_id="SUP-1",
            node_id="SUP-1-N1",
        ),
        _builder_relationship(
            RelationshipType.ROOM_TERMINAL,
            room_id=room_id,
            system_id="SYS-1",
            terminal_id="RET-T1",
            air_terminal_id="RET-1",
            air_terminal_kind=AirTerminalKind.RETURN_GRILLE,
        ),
        _builder_relationship(
            RelationshipType.TERMINAL_NETWORK,
            system_id="SYS-1",
            terminal_id="RET-T1",
            network_id="RET-1",
            node_id="RET-1-N1",
        ),
    )
    p4_state = {
        "networks": {
            "SUP-1": {
                "system_id": "SYS-1",
                "network": _builder_network("SUP-1", "SUPPLY", room_id, "SUP-T1"),
                "result_snapshot": {
                    "mapped_room_ids": [room_id],
                    "dependency_status": "CURRENT",
                    "input_fingerprint": "in-sup",
                    "result_fingerprint": "out-sup",
                },
            },
            "RET-1": {
                "system_id": "SYS-1",
                "network": _builder_network("RET-1", "RETURN", room_id, "RET-T1"),
                "result_snapshot": {
                    "mapped_room_ids": [room_id],
                    "dependency_status": "STALE",
                    "input_fingerprint": "in-ret",
                    "result_fingerprint": "out-ret",
                },
            },
        },
    }
    snapshot = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=_builder_registry(*relationships),
        p4_state=p4_state,
    )
    networks = {item.network_id: item for item in snapshot.networks}
    assert set(networks) == {"SUP-1", "RET-1"}
    assert networks["SUP-1"].network_type == "SUPPLY"
    assert networks["RET-1"].network_type == "RETURN"
    assert len(networks["SUP-1"].nodes) == 2
    assert networks["SUP-1"].segments[0].segment_id == "SUP-1-S1"
    assert networks["SUP-1"].segments[0].geometry_availability is (
        DataAvailability.CAD_GEOMETRY_UNAVAILABLE
    )
    assert networks["SUP-1"].spatial_availability is NetworkSpatialAvailability.UNAVAILABLE
    assert networks["RET-1"].dependency_status == "STALE"


def test_snapshot_builder_does_not_match_p4_terminal_to_wrong_room_relationship():
    service = _builder_room_service()
    canonical_room_id = service.list_rooms("SYS-1")[0].project_room_id
    relationship = _builder_relationship(
        RelationshipType.ROOM_TERMINAL,
        room_id=canonical_room_id,
        system_id="SYS-1",
        terminal_id="SUP-T1",
        air_terminal_id="DIFF-1",
        air_terminal_kind=AirTerminalKind.DIFFUSER,
    )
    network = _builder_network(
        "SUP-1",
        "SUPPLY",
        "different-room-id",
        "SUP-T1",
    )
    snapshot = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=_builder_registry(relationship),
        p4_state={
            "networks": {
                "SUP-1": {
                    "system_id": "SYS-1",
                    "network": network,
                    "result_snapshot": {},
                },
            },
        },
    )

    identified = next(item for item in snapshot.terminals if item.air_terminal_id == "DIFF-1")
    unlinked = next(item for item in snapshot.terminals if item.air_terminal_id is None)
    assert identified.network_id is None
    assert identified.project_room_id == canonical_room_id
    assert unlinked.terminal_id == "SUP-T1"
    assert unlinked.identity_availability is DataAvailability.IDENTITY_UNAVAILABLE
    assert any(
        item.entity_id == "SUP-T1" and "conflicts" in item.reason
        for item in snapshot.unsupported_items
    )


def test_snapshot_builder_uses_only_explicit_verified_cad_geometry_and_unit_conversion():
    service = _builder_room_service()
    room_id = service.list_rooms("SYS-1")[0].project_room_id
    segment_relation = _builder_relationship(
        RelationshipType.CAD_SEGMENT_NETWORK,
        network_id="SUP-1",
        cad_handle="SEG-H",
        segment_ids=("SUP-1-S1",),
        metadata={"cad_drawing_id": "DRAW-1", "cad_session_id": "SESSION-1"},
    )
    terminal_relation = _builder_relationship(
        RelationshipType.ROOM_TERMINAL,
        room_id=room_id,
        system_id="SYS-1",
        terminal_id="SUP-T1",
        air_terminal_id="DIFF-1",
        air_terminal_kind=AirTerminalKind.DIFFUSER,
        cad_handle="DIFF-H",
        metadata={"cad_drawing_id": "DRAW-1", "cad_session_id": "SESSION-1"},
    )
    network = _builder_network("SUP-1", "SUPPLY", room_id, "SUP-T1")
    p4_state = {
        "networks": {
            "SUP-1": {
                "system_id": "SYS-1",
                "network": network,
                "result_snapshot": {"mapped_room_ids": [room_id]},
            },
        },
    }
    entities = (
        CadEntity(
            "SEG-H", CadEntityKind.LINE, "M-SUP",
            ((0.0, 0.0), (39.37007874015748, 0.0)),
            source_units="millimeters",
        ),
        CadEntity(
            "DIFF-H", CadEntityKind.INSERT, "M-DIFF",
            ((10.0, 20.0, 0.0),),
            source_units="millimeters",
        ),
    )
    snapshot = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=_builder_registry(segment_relation, terminal_relation),
        p4_state=p4_state,
        cad_drawings=(_builder_cad_context(entities),),
    )
    segment = snapshot.networks[0].segments[0]
    terminal = next(item for item in snapshot.terminals if item.air_terminal_id == "DIFF-1")
    assert segment.geometry_availability is DataAvailability.AVAILABLE
    assert segment.cad_ref is not None
    assert segment.cad_ref.points_m == ((0.0, 0.0), (1.0, 0.0))
    assert segment.cad_ref.source_to_m_scale == pytest.approx(0.001)
    assert segment.cad_ref.drawing_session_id == "SESSION-1"
    assert terminal.placement.has_coordinates
    assert (terminal.placement.x_m, terminal.placement.y_m) == pytest.approx((0.254, 0.508))


def test_snapshot_builder_rejects_stale_cad_geometry_signatures():
    service = _builder_room_service()
    room_id = service.list_rooms("SYS-1")[0].project_room_id
    entity = CadEntity(
        "SEG-H", CadEntityKind.LINE, "M-SUP",
        ((0.0, 0.0), (1000.0, 0.0)),
        source_units="millimeters",
    )
    signature = geometry_signature({
        "handle": entity.handle,
        "kind": entity.kind.value,
        "layer": entity.layer,
        "geometry": entity.geometry,
        "closed": entity.closed,
        "text": entity.text,
        "block_name": entity.block_name,
    })
    network = _builder_network("SUP-1", "SUPPLY", room_id, "SUP-T1")
    cad_context = (_builder_cad_context((entity,)),)

    def build(signature_value):
        relationship = _builder_relationship(
            RelationshipType.CAD_SEGMENT_NETWORK,
            network_id="SUP-1",
            cad_handle="SEG-H",
            segment_ids=("SUP-1-S1",),
            geometry_signature=signature_value,
            metadata={"cad_drawing_id": "DRAW-1", "cad_session_id": "SESSION-1"},
        )
        return build_project_cad_export_snapshot(
            project_room_service=service,
            project_relationships=_builder_registry(relationship),
            p4_state={
                "networks": {
                    "SUP-1": {
                        "system_id": "SYS-1",
                        "network": network,
                        "result_snapshot": {},
                    },
                },
            },
            cad_drawings=cad_context,
        )

    verified = build(signature)
    stale = build("stale-signature")
    assert verified.networks[0].segments[0].geometry_availability is DataAvailability.AVAILABLE
    assert stale.networks[0].segments[0].geometry_availability is (
        DataAvailability.CAD_GEOMETRY_UNAVAILABLE
    )
    assert any(item.field_name == "geometry_signature" for item in stale.unsupported_items)


def test_snapshot_builder_does_not_trust_signature_that_omits_polyline_bulges():
    service = _builder_room_service()
    room_id = service.list_rooms("SYS-1")[0].project_room_id
    entity = CadEntity(
        "SEG-H",
        CadEntityKind.LWPOLYLINE,
        "M-SUP",
        ((0.0, 0.0), (1000.0, 0.0), (1000.0, 500.0)),
        source_units="millimeters",
        bulges=(0.5, 0.0, 0.0),
    )
    signature = geometry_signature({
        "handle": entity.handle,
        "kind": entity.kind.value,
        "layer": entity.layer,
        "geometry": entity.geometry,
        "closed": entity.closed,
        "text": entity.text,
        "block_name": entity.block_name,
    })
    relation = _builder_relationship(
        RelationshipType.CAD_SEGMENT_NETWORK,
        network_id="SUP-1",
        cad_handle="SEG-H",
        segment_ids=("SUP-1-S1",),
        geometry_signature=signature,
        metadata={"cad_drawing_id": "DRAW-1", "cad_session_id": "SESSION-1"},
    )
    snapshot = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=_builder_registry(relation),
        p4_state={
            "networks": {
                "SUP-1": {
                    "system_id": "SYS-1",
                    "network": _builder_network("SUP-1", "SUPPLY", room_id, "SUP-T1"),
                    "result_snapshot": {},
                },
            },
        },
        cad_drawings=(_builder_cad_context((entity,)),),
    )

    segment = snapshot.networks[0].segments[0]
    assert segment.geometry_availability is DataAvailability.CAD_GEOMETRY_UNAVAILABLE
    assert segment.cad_ref is not None
    assert segment.cad_ref.bulges == (0.5, 0.0, 0.0)
    assert any(
        item.entity_id == "SEG-H"
        and "does not cover polyline bulges" in item.reason
        for item in snapshot.unsupported_items
    )


@pytest.mark.parametrize(
    ("metadata", "import_fingerprint"),
    [
        ({"cad_revision": "REV-1"}, None),
        ({"cad_import_fingerprint": "FINGERPRINT-1"}, "FINGERPRINT-1"),
    ],
)
def test_snapshot_builder_withholds_cad_geometry_without_revisioned_context(
    metadata, import_fingerprint
):
    service = _builder_room_service()
    room_id = service.list_rooms("SYS-1")[0].project_room_id
    relation = _builder_relationship(
        RelationshipType.CAD_SEGMENT_NETWORK,
        network_id="SUP-1",
        cad_handle="SEG-H",
        segment_ids=("SUP-1-S1",),
        import_fingerprint=import_fingerprint,
        metadata={
            "cad_drawing_id": "DRAW-1",
            "cad_session_id": "SESSION-1",
            **metadata,
        },
    )
    entity = CadEntity(
        "SEG-H", CadEntityKind.LINE, "M-SUP",
        ((0.0, 0.0), (1000.0, 0.0)),
        source_units="millimeters",
    )
    snapshot = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=_builder_registry(relation),
        p4_state={
            "networks": {
                "SUP-1": {
                    "system_id": "SYS-1",
                    "network": _builder_network("SUP-1", "SUPPLY", room_id, "SUP-T1"),
                    "result_snapshot": {},
                },
            },
        },
        cad_drawings=(_builder_cad_context((entity,)),),
    )

    assert snapshot.networks[0].segments[0].geometry_availability is (
        DataAvailability.CAD_GEOMETRY_UNAVAILABLE
    )
    assert any(
        item.entity_id == relation.relationship_id and item.field_name == "source_revision"
        for item in snapshot.unsupported_items
    )
    assert snapshot.relationships[0].import_fingerprint == import_fingerprint


def test_snapshot_builder_accepts_explicitly_verified_drawing_revision_and_fingerprint():
    service = _builder_room_service()
    room_id = service.list_rooms("SYS-1")[0].project_room_id
    revision = "REV-1"
    fingerprint = "FINGERPRINT-1"
    relation = _builder_relationship(
        RelationshipType.CAD_SEGMENT_NETWORK,
        network_id="SUP-1",
        cad_handle="SEG-H",
        segment_ids=("SUP-1-S1",),
        import_fingerprint=fingerprint,
        metadata={
            "cad_drawing_id": "DRAW-1",
            "cad_session_id": "SESSION-1",
            "cad_revision": revision,
            "cad_import_fingerprint": fingerprint,
        },
    )
    entity = CadEntity(
        "SEG-H", CadEntityKind.LINE, "M-SUP",
        ((0.0, 0.0), (1000.0, 0.0)),
        source_units="millimeters",
    )
    base_context = _builder_cad_context((entity,))
    context = VerifiedCadDrawingContext(
        drawing_id=base_context.drawing_id,
        session_id=base_context.session_id,
        drawing_revision=revision,
        import_fingerprint=fingerprint,
        cad_import=base_context.cad_import,
    )
    snapshot = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=_builder_registry(relation),
        p4_state={
            "networks": {
                "SUP-1": {
                    "system_id": "SYS-1",
                    "network": _builder_network("SUP-1", "SUPPLY", room_id, "SUP-T1"),
                    "result_snapshot": {},
                },
            },
        },
        cad_drawings=(context,),
    )
    segment = snapshot.networks[0].segments[0]

    assert segment.geometry_availability is DataAvailability.AVAILABLE
    assert segment.cad_ref is not None
    assert segment.cad_ref.drawing_revision == revision
    assert segment.cad_ref.import_fingerprint == fingerprint
    assert segment.cad_ref.drawing_session_id == "SESSION-1"


@pytest.mark.parametrize(
    ("units", "scale", "kind", "expected_availability"),
    [
        ("unitless", 1.0, CadEntityKind.LINE, DataAvailability.CAD_GEOMETRY_UNAVAILABLE),
        ("millimeters", 1.0, CadEntityKind.UNSUPPORTED, DataAvailability.CAD_GEOMETRY_UNAVAILABLE),
    ],
)
def test_snapshot_builder_keeps_unitless_and_unsupported_cad_geometry_unavailable(
    units, scale, kind, expected_availability
):
    service = _builder_room_service()
    room_id = service.list_rooms("SYS-1")[0].project_room_id
    relation = _builder_relationship(
        RelationshipType.CAD_SEGMENT_NETWORK,
        network_id="SUP-1",
        cad_handle="SEG-H",
        segment_ids=("SUP-1-S1",),
        metadata={"cad_drawing_id": "DRAW-1", "cad_session_id": "SESSION-1"},
    )
    p4_state = {
        "networks": {
            "SUP-1": {
                "system_id": "SYS-1",
                "network": _builder_network("SUP-1", "SUPPLY", room_id, "SUP-T1"),
                "result_snapshot": {},
            },
        },
    }
    entity = CadEntity(
        "SEG-H", kind, "M-SUP", ((0.0, 0.0), (10.0, 0.0)), source_units=units,
    )
    target_units = "inches"
    source_to_target = scale
    if units == "unitless":
        source_to_target = 1.0
    snapshot = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=_builder_registry(relation),
        p4_state=p4_state,
        cad_drawings=(
            _builder_cad_context(
                (entity,),
                units=units,
                target_units=target_units,
                scale_to_target=source_to_target,
            ),
        ),
    )
    segment = snapshot.networks[0].segments[0]
    assert segment.geometry_availability is expected_availability
    assert segment.cad_ref is not None
    assert segment.cad_ref.availability is expected_availability
    assert snapshot.networks[0].spatial_availability is NetworkSpatialAvailability.UNAVAILABLE


@pytest.mark.parametrize("with_context", [False, True])
def test_snapshot_builder_does_not_use_cad_handle_without_matching_live_drawing_context(
    with_context,
):
    service = _builder_room_service()
    room_id = service.list_rooms("SYS-1")[0].project_room_id
    relation = _builder_relationship(
        RelationshipType.ROOM_TERMINAL,
        room_id=room_id,
        system_id="SYS-1",
        terminal_id="T1",
        air_terminal_id="AT1",
        air_terminal_kind=AirTerminalKind.DIFFUSER,
        cad_handle="H1",
        metadata={"cad_drawing_id": "DRAW-1", "cad_session_id": "SESSION-1"},
    )
    contexts = ()
    if with_context:
        mismatched_context = _builder_cad_context((
            CadEntity(
                "H1", CadEntityKind.INSERT, "DIFFUSERS",
                ((0.0, 0.0, 0.0),), source_units="millimeters",
            ),
        ))
        contexts = (
            CadDrawingContext(
                mismatched_context.drawing_id,
                mismatched_context.cad_import,
                "OTHER-SESSION",
            ),
        )
    snapshot = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=_builder_registry(relation),
        cad_drawings=contexts,
    )
    terminal = snapshot.terminals[0]
    assert terminal.placement.availability is DataAvailability.COORDINATE_UNAVAILABLE
    assert any(item.field_name == "geometry" for item in snapshot.unsupported_items)


def test_snapshot_builder_reloaded_project_without_live_cad_context_keeps_geometry_unavailable():
    service = _builder_room_service()
    room_id = service.list_rooms("SYS-1")[0].project_room_id
    relation = _builder_relationship(
        RelationshipType.ROOM_TERMINAL,
        room_id=room_id,
        system_id="SYS-1",
        terminal_id="T1",
        air_terminal_id="AT1",
        air_terminal_kind=AirTerminalKind.DIFFUSER,
        cad_handle="H1",
        metadata={"cad_drawing_id": "DRAW-1", "cad_session_id": "SESSION-1"},
    )
    snapshot = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=_builder_registry(relation),
    )
    assert snapshot.terminals[0].placement.availability is DataAvailability.COORDINATE_UNAVAILABLE
    assert snapshot.terminals[0].cad_ref is None
    assert any(item.entity_id == relation.relationship_id for item in snapshot.unsupported_items)


def test_snapshot_builder_reports_damper_without_persistent_identity_and_preserves_sources():
    service = _builder_room_service()
    registry = _builder_registry()
    cart = {"System A": {"system": "SYS-1", "model": "AHU-1"}}
    context = _builder_cad_context((
        CadEntity(
            "DAMPER-H", CadEntityKind.INSERT, "FIRE_DAMPER",
            ((1.0, 2.0, 0.0),), source_units="millimeters",
        ),
    ))
    snapshot = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=registry,
        cart=cart,
        p4_state={"airflow_allocations": [], "diffuser_results": {}},
        cad_drawings=(context,),
        cad_layer_categories={"DRAW-1": {"FIRE_DAMPER": "damper"}},
    )
    assert any(
        item.entity_type == "damper"
        and item.entity_id == "DAMPER-H"
        and item.field_name == "persistent_identity"
        for item in snapshot.unsupported_items
    )
    assert snapshot.metadata["source_cart"]["System A"]["model"] == "AHU-1"
    assert (
        snapshot.metadata["cad_source_entities"]["DRAW-1"]["entities"][0]["handle"]
        == "DAMPER-H"
    )


def test_snapshot_builder_does_not_mutate_room_registry_relationships_cart_or_p4_state():
    service = _builder_room_service()
    room_id = service.list_rooms("SYS-1")[0].project_room_id
    relationship = _builder_relationship(
        RelationshipType.ROOM_TERMINAL,
        room_id=room_id,
        system_id="SYS-1",
        terminal_id="T1",
        air_terminal_id="AT1",
        air_terminal_kind=AirTerminalKind.DIFFUSER,
        metadata={"cad_drawing_id": "DRAW-1", "cad_session_id": "SESSION-1"},
    )
    registry = _builder_registry(relationship)
    cart = {
        "SYS-1": {
            "system_id": "SYS-1",
            "canonical_room_id": room_id,
            "indoor_unit_id": "IDU-1",
            "equipment_id": "EQ-1",
            "design_state": {"preserved": [1, 2]},
        },
    }
    p4_state = {
        "airflow_allocations": [
            {"equipment_id": "EQ-1", "project_room_id": room_id, "project_key": "project-1"},
        ],
        "return_terminals": [],
        "diffuser_results": {room_id: {"project_room_id": room_id}},
        "networks": {},
    }
    selection = _builder_selection(room_id=room_id)
    rooms_before = service.to_dict()
    relationships_before = registry.to_dict()
    cart_before = {
        key: {**value, "design_state": dict(value["design_state"])}
        for key, value in cart.items()
    }
    p4_before = {
        **p4_state,
        "airflow_allocations": [dict(value) for value in p4_state["airflow_allocations"]],
        "diffuser_results": {key: dict(value) for key, value in p4_state["diffuser_results"].items()},
    }
    selection_before = selection.to_dict()

    snapshot = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=registry,
        cart=cart,
        confirmed_selections={("SYS-1", room_id): selection},
        p4_state=p4_state,
    )

    assert snapshot.project_key == "project-1"
    assert service.to_dict() == rooms_before
    assert registry.to_dict() == relationships_before
    assert cart == cart_before
    assert p4_state == p4_before
    assert selection.to_dict() == selection_before
    assert any(item.entity_type == "airflow_allocation" for item in snapshot.unsupported_items)
    assert any(item.entity_type == "diffuser_result" for item in snapshot.unsupported_items)


def test_snapshot_builder_does_not_report_current_dependency_without_fingerprints():
    service = _builder_room_service()
    snapshot = build_project_cad_export_snapshot(
        project_room_service=service,
        project_relationships=_builder_registry(),
        unified_dependencies={
            "geometry": {
                "status": "CURRENT",
                "revision": 1,
                "upstream": {},
            },
        },
    )

    assert snapshot.dependency_status == "BLOCKED"
