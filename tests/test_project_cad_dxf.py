"""Deferred DXF writer tests for Unified Project CAD Export."""
from __future__ import annotations

import json

import ezdxf
import pytest

from integration.project_cad_dxf import (
    ProjectCadDxfWriteError,
    write_project_cad_dxf,
)
from integration.project_cad_export import ProjectCadExportRequest
from integration.project_cad_geometry import (
    GeneratedCadGeometry,
    GeometrySourceReference,
    ProjectCadGeometry,
)


def _geometry():
    return ProjectCadGeometry(
        project_key="PROJECT-1",
        units="meters",
        entities=(
            GeneratedCadGeometry(
                key=("room", "ROOM-1", "boundary"),
                geometry_kind="LWPOLYLINE",
                layer="P5_ROOM_BOUNDARY",
                points_m=((0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0)),
                sources=(
                    GeometrySourceReference(
                        "room",
                        "ROOM-1",
                        "canonical_exterior_boundary",
                        relationship_id="ROOM-REL-1",
                        source_drawing="floorplan.dxf",
                        source_identifiers=(("source_room_id", "CAD-ROOM-7"),),
                    ),
                ),
                closed=True,
                drawing_id="DRAWING-1",
                drawing_session_id="SESSION-1",
                drawing_revision="REV-1",
                import_fingerprint="FINGERPRINT-1",
                cad_handle="ROOM-H1",
            ),
            GeneratedCadGeometry(
                key=("equipment", "IDU-1", "placement"),
                geometry_kind="POINT",
                layer="P5_EQUIPMENT_POINT",
                points_m=((1.25, 2.5),),
                sources=(
                    GeometrySourceReference(
                        "indoor_unit", "IDU-1", "verified_physical_placement"
                    ),
                ),
            ),
        ),
        unavailable=(),
        findings=(),
    )


def test_dxf_writer_writes_metres_layers_and_identity_traceability(tmp_path):
    request = ProjectCadExportRequest(tmp_path / "project.dxf", project_key="PROJECT-1")

    result = write_project_cad_dxf(_geometry(), request)
    document = ezdxf.readfile(result.path)
    modelspace = document.modelspace()

    assert document.header["$INSUNITS"] == 6
    assert {layer.dxf.name for layer in document.layers} >= {
        "P5_ROOM_BOUNDARY",
        "P5_EQUIPMENT_POINT",
    }
    polylines = list(modelspace.query("LWPOLYLINE"))
    assert len(polylines) == 1
    assert len(modelspace.query("POINT")) == 1
    boundary = polylines[0]
    assert boundary.closed
    assert list(boundary.get_points("xy")) == [
        (0.0, 0.0),
        (5.0, 0.0),
        (5.0, 4.0),
        (0.0, 4.0),
    ]
    xdata = boundary.get_xdata("HVAC_DUCT_DX")
    assert xdata[0].value == "P5_PROJECT_EXPORT_V1"
    payload = json.loads("".join(
        entry.value for entry in xdata[2:] if entry.code == 1000
    ))
    assert payload["sources"][0]["relationship_id"] == "ROOM-REL-1"
    assert payload["sources"][0]["source_drawing"] == "floorplan.dxf"
    assert payload["sources"][0]["source_identifiers"] == [
        ["source_room_id", "CAD-ROOM-7"],
    ]
    assert payload["drawing_id"] == "DRAWING-1"
    assert payload["drawing_session_id"] == "SESSION-1"
    assert payload["drawing_revision"] == "REV-1"
    assert payload["import_fingerprint"] == "FINGERPRINT-1"
    assert payload["cad_handle"] == "ROOM-H1"
    assert len(result.entities) == 2
    assert {source[1] for trace in result.entities for source in trace.sources} == {
        "ROOM-1",
        "IDU-1",
    }


def test_dxf_xdata_keeps_verified_rotation_only_on_point_entities(tmp_path):
    geometry = ProjectCadGeometry(
        project_key="PROJECT-1",
        units="meters",
        entities=(
            GeneratedCadGeometry(
                key=("equipment", "ODU-1", "placement"),
                geometry_kind="POINT",
                layer="P5_EQUIPMENT_POINT",
                points_m=((1.0, 2.0),),
                rotation_deg=90.0,
                sources=(GeometrySourceReference(
                    "outdoor_unit",
                    "ODU-1",
                    "verified_physical_placement",
                    source_provenance="verified_layout",
                ),),
            ),
            GeneratedCadGeometry(
                key=("air_terminal", "AT-1", "placement"),
                geometry_kind="POINT",
                layer="P5_TERMINAL_POINT",
                points_m=((3.0, 4.0),),
                sources=(GeometrySourceReference(
                    "air_terminal",
                    "AT-1",
                    "verified_physical_placement",
                    source_provenance="persisted_room_layout",
                ),),
            ),
        ),
        unavailable=(),
        findings=(),
    )

    result = write_project_cad_dxf(
        geometry,
        ProjectCadExportRequest(tmp_path / "rotation.dxf"),
    )
    document = ezdxf.readfile(result.path)
    modelspace = document.modelspace()
    assert len(modelspace.query("POINT")) == 2
    assert not modelspace.query("INSERT")
    payloads = {}
    for point in modelspace.query("POINT"):
        xdata = point.get_xdata("HVAC_DUCT_DX")
        payloads[(point.dxf.location.x, point.dxf.location.y)] = json.loads("".join(
            entry.value for entry in xdata[2:] if entry.code == 1000
        ))
    assert payloads[(1.0, 2.0)]["rotation_deg"] == 90.0
    assert "rotation_deg" not in payloads[(3.0, 4.0)]


def test_dxf_writer_preserves_room_holes_and_polyline_bulges(tmp_path):
    geometry = ProjectCadGeometry(
        project_key="PROJECT-1",
        units="meters",
        entities=(
            GeneratedCadGeometry(
                key=("room", "ROOM-1", "hole:0"),
                geometry_kind="LWPOLYLINE",
                layer="P5_ROOM_HOLE",
                points_m=((1.0, 1.0), (2.0, 1.0), (2.0, 2.0), (1.0, 2.0)),
                sources=(GeometrySourceReference(
                    "room", "ROOM-1", "canonical_interior_hole:0"
                ),),
                closed=True,
            ),
            GeneratedCadGeometry(
                key=("cad_entity", "CAD-1", "geometry"),
                geometry_kind="LWPOLYLINE",
                layer="P5_VERIFIED_CAD",
                points_m=((3.0, 1.0), (4.0, 1.0), (5.0, 2.0)),
                sources=(GeometrySourceReference(
                    "relationship", "REL-1", "verified_cad_geometry",
                    relationship_id="REL-1",
                ),),
                bulges=(1.0, 0.0, 0.0),
                drawing_id="DRAWING-1",
                drawing_session_id="SESSION-1",
                drawing_revision="REV-1",
                import_fingerprint="FINGERPRINT-1",
                cad_handle="CAD-H1",
            ),
        ),
        unavailable=(),
        findings=(),
    )
    result = write_project_cad_dxf(
        geometry,
        ProjectCadExportRequest(tmp_path / "geometry.dxf"),
    )
    polylines = {
        entity.dxf.layer: entity
        for entity in ezdxf.readfile(result.path).modelspace().query("LWPOLYLINE")
    }

    hole = polylines["P5_ROOM_HOLE"]
    assert hole.closed
    assert list(hole.get_points("xy")) == [
        (1.0, 1.0),
        (2.0, 1.0),
        (2.0, 2.0),
        (1.0, 2.0),
    ]
    curved = polylines["P5_VERIFIED_CAD"]
    assert not curved.closed
    assert list(curved.get_points("xyb")) == [
        (3.0, 1.0, 1.0),
        (4.0, 1.0, 0.0),
        (5.0, 2.0, 0.0),
    ]


def test_dxf_writer_refuses_overwrite_unless_explicitly_requested(tmp_path):
    destination = tmp_path / "project.dxf"
    destination.write_text("existing", encoding="utf-8")

    with pytest.raises(FileExistsError):
        write_project_cad_dxf(
            _geometry(),
            ProjectCadExportRequest(destination, overwrite=False),
        )

    result = write_project_cad_dxf(
        _geometry(),
        ProjectCadExportRequest(destination, overwrite=True),
    )
    assert ezdxf.readfile(result.path).header["$INSUNITS"] == 6


def test_dxf_writer_rejects_empty_or_unavailable_geometry_without_creating_file(tmp_path):
    target = tmp_path / "empty.dxf"
    empty = ProjectCadGeometry(
        project_key="PROJECT-1",
        units="meters",
        entities=(),
        unavailable=(),
        findings=(),
    )

    with pytest.raises(ValueError, match="No verified CAD geometry"):
        write_project_cad_dxf(empty, ProjectCadExportRequest(target))

    assert not target.exists()


def test_dxf_writer_rejects_non_dxf_and_symbolic_link_paths(tmp_path):
    with pytest.raises(ValueError, match=".dxf"):
        write_project_cad_dxf(
            _geometry(),
            ProjectCadExportRequest(tmp_path / "project.json"),
        )
    target = tmp_path / "target.dxf"
    target.write_text("do not follow", encoding="utf-8")
    link = tmp_path / "link.dxf"
    link.symlink_to(target)

    with pytest.raises(ValueError, match="symbolic-link"):
        write_project_cad_dxf(_geometry(), ProjectCadExportRequest(link, overwrite=True))

    assert target.read_text(encoding="utf-8") == "do not follow"


def test_dxf_writer_surfaces_xdata_limit_failures_without_partial_output(tmp_path):
    source = GeometrySourceReference("room", "R" * 17000, "boundary")
    geometry = ProjectCadGeometry(
        project_key="PROJECT-1",
        units="meters",
        entities=(
            GeneratedCadGeometry(
                key=("room", "ROOM-1", "boundary"),
                geometry_kind="LWPOLYLINE",
                layer="P5_ROOM_BOUNDARY",
                points_m=((0.0, 0.0), (1.0, 0.0), (1.0, 1.0)),
                sources=(source,),
                closed=True,
            ),
        ),
        unavailable=(),
        findings=(),
    )
    target = tmp_path / "large_metadata.dxf"

    with pytest.raises(ProjectCadDxfWriteError, match="XDATA limit"):
        write_project_cad_dxf(geometry, ProjectCadExportRequest(target))

    assert not target.exists()
    assert not tuple(tmp_path.glob(".*.tmp.dxf"))



def test_dxf_writer_rejects_roundtrip_geometry_or_xdata_corruption(monkeypatch, tmp_path):
    original_readfile = ezdxf.readfile

    def corrupted_readfile(path):
        document = original_readfile(path)
        first = next(iter(document.modelspace()))
        first.dxf.layer = "CORRUPTED_LAYER"
        return document

    monkeypatch.setattr(ezdxf, "readfile", corrupted_readfile)
    target = tmp_path / "corrupted.dxf"

    with pytest.raises(ProjectCadDxfWriteError, match="unexpected layer"):
        write_project_cad_dxf(_geometry(), ProjectCadExportRequest(target))

    assert not target.exists()
    assert not tuple(tmp_path.glob(".*.tmp.dxf"))
