"""Project-coordinate DXF export for multiple rooms and outdoor equipment."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

import ezdxf

from project_components import OutdoorUnitPlacement
from . import outdoor_unit
from .dxf_render import insert, write_block
from .room_export import (
    _finite, _return_block_name, _room_data, _supply_block_name,
    _write_walls_and_openings,
)


PROJECT_OUTDOOR_BLOCK = "DX_OUTDOOR_UNIT"


def export_project_dxf(path: str | Path, rooms: Sequence[Mapping | object],
                       outdoor_units: Sequence[Mapping | OutdoorUnitPlacement] = (),
                       *, overwrite: bool = False) -> Path:
    """Export all project geometry directly into one metre-coordinate DXF.

    Room geometry is not serialized by concatenating room files: all entities
    are created in one document, and outdoor units remain project-level
    components rather than being assigned to a room.
    """
    destination = Path(path)
    if destination.exists() and not overwrite:
        raise FileExistsError(f"Refusing to overwrite existing DXF file: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 6
    for layer in ("ROOM_WALLS", "ROOM_OPENINGS", "PROJECT_EQUIPMENT"):
        if layer not in doc.layers:
            doc.layers.add(layer)
    msp = doc.modelspace()

    for room_index, room in enumerate(rooms):
        data = _room_data(room)
        from room_geometry import RoomGeometry
        geometry = RoomGeometry.from_dict(dict(data))
        if not geometry.vertices:
            raise ValueError(f"room {room_index + 1} has no boundary geometry")
        _write_walls_and_openings(msp, data, geometry)
        for diffuser in data.get("diffusers", []) or []:
            half_m = _finite(diffuser.get("face_half_extent_m", 0.30), "diffuser face half extent")
            name, primitives = _supply_block_name(diffuser, half_m)
            write_block(doc, name, primitives)
            insert(msp, name, _finite(diffuser.get("x_m"), "diffuser x"),
                   _finite(diffuser.get("y_m"), "diffuser y"))
        for grille in data.get("returns", []) or []:
            name, primitives = _return_block_name(grille)
            write_block(doc, name, primitives)
            insert(msp, name, _finite(grille.get("x_m"), "return x"),
                   _finite(grille.get("y_m"), "return y"))

    write_block(doc, PROJECT_OUTDOOR_BLOCK, outdoor_unit.build())
    for raw in outdoor_units:
        unit = raw if isinstance(raw, OutdoorUnitPlacement) else OutdoorUnitPlacement.from_dict(raw)
        insert(msp, PROJECT_OUTDOOR_BLOCK, unit.x_m, unit.y_m, unit.rotation_deg)
    doc.saveas(destination)
    return destination


__all__ = ["PROJECT_OUTDOOR_BLOCK", "export_project_dxf"]
