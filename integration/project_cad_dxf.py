"""Safe DXF serialization for verified Unified Project CAD geometry."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import tempfile

import ezdxf
from ezdxf import DXFError
from ezdxf.entities import DXFGraphic

from integration.project_cad_export import ProjectCadExportRequest
from integration.project_cad_geometry import GeneratedCadGeometry, ProjectCadGeometry

_APP_ID = "HVAC_DUCT_DX"
_XDATA_VERSION = "P5_PROJECT_EXPORT_V1"
_XDATA_CHUNK_SIZE = 200
_XDATA_MAX_SIZE = 16000


@dataclass(frozen=True)
class DxfEntityTrace:
    """Source-to-DXF handle mapping for one generated geometry entity."""

    geometry_key: tuple[str, str, str]
    dxf_handle: str
    sources: tuple[tuple[str, str, str, str | None], ...]


@dataclass(frozen=True)
class ProjectCadDxfWriteResult:
    """Verified DXF output path and per-entity traceability."""

    path: Path
    entities: tuple[DxfEntityTrace, ...]
    units: str = "meters"

    def __post_init__(self) -> None:
        if not isinstance(self.path, Path):
            raise TypeError("path must be a pathlib.Path.")
        if self.units != "meters":
            raise ValueError("Project CAD DXF units must be meters.")
        entities = tuple(self.entities)
        if any(not isinstance(item, DxfEntityTrace) for item in entities):
            raise TypeError("entities must contain DxfEntityTrace values.")
        object.__setattr__(self, "entities", entities)


class ProjectCadDxfWriteError(OSError):
    """Actionable DXF write failure with the intended destination attached."""

    def __init__(self, destination: Path, message: str):
        self.destination = destination
        super().__init__(f"Could not write project CAD DXF to {destination}: {message}")


def _xdata_chunks(entity: GeneratedCadGeometry) -> tuple[str, ...]:
    data = {
        "geometry_key": entity.key,
        "sources": [
            {
                "entity_type": item.entity_type,
                "entity_id": item.entity_id,
                "role": item.role,
                "relationship_id": item.relationship_id,
                "source_provenance": item.source_provenance,
                "source_drawing": item.source_drawing,
                "source_identifiers": item.source_identifiers,
            }
            for item in entity.sources
        ],
        "drawing_id": entity.drawing_id,
        "drawing_session_id": entity.drawing_session_id,
        "drawing_revision": entity.drawing_revision,
        "import_fingerprint": entity.import_fingerprint,
        "cad_handle": entity.cad_handle,
        "source_units": entity.source_units,
        "source_to_m_scale": entity.source_to_m_scale,
        "geometry_signature": entity.geometry_signature,
    }
    if entity.rotation_deg is not None:
        data["rotation_deg"] = entity.rotation_deg
    if entity.text is not None:
        data["text"] = entity.text
        data["text_height_m"] = entity.text_height_m
    payload = json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )
    if len(payload) > _XDATA_MAX_SIZE:
        raise ValueError(
            f"Geometry identity metadata exceeds the {_XDATA_MAX_SIZE}-character XDATA limit."
        )
    return tuple(
        payload[index:index + _XDATA_CHUNK_SIZE]
        for index in range(0, len(payload), _XDATA_CHUNK_SIZE)
    )


def _write_entity(
    modelspace,
    entity: GeneratedCadGeometry,
    chunks: tuple[str, ...],
) -> DXFGraphic:
    attrs = {"layer": entity.layer}
    if entity.geometry_kind == "POINT":
        dxf_entity = modelspace.add_point(entity.points_m[0], dxfattribs=attrs)
    elif entity.geometry_kind == "LINE":
        dxf_entity = modelspace.add_line(
            entity.points_m[0], entity.points_m[1], dxfattribs=attrs
        )
    elif entity.geometry_kind == "LWPOLYLINE":
        points = (
            tuple((*point, entity.bulges[index]))
            for index, point in enumerate(entity.points_m)
        ) if entity.bulges else entity.points_m
        dxf_entity = modelspace.add_lwpolyline(
            tuple(points),
            format="xyb" if entity.bulges else "xy",
            close=entity.closed,
            dxfattribs=attrs,
        )
    elif entity.geometry_kind == "TEXT":
        dxf_entity = modelspace.add_text(
            entity.text,
            dxfattribs={
                **attrs,
                "height": entity.text_height_m,
                "rotation": entity.rotation_deg or 0.0,
            },
        )
        dxf_entity.set_placement(entity.points_m[0])
    else:
        raise ValueError(f"Unsupported generated geometry kind {entity.geometry_kind!r}.")
    dxf_entity.set_xdata(
        _APP_ID,
        [(1000, _XDATA_VERSION), (1070, len(chunks))]
        + [(1000, chunk) for chunk in chunks],
    )
    return dxf_entity


def write_project_cad_dxf(
    geometry: ProjectCadGeometry,
    request: ProjectCadExportRequest,
) -> ProjectCadDxfWriteResult:
    """Write supported geometry atomically without overwriting unless requested."""
    if not isinstance(geometry, ProjectCadGeometry):
        raise TypeError("geometry must be a ProjectCadGeometry.")
    if not isinstance(request, ProjectCadExportRequest):
        raise TypeError("request must be a ProjectCadExportRequest.")
    if not geometry.entities:
        raise ValueError("No verified CAD geometry is available to write.")
    requested_destination = request.destination_path.expanduser()
    if requested_destination.is_symlink():
        raise ValueError("Refusing to write through a symbolic-link destination.")
    destination = requested_destination.resolve(strict=False)
    if destination.suffix.casefold() != ".dxf":
        raise ValueError("Project CAD export destination must use the .dxf extension.")
    if destination.exists() and not request.overwrite:
        raise FileExistsError(f"Refusing to overwrite existing DXF file: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)

    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.stem}.",
        suffix=".tmp.dxf",
        dir=destination.parent,
    )
    os.close(fd)
    temporary = Path(temporary_name)
    try:
        doc = ezdxf.new("R2010")
        doc.header["$INSUNITS"] = 6
        doc.header["$MEASUREMENT"] = 1
        doc.appids.new(_APP_ID)
        for layer in sorted({item.layer for item in geometry.entities}):
            if layer not in doc.layers:
                doc.layers.add(layer)
        modelspace = doc.modelspace()
        traces: list[DxfEntityTrace] = []
        for entity in geometry.entities:
            chunks = _xdata_chunks(entity)
            written = _write_entity(modelspace, entity, chunks)
            traces.append(DxfEntityTrace(
                geometry_key=entity.key,
                dxf_handle=written.dxf.handle,
                sources=tuple(
                    (
                        source.entity_type,
                        source.entity_id,
                        source.role,
                        source.relationship_id,
                    )
                    for source in entity.sources
                ),
            ))
        doc.saveas(temporary)
        verified = ezdxf.readfile(temporary)
        if verified.header.get("$INSUNITS") != 6:
            raise ValueError("Written DXF failed metre-unit verification.")
        if len(verified.modelspace()) != len(geometry.entities):
            raise ValueError("Written DXF entity count does not match generated geometry.")
        if request.overwrite:
            os.replace(temporary, destination)
        else:
            os.link(temporary, destination)
        return ProjectCadDxfWriteResult(destination, tuple(traces))
    except FileExistsError:
        raise
    except (OSError, ValueError, TypeError, DXFError) as exc:
        raise ProjectCadDxfWriteError(destination, str(exc)) from exc
    finally:
        if temporary.exists():
            temporary.unlink()


__all__ = [
    "DxfEntityTrace",
    "ProjectCadDxfWriteError",
    "ProjectCadDxfWriteResult",
    "write_project_cad_dxf",
]
