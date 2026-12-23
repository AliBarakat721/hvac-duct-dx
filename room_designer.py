"""
Room Designer Pro - CAD / BIM Architecture & HVAC Integration Module
Features:
  - Standalone operation or use as a dialog within the Duct DX project
  - Draw any irregular polygon with doors and windows
  - Import CFM and diffusers, display them, and distribute them in 2D and 3D
  - Export actual room area and diffuser locations to the HVAC system
"""

import logging
import math
import os
import re
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

os.environ["VTK_SILENCE_GET_VOID_POINTER_WARNINGS"] = "1"
os.environ["QT_API"] = "pyside6"

import itertools

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QSurfaceFormat,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolBar,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from diffuser_calculator import (
    MAX_AREA_PER_DIFFUSER_FT2,
    MIN_AREA_PER_DIFFUSER_FT2,
    RoomLayout,
    diffuser_face_half_extent_m,
    m2_to_ft2,
    m_to_ft,
    orient_supply_diffusers,
    place_diffusers_in_geometry,
    place_return_diffusers,
    return_face_half_extent_m,
    room_layout_from_cad,
)
from entity_identity import ensure_indoor_unit_ids, new_entity_id
from placement_engine import (
    DEFAULT_MIN_SPACING_M,
    DEFAULT_WALL_CLEARANCE_M,
    LayoutValidationResult,
    validate_diffuser_layout,
)
from room_geometry import CLOSURE_TOLERANCE_M, RoomGeometry
from air_distribution.adpi import (
    ADPIError, OccupiedZonePoint, calculate_adpi,
    uncalculated_air_distribution_assessment,
    maximum_vertical_temperature_gradient_k_per_m,
)
from air_distribution.adpi_io import read_adpi_samples_csv
from air_distribution.openfoam_dialog import OpenFOAMRunDialog
from hvac_icons import icons
from symbols.qt_render import (
    component_local_bounds, draw_damper_symbol, draw_indoor_unit_symbol,
    draw_return_symbol, draw_round_supply_symbol, draw_supply_symbol, legacy_origin_offset,
)

gl_format = QSurfaceFormat()
gl_format.setRenderableType(QSurfaceFormat.OpenGL)
gl_format.setVersion(3, 2)
gl_format.setProfile(QSurfaceFormat.CoreProfile)
QSurfaceFormat.setDefaultFormat(gl_format)

try:
    import vtk
    vtk.vtkObject.GlobalWarningDisplayOff()
    import pyvista as pv
    from pyvistaqt import QtInteractor
    HAS_3D = True
except (ImportError, OSError) as exc:
    HAS_3D = False
    logging.getLogger(__name__).warning(
        "3D visualization is unavailable: %s", exc)

CLOSURE_TOL = CLOSURE_TOLERANCE_M


def return_placement_status(expected_quantity, placed_quantity):
    """Compare the selected return count with the count actually placed."""
    try:
        expected = int(expected_quantity)
        placed = int(placed_quantity)
    except (TypeError, ValueError):
        return {
            "status": "review",
            "expected_quantity": None,
            "placed_quantity": None,
            "warning": "Return diffuser count could not be verified.",
        }
    if expected < 0 or placed < 0:
        return {
            "status": "review",
            "expected_quantity": expected,
            "placed_quantity": placed,
            "warning": "Return diffuser count cannot be negative.",
        }
    if expected == placed:
        return {
            "status": "matched",
            "expected_quantity": expected,
            "placed_quantity": placed,
            "warning": None,
        }
    direction = "missing" if placed < expected else "extra"
    return {
        "status": "review",
        "expected_quantity": expected,
        "placed_quantity": placed,
        "warning": (
            f"Return diffuser placement mismatch: {expected} selected, "
            f"{placed} placed ({direction}). Review or auto-space Returns."),
    }


@dataclass
class Wall:
    length: float
    angle: float


@dataclass
class Opening:
    kind: str  # "DOOR" or "WINDOW"
    wall_index: int
    offset: float
    width: float = 0.90
    height: float = 2.10
    sill_height: float = 0.0


@dataclass
class DiffuserPlacement:
    tag: str
    x_m: float
    y_m: float
    throw_t50_m: float = 2.4
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    pattern: str = ""
    blank_side_deg: int | None = None
    discharge_pattern: str = "4-way"
    direction_deg: float = 0.0
    rotation_deg: float = 0.0
    face_width_m: float | None = None
    face_height_m: float | None = None
    neck_width_m: float | None = None
    neck_height_m: float | None = None
    dimensions_basis: str = "nominal_size_proxy"
    family_id: str = "square_scd1_scd2_supply"
    throw_target_velocity_fpm: float = 50.0
    canonical_room_id: str | None = None
    geometry_revision: int | None = None
    stale: bool = False
    stale_reason: str | None = None
    throw_basis: str = "legacy_unverified"
    diffuser_option_key: str = ""
    diffuser_operating_point_signature: str = ""

    @property
    def throw_m(self) -> float:
        """Velocity-neutral throw distance; throw_target_velocity_fpm defines its basis."""
        return float(self.throw_t50_m)

    @throw_m.setter
    def throw_m(self, value: float) -> None:
        self.throw_t50_m = float(value)

    def __post_init__(self):
        legacy_pattern = str(self.pattern or "").strip().lower()
        if self.discharge_pattern == "4-way" and legacy_pattern in {
            "1-way", "2-way-opposed", "2-way-corner", "3-way"
        }:
            self.discharge_pattern = legacy_pattern
        allowed = {"1-way", "2-way-opposed", "2-way-corner", "3-way", "4-way"}
        self.discharge_pattern = str(self.discharge_pattern or "4-way").lower()
        if self.discharge_pattern not in allowed:
            raise ValueError(f"unsupported diffuser discharge pattern: {self.discharge_pattern!r}")
        throw_distance = float(self.throw_t50_m)
        if not math.isfinite(throw_distance) or throw_distance <= 0:
            raise ValueError("diffuser throw distance must be finite and positive")
        self.throw_t50_m = throw_distance
        target_velocity = float(self.throw_target_velocity_fpm)
        if not math.isfinite(target_velocity) or target_velocity <= 0:
            raise ValueError("diffuser throw target velocity must be finite and positive")
        self.throw_target_velocity_fpm = target_velocity
        for field_name in ("direction_deg", "rotation_deg"):
            value = float(getattr(self, field_name))
            if not math.isfinite(value):
                raise ValueError(f"diffuser {field_name} must be finite")
            setattr(self, field_name, value % 360.0)
        for field_name in ("face_width_m", "face_height_m", "neck_width_m", "neck_height_m"):
            value = getattr(self, field_name)
            if value is not None:
                value = float(value)
                if not math.isfinite(value) or value <= 0:
                    raise ValueError(f"diffuser {field_name} must be finite and positive")
                setattr(self, field_name, value)
        if self.discharge_pattern == "3-way" and self.blank_side_deg is None:
            self.blank_side_deg = 180


@dataclass
class ReturnPlacement:
    tag: str
    x_m: float
    y_m: float
    size_in: int = 0
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    airflow_cfm: float | None = None
    canonical_room_id: str | None = None
    geometry_revision: int | None = None
    stale: bool = False
    stale_reason: str | None = None


@dataclass
class DamperPlacement:
    x_m: float
    y_m: float
    rotation_deg: float = 0.0
    scale: float = 1.0


@dataclass
class IndoorUnitPlacement:
    x_m: float
    y_m: float
    rotation_deg: float = 0.0
    indoor_unit_id: str = field(default_factory=new_entity_id, compare=False)

    def __post_init__(self):
        self.indoor_unit_id = str(self.indoor_unit_id).strip()
        if not self.indoor_unit_id:
            raise ValueError("Indoor Unit indoor_unit_id must be non-empty")


def _center_saved_component(item, kind):
    x_m, y_m = float(item["x_m"]), float(item["y_m"])
    rotation = float(item.get("rotation_deg", 0.0))
    scale = float(item.get("scale", 1.0)) if kind == "damper" else 1.0
    if item.get("anchor") != "center":
        offset_x, offset_y = legacy_origin_offset(kind, scale)
        radians = math.radians(rotation)
        x_m += offset_x * math.cos(radians) - offset_y * math.sin(radians)
        y_m += offset_x * math.sin(radians) + offset_y * math.cos(radians)
    return x_m, y_m


@dataclass
class Room:
    name: str = "Room 1"
    canonical_room_id: str | None = None
    geometry_revision: int | None = None
    height: float = 2.80
    wall_thickness: float = 0.20
    walls: list = field(default_factory=list)
    openings: list = field(default_factory=list)
    diffusers: list = field(default_factory=list)
    returns: list = field(default_factory=list)
    origin: tuple[float, float] = (0.0, 0.0)
    next_diffuser_tag_number: int = 1
    layout_stale: bool = False
    layout_validation_errors: list[str] = field(default_factory=list)
    engineering_status: str = "PRELIMINARY"
    air_distribution_screening: dict[str, object] = field(default_factory=dict)
    dampers: list = field(default_factory=list)
    indoor_units: list = field(default_factory=list)
    _geometry_cache: RoomGeometry | None = field(
        default=None, init=False, repr=False, compare=False)
    _geometry_source_signature: tuple = field(
        default=(), init=False, repr=False, compare=False)

    def points(self):
        geometry = self.geometry
        return list(geometry.vertices) + (
            [geometry.vertices[0]] if geometry.is_closed and geometry.vertices else [])

    @property
    def geometry(self) -> RoomGeometry:
        signature = (self.height, self.origin, tuple(
            (wall.length, wall.angle) for wall in self.walls))
        if (self._geometry_cache is None
                or signature != self._geometry_source_signature):
            local_geometry = RoomGeometry.from_walls(self.walls, self.height)
            ox, oy = self.origin
            self._geometry_cache = RoomGeometry(
                tuple((x + ox, y + oy)
                      for x, y in local_geometry.vertices),
                local_geometry.height_m, local_geometry.closed,
                local_geometry.closure_gap_m, local_geometry.input_errors)
            self._geometry_source_signature = signature
        return self._geometry_cache

    def closure_error(self):
        return self.geometry.closure_gap_m

    def is_closed(self):
        return self.geometry.is_closed

    def polygon(self):
        return list(self.geometry.vertices)

    def area_m2(self):
        return self.geometry.area_m2 if self.is_closed() else 0.0

    def bounding_box_m(self):
        min_x, max_x, min_y, max_y = self.geometry.bounding_box
        return max_x - min_x, max_y - min_y, self.geometry.area_m2

    def equivalent_rect_ft(self):
        """Return bounding-box dimensions, not floor-plan dimensions for irregular rooms."""
        width_m, length_m, area_m2 = self.bounding_box_m()
        return m_to_ft(width_m), m_to_ft(length_m), m2_to_ft2(area_m2)

    def area_sqft(self):
        return m2_to_ft2(self.geometry.area_m2)

    def perimeter_m(self):
        return self.geometry.perimeter_m

    def volume_m3(self):
        return self.geometry.volume_m3

    def validate(self):
        errors = self.geometry.validate()
        if len(self.walls) < 3:
            errors.insert(0, "The room must have at least three walls.")
        if self.walls and not self.is_closed() and len(self.walls) >= 3:
            errors.append(
                f"Room is not closed (gap: {self.closure_error():.2f} m). "
                "Select a closing point.")
        return errors

    def validate_openings(self):
        errors = []
        for index, opening in enumerate(self.openings):
            label = f"Opening {index + 1}"
            if not 0 <= opening.wall_index < len(self.geometry.walls):
                errors.append(f"{label} references a missing wall.")
                continue
            wall_length = self.geometry.walls[opening.wall_index].length_m
            values = (opening.offset, opening.width, opening.height,
                      opening.sill_height)
            if not all(math.isfinite(value) for value in values):
                errors.append(f"{label} has non-finite dimensions.")
                continue
            if (opening.offset < 0 or opening.width <= 0
                    or opening.offset + opening.width > wall_length + 1e-9):
                errors.append(f"{label} does not fit on wall {opening.wall_index + 1}.")
            if (opening.height <= 0 or opening.sill_height < 0
                    or opening.sill_height + opening.height > self.height + 1e-9):
                errors.append(f"{label} exceeds the room height.")
        return errors

    def next_diffuser_tag(self):
        used_numbers = [
            int(match.group(1))
            for diffuser in self.diffusers
            if (match := re.fullmatch(r"D(\d+)", diffuser.tag))
        ]
        number = max(self.next_diffuser_tag_number,
                     max(used_numbers, default=0) + 1)
        self.next_diffuser_tag_number = number + 1
        return f"D{number}"

    def to_dict(self):
        data = {
            "name": self.name,
            "canonical_room_id": self.canonical_room_id,
            "geometry_revision": self.geometry_revision,
            "height": self.height,
            "wall_thickness": self.wall_thickness,
            "origin": list(self.origin),
            "next_diffuser_tag_number": self.next_diffuser_tag_number,
            "walls": [{"length": w.length, "angle": w.angle} for w in self.walls],
            "openings": [
                {
                    "kind": o.kind,
                    "wall_index": o.wall_index,
                    "offset": o.offset,
                    "width": o.width,
                    "height": o.height,
                    "sill_height": o.sill_height
                }
                for o in self.openings
            ],
            "diffusers": [
                {"id": d.id, "tag": d.tag, "x_m": d.x_m, "y_m": d.y_m,
                 "throw_m": d.throw_m,
                 "throw_t50_m": (d.throw_m if abs(d.throw_target_velocity_fpm - 50.0) < 1e-6 else None),
                 "throw_50fpm_m": (d.throw_m if abs(d.throw_target_velocity_fpm - 50.0) < 1e-6 else None),
                 "throw_target_velocity_fpm": d.throw_target_velocity_fpm,
                 "throw_basis": d.throw_basis,
                 "diffuser_option_key": d.diffuser_option_key,
                 "diffuser_operating_point_signature": d.diffuser_operating_point_signature,
                 "pattern": d.pattern,
                 "blank_side_deg": d.blank_side_deg,
                 "discharge_pattern": d.discharge_pattern,
                 "direction_deg": d.direction_deg,
                 "rotation_deg": d.rotation_deg,
                 "face_width_m": d.face_width_m,
                 "face_height_m": d.face_height_m,
                 "neck_width_m": d.neck_width_m,
                 "neck_height_m": d.neck_height_m,
                 "dimensions_basis": d.dimensions_basis,
                 "family_id": d.family_id,
                 "throw_target_velocity_fpm": d.throw_target_velocity_fpm,
                 "canonical_room_id": d.canonical_room_id or self.canonical_room_id,
                 "geometry_revision": (
                     d.geometry_revision if d.geometry_revision is not None
                     else self.geometry_revision),
                 "stale": d.stale, "stale_reason": d.stale_reason}
                for d in self.diffusers
            ],
            "returns": [
                {"id": r.id, "tag": r.tag, "x_m": r.x_m, "y_m": r.y_m,
                 "size_in": r.size_in, "airflow_cfm": r.airflow_cfm,
                 "canonical_room_id": r.canonical_room_id or self.canonical_room_id,
                 "geometry_revision": (
                     r.geometry_revision if r.geometry_revision is not None
                     else self.geometry_revision),
                 "stale": r.stale, "stale_reason": r.stale_reason}
                for r in self.returns
            ],
            "dampers": [
                {"x_m": item.x_m, "y_m": item.y_m,
                 "rotation_deg": item.rotation_deg, "scale": item.scale,
                 "anchor": "center"}
                for item in self.dampers
            ],
            "indoor_units": [
                {"indoor_unit_id": item.indoor_unit_id,
                 "x_m": item.x_m, "y_m": item.y_m,
                 "rotation_deg": item.rotation_deg, "anchor": "center"}
                for item in self.indoor_units
            ],
            "layout_stale": self.layout_stale,
            "layout_validation_errors": list(self.layout_validation_errors),
            "engineering_status": self.engineering_status,
            "air_distribution_screening": dict(self.air_distribution_screening),
        }
        return data

    @staticmethod
    def from_dict(d):
        d = ensure_indoor_unit_ids(d)
        r = Room(
            name=d.get("name", "Room"),
            canonical_room_id=d.get("canonical_room_id"),
            geometry_revision=d.get("geometry_revision"),
            height=float(d.get("height", 2.80)),
            wall_thickness=float(d.get("wall_thickness", 0.20)),
            walls=[Wall(float(w["length"]), float(w["angle"])) for w in d.get("walls", [])],
            origin=tuple(float(value) for value in d.get("origin", (0.0, 0.0))),
            layout_stale=bool(d.get("layout_stale", False)),
            layout_validation_errors=list(
                d.get("layout_validation_errors", [])),
            engineering_status=str(d.get("engineering_status", "PRELIMINARY")),
            air_distribution_screening=dict(
                d.get("air_distribution_screening", {}) or {}),
        )
        if r.canonical_room_id:
            for kind in ("diffusers", "returns"):
                for item in d.get(kind, []):
                    if "canonical_room_id" not in item:
                        raise ValueError(
                            f"Canonical {kind[:-1]} placements must include canonical_room_id.")
                    if "geometry_revision" not in item:
                        raise ValueError(
                            f"Canonical {kind[:-1]} placements must include geometry_revision.")
        r.openings = [
            Opening(
                kind=op["kind"],
                wall_index=int(op["wall_index"]),
                offset=float(op["offset"]),
                width=float(op.get("width", 0.9)),
                height=float(op.get("height", 2.1)),
                sill_height=float(op.get("sill_height", 0.0))
            )
            for op in d.get("openings", [])
        ]
        r.diffusers = [
            DiffuserPlacement(
                tag=df.get("tag", f"D{index + 1}"),
                x_m=float(df["x_m"]),
                y_m=float(df["y_m"]),
                throw_t50_m=float(
                    df.get("throw_m", df.get("throw_t50_m", df.get("throw_50fpm_m", 2.4)))
                ),
                throw_basis=str(df.get("throw_basis", "legacy_unverified")),
                diffuser_option_key=str(df.get("diffuser_option_key") or ""),
                diffuser_operating_point_signature=str(
                    df.get("diffuser_operating_point_signature") or ""),
                id=str(df.get("id") or uuid.uuid4().hex),
                pattern=str(df.get("pattern") or ""),
                blank_side_deg=(
                    None if df.get("blank_side_deg") is None
                    else int(df["blank_side_deg"])),
                discharge_pattern=str(df.get("discharge_pattern") or (
                    "3-way" if df.get("pattern") == "3-way" else "4-way")),
                direction_deg=float(df.get("direction_deg", 0.0)),
                rotation_deg=float(df.get("rotation_deg", 0.0)),
                face_width_m=(None if df.get("face_width_m") is None else float(df["face_width_m"])),
                face_height_m=(None if df.get("face_height_m") is None else float(df["face_height_m"])),
                neck_width_m=(None if df.get("neck_width_m") is None else float(df["neck_width_m"])),
                neck_height_m=(None if df.get("neck_height_m") is None else float(df["neck_height_m"])),
                dimensions_basis=str(df.get("dimensions_basis") or "nominal_size_proxy"),
                family_id=str(df.get("family_id") or "square_scd1_scd2_supply"),
                throw_target_velocity_fpm=float(df.get("throw_target_velocity_fpm", 50.0)),
                canonical_room_id=df.get(
                    "canonical_room_id", r.canonical_room_id),
                geometry_revision=df.get(
                    "geometry_revision", r.geometry_revision),
                stale=bool(df.get("stale", False)),
                stale_reason=df.get("stale_reason"),
            )
            for index, df in enumerate(d.get("diffusers", []))
        ]
        r.returns = [
            ReturnPlacement(
                tag=rf.get("tag", f"R{index + 1}"),
                x_m=float(rf["x_m"]),
                y_m=float(rf["y_m"]),
                size_in=int(rf.get("size_in", 0) or 0),
                id=str(rf.get("id") or uuid.uuid4().hex),
                airflow_cfm=(
                    None if rf.get("airflow_cfm") is None
                    else float(rf["airflow_cfm"])),
                canonical_room_id=rf.get(
                    "canonical_room_id", r.canonical_room_id),
                geometry_revision=rf.get(
                    "geometry_revision", r.geometry_revision),
                stale=bool(rf.get("stale", False)),
                stale_reason=rf.get("stale_reason"),
            )
            for index, rf in enumerate(d.get("returns", []))
        ]
        r.dampers = [
            DamperPlacement(
                x_m=_center_saved_component(item, "damper")[0],
                y_m=_center_saved_component(item, "damper")[1],
                rotation_deg=float(item.get("rotation_deg", 0.0)),
                scale=float(item.get("scale", 1.0)),
            )
            for item in d.get("dampers", [])
        ]
        r.indoor_units = [
            IndoorUnitPlacement(
                x_m=_center_saved_component(item, "indoor_unit")[0],
                y_m=_center_saved_component(item, "indoor_unit")[1],
                rotation_deg=float(item.get("rotation_deg", 0.0)),
                indoor_unit_id=str(item["indoor_unit_id"]),
            )
            for item in d.get("indoor_units", [])
        ]
        existing_tag_numbers = [
            int(match.group(1))
            for diffuser in r.diffusers
            if (match := re.fullmatch(r"D(\d+)", diffuser.tag))
        ]
        r.next_diffuser_tag_number = max(
            int(d.get("next_diffuser_tag_number", 1)),
            max(existing_tag_numbers, default=0) + 1)
        if r.canonical_room_id:
            expected_revision = r.geometry_revision
            for placement in (*r.diffusers, *r.returns):
                if not placement.canonical_room_id:
                    raise ValueError(
                        "Canonical room placements must include canonical_room_id.")
                if placement.canonical_room_id != r.canonical_room_id:
                    raise ValueError(
                        "Placement canonical_room_id does not match its Room.")
                if expected_revision is None or placement.geometry_revision is None:
                    raise ValueError(
                        "Canonical room placements must include geometry_revision.")
                if placement.geometry_revision != expected_revision:
                    raise ValueError(
                        "Placement geometry_revision does not match its Room.")
        return r


def default_cad_room():
    walls = [
        Wall(5.0, 0.0), Wall(3.0, 90.0), Wall(2.5, 180.0),
        Wall(2.0, 90.0), Wall(2.5, 180.0), Wall(5.0, 270.0)
    ]
    r = Room(name="Executive Suite", height=2.80, wall_thickness=0.20, walls=walls)
    r.openings = [
        Opening(kind="DOOR", wall_index=0, offset=1.0, width=0.90, height=2.10, sill_height=0.0),
        Opening(kind="WINDOW", wall_index=1, offset=0.8, width=1.40, height=1.30, sill_height=0.90)
    ]
    r.diffusers = [
        DiffuserPlacement("D1", 1.8, 1.5, 2.2),
        DiffuserPlacement("D2", 1.8, 3.8, 2.2)
    ]
    return r


class PlanView(QWidget):
    show_symbol_arrows = True
    polygon_drawn = Signal(object)
    cursor_info_changed = Signal(float, float, int)
    wall_selected = Signal(int)
    wall_double_clicked = Signal(int)

    def __init__(self, on_change_callback=None):
        super().__init__()
        self.room = default_cad_room()
        self.on_change = on_change_callback

        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(500, 480)

        self.mode = "SELECT"
        self.selected_wall_idx = -1
        self.drawing_points = []
        self.typed_buffer = ""

        self.snap_grid = True
        self.grid_size = 0.10
        self.ortho_snap = True
        self.osnap_active = True

        self.zoom = 55.0
        self.pan = QPointF(140.0, 360.0)
        self._last_mouse_pos = None
        self._drag_vertex_idx = None
        self._drag_diffuser_idx = None
        self._drag_diffuser_changed = False
        self._drag_invalid_reason = None
        self._drag_diffuser_original_position = None
        self.selected_component = None
        self._drag_component = None
        self._drag_component_changed = False
        self._drag_component_error = None
        self.last_component_placement_error = ""
        self.active_throw_m = None
        self.active_family_id = "square_scd1_scd2_supply"
        self.active_discharge_pattern = "4-way"
        self.active_throw_target_velocity_fpm = 50.0
        self.active_face_width_m = None
        self.active_face_height_m = None
        self.active_neck_width_m = None
        self.active_neck_height_m = None
        self.active_dimensions_basis = "nominal_size_proxy"
        self.active_throw_base_t50_ft = None
        self.active_throw_direction_factor_ranges = {}
        self.active_throw_basis = "legacy_unverified"
        self.active_option_key = ""
        self.active_operating_point_signature = ""
        self.face_half_extent_m = None
        self.min_spacing_m = DEFAULT_MIN_SPACING_M
        self.setCursor(Qt.ArrowCursor)
        self.selected_diffuser_idx = -1

        self.cursor_world = (0.0, 0.0)
        self.active_osnap_target = None

    def to_screen(self, pt):
        wx, wy = pt
        return QPointF(self.pan.x() + wx * self.zoom, self.pan.y() - wy * self.zoom)

    def to_world(self, screen_pt):
        wx = (screen_pt.x() - self.pan.x()) / self.zoom
        wy = (self.pan.y() - screen_pt.y()) / self.zoom
        return wx, wy

    def set_room(self, room):
        self.room = room
        if self.selected_wall_idx >= len(self.room.walls):
            self.selected_wall_idx = -1
        self.update()

    def zoom_extents(self):
        pts = self.room.points() if not self.drawing_points else self.drawing_points
        if len(pts) < 2:
            return
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        w = max(max_x - min_x, 1.0)
        h = max(max_y - min_y, 1.0)

        margin = 90
        avail_w = max(self.width() - margin * 2, 100)
        avail_h = max(self.height() - margin * 2, 100)
        self.zoom = min(avail_w / w, avail_h / h)
        mid_x = (min_x + max_x) / 2
        mid_y = (min_y + max_y) / 2
        self.pan = QPointF(self.width() / 2 - mid_x * self.zoom,
                           self.height() / 2 + mid_y * self.zoom)
        self.update()

    def get_osnap_points(self):
        targets = []
        pts = self.drawing_points if self.mode == "DRAW" else self.room.polygon()
        if not pts:
            return targets
        for idx, p in enumerate(pts):
            targets.append((p[0], p[1], "END", idx))
        n = len(pts)
        count = n if (self.room.is_closed() or self.mode != "DRAW") else n - 1
        for i in range(count):
            p1, p2 = pts[i], pts[(i + 1) % n]
            targets.append(((p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0, "MID", i))
        return targets

    def apply_snapping(self, raw_wx, raw_wy, ref_pt=None, *, use_osnap=True):
        self.active_osnap_target = None
        if self.osnap_active and use_osnap:
            for tx, ty, kind, idx in self.get_osnap_points():
                if math.hypot(raw_wx - tx, raw_wy - ty) < (18 / self.zoom):
                    self.active_osnap_target = (tx, ty, kind, idx)
                    return tx, ty

        wx, wy = raw_wx, raw_wy
        if self.ortho_snap and ref_pt is not None:
            rx, ry = ref_pt
            dx, dy = wx - rx, wy - ry
            dist = math.hypot(dx, dy)
            if dist > 0.05:
                ang = (math.degrees(math.atan2(dy, dx))) % 360
                for target_ang in [0, 45, 90, 135, 180, 225, 270, 315, 360]:
                    if abs(ang - target_ang) < 6.0 or abs(ang - target_ang + 360) < 6.0:
                        rad = math.radians(target_ang)
                        wx = rx + dist * math.cos(rad)
                        wy = ry + dist * math.sin(rad)
                        break

        if self.snap_grid:
            wx = round(wx / self.grid_size) * self.grid_size
            wy = round(wy / self.grid_size) * self.grid_size

        return round(wx, 3), round(wy, 3)

    def keyPressEvent(self, event):
        key = event.key()
        text = event.text()

        if key in (Qt.Key_Delete, Qt.Key_Backspace) and self.selected_component:
            self.delete_selected_component()
            return
        if key == Qt.Key_R and self.selected_component:
            self.rotate_selected_component()
            return
        if 0 <= self.selected_diffuser_idx < len(self.room.diffusers):
            if key == Qt.Key_R:
                diffuser = self.room.diffusers[self.selected_diffuser_idx]
                diffuser.rotation_deg = (float(diffuser.rotation_deg) + 90.0) % 360.0
                self._mark_diffuser_block_stale(diffuser, "Diffuser block rotation changed.")
                return
            pattern_keys = {
                Qt.Key_1: ("1-way", None),
                Qt.Key_2: ("2-way-opposed", None),
                Qt.Key_3: ("3-way", 180),
                Qt.Key_4: ("4-way", None),
            }
            if key in pattern_keys:
                diffuser = self.room.diffusers[self.selected_diffuser_idx]
                if diffuser.family_id == "round_ccd_supply":
                    QToolTip.showText(
                        self.mapToGlobal(self.rect().center()),
                        "Round CCD is a fixed radial 360° discharge block; use R to rotate its CAD orientation.",
                        self,
                    )
                    return
                if diffuser.family_id == "square_scd3":
                    QToolTip.showText(
                        self.mapToGlobal(self.rect().center()),
                        "SCD3 throw and discharge variant are tied to the selected catalog operating curve. Change the variant in Phase 4, then reselect it.",
                        self,
                    )
                    return
                if diffuser.family_id == "4scd":
                    QToolTip.showText(
                        self.mapToGlobal(self.rect().center()),
                        "This generic ASHRAE coefficient is valid only for the explicit 4-way family; use R only for CAD rotation.",
                        self,
                    )
                    return
                pattern, default_blank = pattern_keys[key]
                if diffuser.family_id == "square_scd1_scd2_supply":
                    factor = dict(self.active_throw_direction_factor_ranges.get(pattern) or {})
                    base_t50 = self.active_throw_base_t50_ft
                    factor_max = factor.get("max")
                    if base_t50 is None or factor_max is None:
                        QToolTip.showText(
                            self.mapToGlobal(self.rect().center()),
                            "This SCD1/SCD2 operating point has no owner-reviewed factor for that pattern.",
                            self,
                        )
                        return
                    diffuser.throw_m = float(base_t50) * float(factor_max) * 0.3048
                    diffuser.throw_basis = "owner_reviewed_preliminary"
                    self.active_throw_m = diffuser.throw_m
                    self.active_throw_calculation = {
                        **dict(self.active_throw_calculation or {}),
                        "status": "owner_reviewed_preliminary",
                        "method": "owner_reviewed_SCD1_SCD2_catalog_throw",
                        "throw_profile_status": "owner_reviewed",
                        "verification_status": "not_manufacturer_verified",
                        "base_throw_t50_ft": float(base_t50),
                        "direction_factor_range": factor,
                        "applied_direction_factor": float(factor_max),
                        "discharge_pattern": pattern,
                        "throw_m": diffuser.throw_m,
                        "approval_status": "PRELIMINARY",
                    }
                diffuser.discharge_pattern = pattern
                diffuser.pattern = pattern
                self.active_discharge_pattern = pattern
                if pattern == "3-way" and diffuser.blank_side_deg is None:
                    diffuser.blank_side_deg = default_blank
                elif pattern != "3-way":
                    diffuser.blank_side_deg = None
                self._mark_diffuser_block_stale(
                    diffuser, f"Diffuser discharge pattern changed to {pattern}."
                )
                return

        if key in (Qt.Key_Delete, Qt.Key_Backspace) and self.selected_wall_idx >= 0:
            self.delete_selected_wall()
            return
        if key == Qt.Key_Escape:
            if (self._drag_diffuser_idx is not None
                    and self._drag_diffuser_original_position is not None
                    and 0 <= self._drag_diffuser_idx < len(self.room.diffusers)):
                diffuser = self.room.diffusers[self._drag_diffuser_idx]
                original = self._drag_diffuser_original_position
                diffuser.x_m, diffuser.y_m = original
            self._drag_diffuser_idx = None
            self._drag_diffuser_changed = False
            self._drag_invalid_reason = None
            self._drag_diffuser_original_position = None
            self._drag_component = None
            self._drag_component_changed = False
            self._drag_component_error = None
            self.selected_diffuser_idx = -1
            self.selected_wall_idx = -1
            self.mode = "SELECT"
            self.typed_buffer = ""
            self.setCursor(Qt.ArrowCursor)
            self.wall_selected.emit(-1)
            self.update()
            return
        if key == Qt.Key_C and self.mode in ("SELECT", "DRAW"):
            self.mode = "PICK_CLOSE"
            self.update()
            return

        if self.mode == "DRAW":
            if text and text in "0123456789.":
                self.typed_buffer += text
                self.update()
                return
            elif key in (Qt.Key_Return, Qt.Key_Enter):
                if self.typed_buffer:
                    try:
                        self.add_wall_with_exact_length(float(self.typed_buffer))
                    except ValueError:
                        pass
                    self.typed_buffer = ""
                    self.update()
                    return

        super().keyPressEvent(event)

    def _mark_diffuser_block_stale(self, diffuser, reason):
        # Pattern/rotation edits are recalculated immediately. Keep the selected
        # block current while invalidating any measured ADPI signature.
        diffuser.stale = False
        diffuser.stale_reason = None
        self._revalidate_room_layout()
        if self.on_change:
            self.on_change()
        self.update()

    def add_wall_with_exact_length(self, exact_len):
        if exact_len <= 0:
            return
        if not self.drawing_points:
            self.drawing_points.append((0.0, 0.0))

        last_p = self.drawing_points[-1]
        dx = self.cursor_world[0] - last_p[0]
        dy = self.cursor_world[1] - last_p[1]
        cur_ang = math.atan2(dy, dx)

        if self.ortho_snap:
            deg = (math.degrees(cur_ang)) % 360
            for t_ang in [0, 45, 90, 135, 180, 225, 270, 315, 360]:
                if abs(deg - t_ang) < 22.5 or abs(deg - t_ang + 360) < 22.5:
                    cur_ang = math.radians(t_ang)
                    break

        new_x = round(last_p[0] + exact_len * math.cos(cur_ang), 3)
        new_y = round(last_p[1] + exact_len * math.sin(cur_ang), 3)
        self.drawing_points.append((new_x, new_y))
        self.update()

    def delete_selected_wall(self):
        idx = self.selected_wall_idx
        if 0 <= idx < len(self.room.walls):
            del self.room.walls[idx]
            self.room.openings = [op for op in self.room.openings if op.wall_index != idx]
            for op in self.room.openings:
                if op.wall_index > idx:
                    op.wall_index -= 1
            self.selected_wall_idx = -1
            self.wall_selected.emit(-1)
            if self.on_change:
                self.on_change()
            self.update()

    def wheelEvent(self, event):
        pos = event.position()
        old_wx, old_wy = self.to_world(pos)
        delta = event.angleDelta().y()
        factor = 1.15 if delta > 0 else (1.0 / 1.15)
        self.zoom = max(6.0, min(self.zoom * factor, 400.0))
        self.pan = QPointF(pos.x() - old_wx * self.zoom, pos.y() + old_wy * self.zoom)
        self.update()

    def _point_in_polygon(self, x, y, poly):
        return self.room.geometry.contains_point(x, y)

    def validate_diffuser_positions(self, positions_m) -> LayoutValidationResult:
        result = validate_diffuser_layout(
            self.room.geometry, positions_m,
            wall_clearance_m=DEFAULT_WALL_CLEARANCE_M,
            min_spacing_m=self.min_spacing_m,
            face_half_extent_m=self.face_half_extent_m,
        )
        if not result.valid:
            return result
        for index, (x_m, y_m) in enumerate(positions_m):
            for ret in self.room.returns:
                if math.dist((x_m, y_m), (ret.x_m, ret.y_m)) < (
                        self.min_spacing_m - 1e-9):
                    return LayoutValidationResult(
                        False, "spacing",
                        f"Diffuser {index + 1} is closer than the "
                        f"{self.min_spacing_m:.3f} m minimum spacing to "
                        f"return {ret.tag}.",
                        invalid_diffuser_index=index)
        return result

    def validate_return_positions(self) -> list[str]:
        errors = []
        for ret in self.room.returns:
            face = (return_face_half_extent_m(ret.size_in)
                    if ret.size_in > 0 else None)
            validation = validate_diffuser_layout(
                self.room.geometry, [(ret.x_m, ret.y_m)],
                wall_clearance_m=DEFAULT_WALL_CLEARANCE_M,
                min_spacing_m=self.min_spacing_m,
                face_half_extent_m=face)
            if not validation.valid:
                errors.append(f"Return {ret.tag}: {validation.reason}")
        return errors

    def add_diffuser_at(self, x_m: float, y_m: float) -> LayoutValidationResult:
        candidate = (round(x_m, 2), round(y_m, 2))
        proposed = [(d.x_m, d.y_m) for d in self.room.diffusers]
        proposed.append(candidate)
        result = self.validate_diffuser_positions(proposed)
        if result.valid:
            if (self.active_throw_m is None
                    or not math.isfinite(float(self.active_throw_m))
                    or self.active_throw_m <= 0):
                return LayoutValidationResult(
                    False, "throw_unavailable",
                    "Select a diffuser with an available source-based throw profile at its stated terminal velocity before placing supply diffusers.")
            tag = self.room.next_diffuser_tag()
            self.room.diffusers.append(
                DiffuserPlacement(
                    tag, *candidate, self.active_throw_m,
                    throw_basis=self.active_throw_basis,
                    diffuser_option_key=self.active_option_key,
                    family_id=self.active_family_id,
                    throw_target_velocity_fpm=self.active_throw_target_velocity_fpm,
                    face_width_m=self.active_face_width_m,
                    face_height_m=self.active_face_height_m,
                    neck_width_m=self.active_neck_width_m,
                    neck_height_m=self.active_neck_height_m,
                    dimensions_basis=self.active_dimensions_basis,
                    pattern=self.active_discharge_pattern,
                    discharge_pattern=self.active_discharge_pattern,
                    blank_side_deg=(180 if self.active_discharge_pattern == "3-way" else None),
                    diffuser_operating_point_signature=(
                        self.active_operating_point_signature
                    ),
                    canonical_room_id=self.room.canonical_room_id,
                    geometry_revision=self.room.geometry_revision))
        return result

    def delete_diffuser(self, index: int) -> bool:
        if not 0 <= index < len(self.room.diffusers):
            return False
        del self.room.diffusers[index]
        return True

    def move_diffuser_to(self, index: int, x_m: float,
                         y_m: float) -> LayoutValidationResult:
        if not 0 <= index < len(self.room.diffusers):
            return LayoutValidationResult(
                False, "index", "The selected diffuser no longer exists.",
                invalid_diffuser_index=index)
        proposed = [(d.x_m, d.y_m) for d in self.room.diffusers]
        proposed[index] = (x_m, y_m)
        result = self.validate_diffuser_positions(proposed)
        if result.valid:
            self.room.diffusers[index].x_m = x_m
            self.room.diffusers[index].y_m = y_m
        return result

    def _component_list(self, kind):
        return self.room.dampers if kind == "damper" else self.room.indoor_units

    def _component_corners(self, kind, item, x_m=None, y_m=None,
                           rotation_deg=None):
        scale = item.scale if kind == "damper" else 1.0
        x_m = item.x_m if x_m is None else x_m
        y_m = item.y_m if y_m is None else y_m
        angle = math.radians(
            item.rotation_deg if rotation_deg is None else rotation_deg)
        c, s = math.cos(angle), math.sin(angle)
        min_x, min_y, max_x, max_y = component_local_bounds(kind, scale)
        return [
            (x_m + x * c - y * s, y_m + x * s + y * c)
            for x, y in ((min_x, min_y), (max_x, min_y),
                         (max_x, max_y), (min_x, max_y))
        ]

    @staticmethod
    def _aabb(points):
        xs, ys = zip(*points, strict=True)
        return min(xs), min(ys), max(xs), max(ys)

    @staticmethod
    def _aabbs_overlap(a, b):
        return (min(a[2], b[2]) > max(a[0], b[0]) + 1e-6
                and min(a[3], b[3]) > max(a[1], b[1]) + 1e-6)

    def _validate_component(self, kind, item, x_m, y_m, rotation_deg,
                            ignore_index=None):
        if not self.room.geometry.is_valid:
            return False, "Draw and close the room before placing equipment."
        corners = self._component_corners(
            kind, item, x_m, y_m, rotation_deg)
        # Sample the full footprint boundary so concave room edges are respected.
        samples = []
        for start, end in zip(corners, corners[1:] + corners[:1], strict=True):
            length = math.dist(start, end)
            steps = max(1, math.ceil(length / 0.08))
            samples.extend((
                start[0] + (end[0] - start[0]) * step / steps,
                start[1] + (end[1] - start[1]) * step / steps,
            ) for step in range(steps + 1))
        samples.append((x_m, y_m))
        if not all(self.room.geometry.contains_point(*point) for point in samples):
            return False, "The equipment footprint must remain inside the room."

        candidate_box = self._aabb(corners)
        for other_kind in ("damper", "indoor_unit"):
            for index, other in enumerate(self._component_list(other_kind)):
                if other_kind == kind and index == ignore_index:
                    continue
                other_box = self._aabb(self._component_corners(other_kind, other))
                if self._aabbs_overlap(candidate_box, other_box):
                    return False, "Equipment footprints cannot overlap."

        # Treat diffuser faces and return grilles as square footprints for collision checks.
        fixtures = [(d.x_m, d.y_m, self.face_half_extent_m or 0.30)
                    for d in self.room.diffusers]
        fixtures.extend(
            (r.x_m, r.y_m,
             return_face_half_extent_m(r.size_in) if r.size_in > 0 else 0.30)
            for r in self.room.returns)
        for cx, cy, half in fixtures:
            if self._aabbs_overlap(candidate_box,
                                   (cx - half, cy - half, cx + half, cy + half)):
                return False, "Equipment footprint overlaps a diffuser or return."
        return True, ""

    def add_damper_at(self, x_m: float, y_m):
        placement = DamperPlacement(round(x_m, 3), round(y_m, 3))
        valid, self.last_component_placement_error = self._validate_component(
            "damper", placement, placement.x_m, placement.y_m,
            placement.rotation_deg)
        if not valid:
            return False
        self.room.dampers.append(placement)
        self.selected_component = ("damper", len(self.room.dampers) - 1)
        return True

    def add_indoor_unit_at(self, x_m: float, y_m: float):
        placement = IndoorUnitPlacement(round(x_m, 3), round(y_m, 3))
        valid, self.last_component_placement_error = self._validate_component(
            "indoor_unit", placement, placement.x_m, placement.y_m,
            placement.rotation_deg)
        if not valid:
            return False
        self.room.indoor_units.append(placement)
        self.selected_component = ("indoor_unit", len(self.room.indoor_units) - 1)
        return True

    def _component_at_screen(self, pos):
        for kind in ("indoor_unit", "damper"):
            items = self._component_list(kind)
            for index in range(len(items) - 1, -1, -1):
                points = [self.to_screen(point) for point in
                          self._component_corners(kind, items[index])]
                box = self._aabb([(point.x(), point.y()) for point in points])
                if box[0] - 6 <= pos.x() <= box[2] + 6 and \
                        box[1] - 6 <= pos.y() <= box[3] + 6:
                    return kind, index
        return None

    def delete_selected_component(self):
        if not self.selected_component:
            return False
        kind, index = self.selected_component
        items = self._component_list(kind)
        if not 0 <= index < len(items):
            self.selected_component = None
            return False
        del items[index]
        self.selected_component = None
        if self.on_change:
            self.on_change()
        self.update()
        return True

    def rotate_selected_component(self):
        if not self.selected_component:
            return False
        kind, index = self.selected_component
        items = self._component_list(kind)
        if not 0 <= index < len(items):
            return False
        item = items[index]
        rotation = (item.rotation_deg + 90.0) % 360
        valid, self.last_component_placement_error = self._validate_component(
            kind, item, item.x_m, item.y_m, rotation, ignore_index=index)
        if not valid:
            return False
        item.rotation_deg = rotation
        if self.on_change:
            self.on_change()
        self.update()
        return True

    def mouseDoubleClickEvent(self, event):
        pos = event.position()
        wx, wy = self.to_world(pos)
        pts = self.room.points()
        for i in range(len(self.room.walls)):
            p1, p2 = pts[i], pts[i + 1]
            dx, dy = p2[0] - p1[0], p2[1] - p1[1]
            l2 = dx * dx + dy * dy
            if l2 == 0:
                continue
            t = max(0.0, min(1.0, ((wx - p1[0]) * dx + (wy - p1[1]) * dy) / l2))
            proj = (p1[0] + t * dx, p1[1] + t * dy)
            if math.hypot(wx - proj[0], wy - proj[1]) < 0.25:
                self.wall_double_clicked.emit(i)
                return

        validation = self.add_diffuser_at(wx, wy)
        if not validation.valid:
            QMessageBox.warning(self, "Diffuser placement", validation.reason)
            return
        if validation.limitations:
            QMessageBox.warning(
                self, "Diffuser placement", " ".join(validation.limitations))
        if self.on_change:
            self.on_change()
        self.update()


    def mousePressEvent(self, event):
        pos = event.position()
        if event.button() in (Qt.RightButton, Qt.MiddleButton):
            if event.button() == Qt.RightButton and self.mode == "SELECT":
                component = self._component_at_screen(pos)
                if component is not None:
                    self.selected_component = component
                    self.delete_selected_component()
                    return
                for i, d in enumerate(self.room.diffusers):
                    sd = self.to_screen((d.x_m, d.y_m))
                    if math.hypot(pos.x() - sd.x(), pos.y() - sd.y()) < 16:
                        self.delete_diffuser(i)
                        if self.on_change:
                            self.on_change()
                        self.update()
                        return
            self._last_mouse_pos = pos
            return

        if event.button() == Qt.LeftButton:
            wx, wy = self.cursor_world

            if self.mode == "PICK_CLOSE":
                target_pt = (wx, wy)
                if self.active_osnap_target and self.active_osnap_target[2] == "END":
                    target_pt = (self.active_osnap_target[0], self.active_osnap_target[1])
                self.close_room_to_point(target_pt)
                self.mode = "SELECT"
                self.update()
                return

            if self.mode == "DRAW":
                self.typed_buffer = ""
                self.drawing_points.append((wx, wy))
                self.update()
                return

            if self.mode in ("ADD_DAMPER", "ADD_INDOOR_UNIT"):
                raw_wx, raw_wy = self.to_world(pos)
                self.cursor_world = self.apply_snapping(
                    raw_wx, raw_wy, use_osnap=True)
                wx, wy = self.cursor_world
                placed = (self.add_damper_at(wx, wy)
                          if self.mode == "ADD_DAMPER"
                          else self.add_indoor_unit_at(wx, wy))
                if placed:
                    self.mode = "SELECT"
                    if self.on_change:
                        self.on_change()
                elif self.last_component_placement_error:
                    QToolTip.showText(
                        event.globalPosition().toPoint(),
                        self.last_component_placement_error, self)
                self.update()
                return

            if self.mode == "SELECT":
                # 1) Check diffusers first so dragging takes priority.
                for i, d in enumerate(self.room.diffusers):
                    sd = self.to_screen((d.x_m, d.y_m))
                    if math.hypot(pos.x() - sd.x(), pos.y() - sd.y()) < 16:
                        self._drag_diffuser_idx = i
                        self._drag_diffuser_changed = False
                        self._drag_invalid_reason = None
                        self._drag_diffuser_original_position = (d.x_m, d.y_m)
                        self.selected_diffuser_idx = i
                        self.setFocus(Qt.MouseFocusReason)
                        self.setCursor(Qt.ClosedHandCursor)
                        self.update()
                        return

                # HVAC components are selectable and draggable by their footprint.
                component = self._component_at_screen(pos)
                if component is not None:
                    self.selected_component = component
                    self._drag_component = component
                    self._drag_component_changed = False
                    self._drag_component_error = None
                    self.setCursor(Qt.ClosedHandCursor)
                    self.update()
                    return
                self.selected_component = None

                # 2) Then check polygon vertices.
                pts = self.room.points()
                for i, v in enumerate(pts):
                    sv = self.to_screen(v)
                    if math.hypot(pos.x() - sv.x(), pos.y() - sv.y()) < 14:
                        self._drag_vertex_idx = i
                        return

                # 3) Finally, check for a wall selection.
                clicked_wall = self._find_wall_at(wx, wy)
                self.selected_wall_idx = clicked_wall if clicked_wall is not None else -1
                self.wall_selected.emit(self.selected_wall_idx)
                self.update()
                return

            if self.mode in ("ADD_DOOR", "ADD_WINDOW"):
                wall_idx, offset = self._find_nearest_wall(wx, wy)
                if wall_idx is not None:
                    kind = "DOOR" if self.mode == "ADD_DOOR" else "WINDOW"
                    w = 0.90 if kind == "DOOR" else 1.20
                    h = 2.10 if kind == "DOOR" else 1.30
                    sill = 0.0 if kind == "DOOR" else 0.90
                    self.room.openings.append(Opening(kind, wall_idx, round(offset, 2), w, h, sill))
                    self.mode = "SELECT"
                    if self.on_change:
                        self.on_change()
                    self.update()

    def close_room_to_point(self, target_pt):
        if self.drawing_points:
            self.drawing_points.append(target_pt)
            pts = list(self.drawing_points)
            self.drawing_points = []
            self.polygon_drawn.emit(pts)
        else:
            pts = self.room.points()
            if not pts:
                return
            last_p = pts[-1]
            dx = target_pt[0] - last_p[0]
            dy = target_pt[1] - last_p[1]
            dist = math.hypot(dx, dy)
            if dist > 0.02:
                ang = (math.degrees(math.atan2(dy, dx))) % 360.0
                if dist > 0.05:
                    self.room.walls.append(Wall(round(dist, 3), round(ang, 1)))
                if self.on_change:
                    self.on_change()

    def _find_wall_at(self, wx, wy):
        pts = self.room.points()
        for i in range(len(self.room.walls)):
            p1, p2 = pts[i], pts[i + 1]
            dx, dy = p2[0] - p1[0], p2[1] - p1[1]
            l2 = dx * dx + dy * dy
            if l2 == 0:
                continue
            t = max(0.0, min(1.0, ((wx - p1[0]) * dx + (wy - p1[1]) * dy) / l2))
            proj = (p1[0] + t * dx, p1[1] + t * dy)
            if math.hypot(wx - proj[0], wy - proj[1]) < 0.28:
                return i
        return None

    def _find_nearest_wall(self, wx, wy):
        pts = self.room.points()
        if len(pts) < 2:
            return None, 0.0
        n = len(self.room.walls)
        best_idx, min_dist, best_offset = None, float("inf"), 0.0
        for i in range(n):
            p1, p2 = pts[i], pts[i + 1]
            dx, dy = p2[0] - p1[0], p2[1] - p1[1]
            l2 = dx * dx + dy * dy
            if l2 == 0:
                continue
            t = max(0.0, min(1.0, ((wx - p1[0]) * dx + (wy - p1[1]) * dy) / l2))
            proj_x, proj_y = p1[0] + t * dx, p1[1] + t * dy
            dist = math.hypot(wx - proj_x, wy - proj_y)
            if dist < min_dist and dist < 0.6:
                min_dist = dist
                best_idx = i
                best_offset = t * math.sqrt(l2)
        return best_idx, best_offset

    def mouseMoveEvent(self, event):
        pos = event.position()
        if event.buttons() & (Qt.RightButton | Qt.MiddleButton):
            if self._last_mouse_pos is not None:
                self.pan += (pos - self._last_mouse_pos)
                self._last_mouse_pos = pos
                self.update()
            return

        # 1. Convert to world coordinates and apply snapping first.
        raw_wx, raw_wy = self.to_world(pos)
        ref = None
        if self.mode == "DRAW" and self.drawing_points:
            ref = self.drawing_points[-1]
        elif self.mode == "SELECT" and self._drag_vertex_idx is not None:
            pts = self.room.points()
            ref = pts[self._drag_vertex_idx - 1] if self._drag_vertex_idx > 0 else pts[-1]

        self.cursor_world = self.apply_snapping(
            raw_wx, raw_wy, ref,
            use_osnap=(self._drag_diffuser_idx is None
                       and self._drag_component is None))

        cur_len, cur_ang = 0.0, 0.0
        if self.mode == "DRAW" and self.drawing_points:
            lp = self.drawing_points[-1]
            dx = self.cursor_world[0] - lp[0]
            dy = self.cursor_world[1] - lp[1]
            cur_len = math.hypot(dx, dy)
            cur_ang = (math.degrees(math.atan2(dy, dx))) % 360
        self.cursor_info_changed.emit(cur_len, cur_ang, len(self.drawing_points))

        # 2. Drag the diffuser smoothly while keeping it inside the room.
        if self._drag_component is not None and event.buttons() & Qt.LeftButton:
            kind, index = self._drag_component
            items = self._component_list(kind)
            if 0 <= index < len(items):
                item = items[index]
                nx, ny = self.cursor_world
                valid, self._drag_component_error = self._validate_component(
                    kind, item, nx, ny, item.rotation_deg,
                    ignore_index=index)
                if valid:
                    changed = (item.x_m, item.y_m) != (nx, ny)
                    item.x_m, item.y_m = nx, ny
                    self._drag_component_changed |= changed
                self.update()
            return

        if self._drag_diffuser_idx is not None and (event.buttons() & Qt.LeftButton):
            idx = self._drag_diffuser_idx
            if 0 <= idx < len(self.room.diffusers):
                nx, ny = self.cursor_world
                diffuser = self.room.diffusers[idx]
                changed = (diffuser.x_m, diffuser.y_m) != (nx, ny)
                validation = self.move_diffuser_to(idx, nx, ny)
                if validation.valid:
                    if changed:
                        self._drag_diffuser_changed = True
                        self._drag_invalid_reason = None
                else:
                    self._drag_invalid_reason = validation.reason
                self.update()
            return

        # 3. Edit polygon vertices.
        if self._drag_vertex_idx is not None and event.buttons() & Qt.LeftButton:
            if self.move_vertex_to(self._drag_vertex_idx, self.cursor_world):
                if self.on_change:
                    self.on_change()
                self.update()
            return

        self.update()

    def move_vertex_to(self, index: int, point: tuple[float, float]) -> bool:
        vertices = list(self.room.geometry.vertices)
        if not vertices:
            return False
        index %= len(vertices)
        vertices[index] = (float(point[0]), float(point[1]))
        ox, oy = vertices[0]
        local_points = [(x - ox, y - oy) for x, y in vertices]
        walls = []
        for start, end in itertools.pairwise(local_points + local_points[:1]):
            dx, dy = end[0] - start[0], end[1] - start[1]
            length = math.hypot(dx, dy)
            angle = math.degrees(math.atan2(dy, dx)) % 360.0
            walls.append(Wall(length, angle))
        self.room.origin = (ox, oy)
        self.room.walls = walls
        self._revalidate_room_layout()
        return True

    def _revalidate_room_layout(self):
        errors = []
        if self.room.diffusers:
            validation = self.validate_diffuser_positions(
                [(diffuser.x_m, diffuser.y_m)
                 for diffuser in self.room.diffusers])
            if not validation.valid:
                errors.append(validation.reason)
        errors.extend(self.validate_return_positions())
        errors.extend(self.room.validate_openings())
        self.room.layout_validation_errors = list(dict.fromkeys(errors))
        self.room.layout_stale = bool(errors)

    def mouseReleaseEvent(self, event):
        self._last_mouse_pos = None
        if self._drag_vertex_idx is not None:
            self._drag_vertex_idx = None
        was_dragging_diffuser = self._drag_diffuser_idx is not None
        was_dragging_component = self._drag_component is not None
        component_changed = self._drag_component_changed
        invalid_reason = self._drag_invalid_reason
        diffuser_changed = self._drag_diffuser_changed
        self._drag_diffuser_idx = None
        self._drag_diffuser_changed = False
        self._drag_invalid_reason = None
        self._drag_diffuser_original_position = None
        self._drag_component = None
        self._drag_component_changed = False
        self._drag_component_error = None
        self.setCursor(Qt.ArrowCursor)
        self.selected_diffuser_idx = -1
        if was_dragging_diffuser and invalid_reason:
            QMessageBox.warning(self, "Diffuser placement", invalid_reason)
        should_notify = (
            was_dragging_component and component_changed
            or not was_dragging_component
            and (not was_dragging_diffuser or diffuser_changed))
        if self.on_change and should_notify:
            self.on_change()
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#1e222a"))

        self._draw_grid(p)
        self._draw_room(p)
        self._draw_diffusers(p)
        self._draw_returns(p)
        self._draw_dampers_and_indoor_units(p)
        self._draw_drawing_overlay(p)
        self._draw_openings(p)
        self._draw_dimensions(p)
        self._draw_osnap_markers(p)
        self._draw_dynamic_input_hud(p)

    def _draw_grid(self, p):
        w_tl = self.to_world(QPointF(0, 0))
        w_br = self.to_world(QPointF(self.width(), self.height()))
        min_x = math.floor(w_tl[0]) - 1
        max_x = math.ceil(w_br[0]) + 1
        min_y = math.floor(w_br[1]) - 1
        max_y = math.ceil(w_tl[1]) + 1

        p.setPen(QPen(QColor(255, 255, 255, 12), 1))
        x = min_x
        while x <= max_x:
            p.drawLine(self.to_screen((x, min_y)), self.to_screen((x, max_y)))
            x += 1
        y = min_y
        while y <= max_y:
            p.drawLine(self.to_screen((min_x, y)), self.to_screen((max_x, y)))
            y += 1

        p.setPen(QPen(QColor(255, 255, 255, 38), 1.5))
        p.drawLine(self.to_screen((min_x, 0)), self.to_screen((max_x, 0)))
        p.drawLine(self.to_screen((0, min_y)), self.to_screen((0, max_y)))

    def _draw_room(self, p):
        pts = self.room.points()
        if len(pts) < 2:
            return

        s_pts = [self.to_screen(pt) for pt in pts]
        closed = self.room.is_closed()
        pixel_thick = max(self.room.wall_thickness * self.zoom, 4.0)

        if closed:
            p.setBrush(QBrush(QColor(41, 128, 185, 45)))
            p.setPen(Qt.NoPen)
            p.drawPolygon(QPolygonF(s_pts[:-1]))

        for i in range(len(self.room.walls)):
            is_sel = (i == self.selected_wall_idx)
            color = QColor("#f1c40f") if is_sel else (QColor("#ecf0f1") if closed else QColor("#e74c3c"))
            th = pixel_thick + (4 if is_sel else 0)

            pen_wall = QPen(color, th, Qt.SolidLine, Qt.SquareCap, Qt.MiterJoin)
            p.setPen(pen_wall)
            p.drawLine(s_pts[i], s_pts[i + 1])

        p.setPen(QPen(QColor("#00cec9"), 1, Qt.DashLine))
        for i in range(len(self.room.walls)):
            p.drawLine(s_pts[i], s_pts[i + 1])

        if not closed and len(self.room.walls) >= 1:
            p.setPen(QPen(QColor("#e74c3c"), 2.5, Qt.DashLine))
            p.drawLine(s_pts[-1], s_pts[0])

        for i, q in enumerate(s_pts[:-1] if closed else s_pts):
            p.setBrush(QBrush(QColor("#0984e3") if i == 0 else QColor("#dfe6e9")))
            p.setPen(QPen(QColor("#2d3436"), 2))
            p.drawEllipse(q, 5, 5)
            p.setFont(QFont("Consolas", 8, QFont.Bold))
            p.setPen(QColor("#ffffff"))
            p.drawText(q + QPointF(8, -8), f"P{i}")

        if closed:
            cx = sum(q.x() for q in s_pts[:-1]) / (len(s_pts) - 1)
            cy = sum(q.y() for q in s_pts[:-1]) / (len(s_pts) - 1)
            p.setFont(QFont("Segoe UI", 12, QFont.Bold))
            p.setPen(QColor("#ffffff"))
            p.drawText(QRectF(cx - 100, cy - 25, 200, 50), Qt.AlignCenter,
                       f"{self.room.name}\n{self.room.area_m2():.2f} m² ({self.room.area_sqft():,.0f} ft²)")

    def _draw_diffusers(self, p):
        for d in self.room.diffusers:
            pt = self.to_screen((d.x_m, d.y_m))
            r_px = d.throw_m * self.zoom

            p.setPen(QPen(QColor(37, 99, 235, 120), 1.2, Qt.DashLine))
            p.setBrush(QBrush(QColor(37, 99, 235, 30)))
            p.drawEllipse(pt, r_px, r_px)

            face_width_m = d.face_width_m or d.neck_width_m
            face_height_m = d.face_height_m or d.neck_height_m
            if face_width_m and face_height_m:
                half_width_m = float(face_width_m) / 2.0
                half_height_m = float(face_height_m) / 2.0
                half_m = max(half_width_m, half_height_m)
                rectangular_half_extent = (half_width_m, half_height_m)
            else:
                half_m = self.face_half_extent_m or 0.30
                rectangular_half_extent = half_m
            is_3way = d.discharge_pattern == "3-way" and d.blank_side_deg is not None
            if d.family_id == "round_ccd_supply":
                drawn = draw_round_supply_symbol(
                    p, pt, self.zoom, half_m, self.show_symbol_arrows,
                    d.rotation_deg,
                )
            else:
                neck_half = None
                if (
                    d.neck_width_m and d.neck_height_m
                    and face_width_m and face_height_m
                    and (
                        not math.isclose(d.neck_width_m, face_width_m, abs_tol=1e-6)
                        or not math.isclose(d.neck_height_m, face_height_m, abs_tol=1e-6)
                    )
                ):
                    neck_half = (d.neck_width_m / 2.0, d.neck_height_m / 2.0)
                drawn = draw_supply_symbol(
                    p, pt, self.zoom, rectangular_half_extent,
                    d.blank_side_deg if is_3way else None,
                    self.show_symbol_arrows,
                    pattern=d.discharge_pattern,
                    direction_deg=d.direction_deg,
                    rotation_deg=d.rotation_deg,
                    neck_half_m=neck_half,
                )
            if not drawn:
                p.setPen(QPen(QColor("#ffffff"), 1.5))
                p.setBrush(QBrush(QColor("#f59e0b")))
                p.drawRect(QRectF(pt.x() - 8, pt.y() - 8, 16, 16))

            label = d.tag
            if is_3way:
                # Screen y grows downward, so world angles flip sign in y.
                ux = math.cos(math.radians(d.blank_side_deg))
                uy = -math.sin(math.radians(d.blank_side_deg))
                edge = max(4.0, half_m * self.zoom * 0.92)
                cx, cy = pt.x() + ux * edge, pt.y() + uy * edge
                p.setPen(QPen(QColor("#ef4444"), 4))
                bar_half = max(3.0, half_m * self.zoom * 0.18)
                p.drawLine(QPointF(cx - uy * bar_half, cy + ux * bar_half),
                           QPointF(cx + uy * bar_half, cy - ux * bar_half))
                label += " 3W"

            p.setFont(QFont("Consolas", 8, QFont.Bold))
            p.setPen(QColor("#ffffff"))
            p.drawText(pt + QPointF(12, 4), label)

    def _draw_returns(self, p):
        for ret in self.room.returns:
            pt = self.to_screen((ret.x_m, ret.y_m))
            ret_half_m = return_face_half_extent_m(ret.size_in) if ret.size_in > 0 else 0.30
            if not draw_return_symbol(
                    p, pt, self.zoom, ret_half_m, self.show_symbol_arrows):
                p.setPen(QPen(QColor("#ffffff"), 1.5))
                p.setBrush(QBrush(QColor("#10b981")))
                p.drawEllipse(pt, 8, 8)
            p.setFont(QFont("Consolas", 8, QFont.Bold))
            p.setPen(QColor("#a7f3d0"))
            p.drawText(pt + QPointF(12, 4), ret.tag)

    def _draw_dampers_and_indoor_units(self, p):
        for index, damper_item in enumerate(self.room.dampers):
            origin = self.to_screen((damper_item.x_m, damper_item.y_m))
            draw_damper_symbol(
                p, origin, self.zoom, damper_item.scale,
                damper_item.rotation_deg)
            if self.selected_component == ("damper", index):
                corners = [self.to_screen(point) for point in
                           self._component_corners("damper", damper_item)]
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor("#fbbf24"), 1.5, Qt.DashLine))
                p.drawPolygon(QPolygonF(corners))
        for index, unit in enumerate(self.room.indoor_units):
            origin = self.to_screen((unit.x_m, unit.y_m))
            # Reference drawing size for now; equipment selection will set this later.
            draw_indoor_unit_symbol(
                p, origin, self.zoom, unit.rotation_deg)
            if self.selected_component == ("indoor_unit", index):
                corners = [self.to_screen(point) for point in
                           self._component_corners("indoor_unit", unit)]
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor("#fbbf24"), 1.5, Qt.DashLine))
                p.drawPolygon(QPolygonF(corners))

    def _draw_drawing_overlay(self, p):
        if self.mode not in ("DRAW", "PICK_CLOSE"):
            return

        draw_qpts = [self.to_screen(q) for q in self.drawing_points]
        p.setPen(QPen(QColor("#00cec9"), 2.5, Qt.DashLine))
        for a, b in itertools.pairwise(draw_qpts):
            p.drawLine(a, b)

        cur_s = self.to_screen(self.cursor_world)
        if self.mode == "DRAW" and draw_qpts:
            p.setPen(QPen(QColor("#fdcb6e"), 2, Qt.DashLine))
            p.drawLine(draw_qpts[-1], cur_s)
        elif self.mode == "PICK_CLOSE":
            pts = self.room.points()
            if pts:
                p.setPen(QPen(QColor("#2ecc71"), 2.5, Qt.DashLine))
                p.drawLine(self.to_screen(pts[-1]), cur_s)

    def _draw_openings(self, p):
        pts = self.room.points()
        n = len(self.room.walls)
        if n < 2:
            return

        for op in self.room.openings:
            if op.wall_index >= n:
                continue
            p1, p2 = pts[op.wall_index], pts[op.wall_index + 1]
            dx, dy = p2[0] - p1[0], p2[1] - p1[1]
            ln = math.hypot(dx, dy)
            if ln < 0.1:
                continue
            ux, uy = dx / ln, dy / ln
            nx, ny = -uy, ux

            sw = (p1[0] + ux * op.offset, p1[1] + uy * op.offset)
            ew = (sw[0] + ux * op.width, sw[1] + uy * op.width)
            s_start, s_end = self.to_screen(sw), self.to_screen(ew)

            t_px = self.room.wall_thickness * self.zoom + 2
            p.setPen(QPen(QColor("#1e222a"), t_px, Qt.SolidLine, Qt.FlatCap))
            p.drawLine(s_start, s_end)

            if op.kind == "DOOR":
                p.setPen(QPen(QColor("#e67e22"), 2))
                swing_tip = self.to_screen((sw[0] + nx * op.width, sw[1] + ny * op.width))
                p.drawLine(s_start, swing_tip)

                arc_path = QPainterPath()
                arc_path.moveTo(swing_tip)
                arc_path.quadTo(
                    self.to_screen((sw[0] + (ux + nx) * op.width * 0.7, sw[1] + (uy + ny) * op.width * 0.7)),
                    s_end
                )
                p.setPen(QPen(QColor("#e67e22"), 1.5, Qt.DotLine))
                p.drawPath(arc_path)

            elif op.kind == "WINDOW":
                p.setPen(QPen(QColor("#3498db"), 1.5))
                off = 3
                p.drawLine(s_start + QPointF(nx * off, ny * off), s_end + QPointF(nx * off, ny * off))
                p.drawLine(s_start - QPointF(nx * off, ny * off), s_end - QPointF(nx * off, ny * off))
                p.setPen(QPen(QColor("#74b9ff"), 2))
                p.drawLine(s_start, s_end)

    def _draw_dimensions(self, p):
        pts = self.room.points()
        if len(pts) < 2 or not self.room.is_closed():
            return
        p.setFont(QFont("Consolas", 8, QFont.Bold))

        for i, w in enumerate(self.room.walls):
            p1, p2 = pts[i], pts[i + 1]
            dx, dy = p2[0] - p1[0], p2[1] - p1[1]
            ln = math.hypot(dx, dy)
            if ln < 0.2:
                continue
            nx, ny = -dy / ln, dx / ln
            dim_dist = 0.55

            dp1 = (p1[0] + nx * dim_dist, p1[1] + ny * dim_dist)
            dp2 = (p2[0] + nx * dim_dist, p2[1] + ny * dim_dist)
            sp1, sp2 = self.to_screen(dp1), self.to_screen(dp2)
            wp1, wp2 = self.to_screen(p1), self.to_screen(p2)

            p.setPen(QPen(QColor(255, 255, 255, 60), 1))
            p.drawLine(wp1, sp1)
            p.drawLine(wp2, sp2)

            is_sel = (i == self.selected_wall_idx)
            p.setPen(QPen(QColor("#f1c40f") if is_sel else QColor("#fab1a0"), 1.5 if is_sel else 1.2))
            p.drawLine(sp1, sp2)
            for tk in (sp1, sp2):
                p.drawLine(tk + QPointF(-4, 4), tk + QPointF(4, -4))

            mid = (sp1 + sp2) / 2
            box = QRectF(mid.x() - 40, mid.y() - 10, 80, 20)
            p.setBrush(QColor("#1e222a"))
            p.setPen(Qt.NoPen)
            p.drawRect(box)
            p.setPen(QColor("#f1c40f") if is_sel else QColor("#ffffff"))
            p.drawText(box, Qt.AlignCenter, f"{w.length:.2f} m")

    def _draw_osnap_markers(self, p):
        if self.active_osnap_target:
            tx, ty, kind, _idx = self.active_osnap_target
            s_pt = self.to_screen((tx, ty))
            p.setBrush(Qt.NoBrush)
            if kind == "END":
                p.setPen(QPen(QColor("#2ecc71"), 2.5))
                p.drawRect(QRectF(s_pt.x() - 6, s_pt.y() - 6, 12, 12))
            elif kind == "MID":
                p.setPen(QPen(QColor("#e67e22"), 2.5))
                p.drawPolygon(QPolygonF([
                    s_pt + QPointF(0, -7),
                    s_pt + QPointF(-7, 7),
                    s_pt + QPointF(7, 7)
                ]))

    def _draw_dynamic_input_hud(self, p):
        cx, cy = self.cursor_world
        s_cursor = self.to_screen((cx, cy))
        hud_box = QRectF(s_cursor.x() + 15, s_cursor.y() - 35, 185, 52)
        p.setBrush(QColor(15, 20, 26, 230))
        p.setPen(QPen(QColor("#f1c40f") if self.selected_wall_idx >= 0 else QColor("#00d2d3"), 1.5))
        p.drawRoundedRect(hud_box, 5, 5)

        p.setFont(QFont("Consolas", 8))
        p.setPen(QColor("#ffffff"))

        if self.mode == "PICK_CLOSE":
            p.setPen(QColor("#2ecc71"))
            p.drawText(hud_box.adjusted(6, 4, -4, -25), Qt.AlignLeft, "Click to pick the closing point")
            p.setPen(QColor("#bdc3c7"))
            p.drawText(hud_box.adjusted(6, 26, -4, -4), Qt.AlignLeft, "Press Esc to cancel")
        elif self.mode == "DRAW" and self.drawing_points:
            p0 = self.drawing_points[-1]
            dist = math.hypot(cx - p0[0], cy - p0[1])
            ang = math.degrees(math.atan2(cy - p0[1], cx - p0[0])) % 360
            if self.typed_buffer:
                p.setPen(QColor("#f1c40f"))
                p.drawText(hud_box.adjusted(6, 4, -4, -25), Qt.AlignLeft, f"Length: {self.typed_buffer} m")
                p.setPen(QColor("#bdc3c7"))
                p.drawText(hud_box.adjusted(6, 26, -4, -4), Qt.AlignLeft, "Press Enter to apply")
            else:
                p.drawText(hud_box.adjusted(6, 4, -4, -25), Qt.AlignLeft, f"L: {dist:.2f}m | ∠ {ang:.0f}°")
                p.setPen(QColor("#7f8c8d"))
                p.drawText(hud_box.adjusted(6, 26, -4, -4), Qt.AlignLeft, "Type the length directly")
        elif self.selected_wall_idx >= 0:
            w = self.room.walls[self.selected_wall_idx]
            p.setPen(QColor("#f1c40f"))
            p.drawText(hud_box.adjusted(6, 4, -4, -25), Qt.AlignLeft, f"Selected: W{self.selected_wall_idx + 1} ({w.length:.2f} m)")
            p.setPen(QColor("#e74c3c"))
            p.drawText(hud_box.adjusted(6, 26, -4, -4), Qt.AlignLeft, "Press Delete to remove")
        else:
            p.drawText(hud_box.adjusted(6, 4, -4, -25), Qt.AlignLeft, f"X: {cx:.2f}m | Y: {cy:.2f}m")
            p.setPen(QColor("#bdc3c7"))
            p.drawText(hud_box.adjusted(6, 26, -4, -4), Qt.AlignLeft, "Click a wall to select it")


class View3D(QWidget):
    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        if HAS_3D:
            self.plotter = QtInteractor(self)
            lay.addWidget(self.plotter.interactor)
            app = QApplication.instance()
            if app is not None:
                app.aboutToQuit.connect(self.close_plotter)
        else:
            self.plotter = None
            lbl = QLabel("To enable 3D, install:\n  pip install pyvista pyvistaqt")
            lbl.setAlignment(Qt.AlignCenter)
            lay.addWidget(lbl)

    def close_plotter(self):
        plotter = self.plotter
        if plotter is None:
            return
        self.plotter = None
        try:
            plotter.close()
        except RuntimeError:
            logging.getLogger(__name__).warning(
                "VTK plotter was already destroyed during widget teardown.")

    def closeEvent(self, event):
        self.close_plotter()
        super().closeEvent(event)

    def set_room(self, room):
        if not self.plotter:
            return
        self.plotter.clear()

        if room.validate():
            self.plotter.add_text("Close the polygon to display the 3D view", font_size=10, color="orange")
            return

        poly = room.polygon()
        n = len(poly)
        if n < 3:
            return

        pts3 = np.array([[x, y, 0.0] for x, y in poly])
        face = np.hstack([[n], np.arange(n)])
        floor = pv.PolyData(pts3, faces=face).triangulate()
        slab = floor.extrude((0, 0, -0.15), capping=True)
        self.plotter.add_mesh(slab, color="#bdc3c7", show_edges=True, edge_color="#7f8c8d")

        t = room.wall_thickness
        pts = room.points()

        for i, _wall in enumerate(room.walls):
            p1, p2 = pts[i], pts[i + 1]
            dx, dy = p2[0] - p1[0], p2[1] - p1[1]
            w_len = math.hypot(dx, dy)
            if w_len < 0.01:
                continue

            angle_deg = math.degrees(math.atan2(dy, dx))
            wall_openings = sorted(
                [op for op in room.openings if op.wall_index == i],
                key=lambda o: o.offset
            )

            segments = []
            cur_x = 0.0
            for op in wall_openings:
                op_start = max(0.0, min(op.offset, w_len))
                op_end = max(0.0, min(op.offset + op.width, w_len))

                if op_start > cur_x:
                    segments.append((cur_x, op_start, 0.0, room.height, "#ecf0f1", 0.9))

                if op.sill_height > 0:
                    segments.append((op_start, op_end, 0.0, op.sill_height, "#ecf0f1", 0.9))
                lintel_start = op.sill_height + op.height
                if lintel_start < room.height:
                    segments.append((op_start, op_end, lintel_start, room.height, "#ecf0f1", 0.9))

                if op.kind == "WINDOW":
                    segments.append((op_start, op_end, op.sill_height, lintel_start, "#74b9ff", 0.35))

                cur_x = op_end

            if cur_x < w_len:
                segments.append((cur_x, w_len, 0.0, room.height, "#ecf0f1", 0.9))

            for x_min, x_max, z_min, z_max, color, opacity in segments:
                if x_max <= x_min or z_max <= z_min:
                    continue
                box = pv.Box(bounds=[x_min, x_max, -t / 2, t / 2, z_min, z_max])
                box.rotate_z(angle_deg, inplace=True)
                box.translate((p1[0], p1[1], 0), inplace=True)
                self.plotter.add_mesh(
                    box, color=color, opacity=opacity,
                    show_edges=(opacity > 0.5), edge_color="#95a5a6"
                )

        for d in room.diffusers:
            diff_box = pv.Box(bounds=[d.x_m - 0.25, d.x_m + 0.25, d.y_m - 0.25, d.y_m + 0.25, room.height - 0.05, room.height])
            self.plotter.add_mesh(diff_box, color="#f59e0b", show_edges=True, edge_color="#b45309")
        for ret in room.returns:
            ret_box = pv.Box(bounds=[ret.x_m - 0.2, ret.x_m + 0.2, ret.y_m - 0.2, ret.y_m + 0.2, room.height - 0.05, room.height])
            self.plotter.add_mesh(ret_box, color="#10b981", show_edges=True, edge_color="#047857")

        self.plotter.show_grid(color="#b2bec3")
        self.plotter.show_axes()
        self.plotter.reset_camera()


class RoomDesignerDialog(QDialog):
    """Interactive Room Designer dialog for integration with the HVAC project."""
    def __init__(self, parent=None, room_data=None, system_cfm=0.0,
                 system_name="", n_target=None,
                 n_target_provider: Callable[[RoomLayout], object | None] | None = None,
                 return_spec_provider: Callable[[RoomLayout], object | None] | None = None,
                 max_area_per_diffuser_ft2: float = MAX_AREA_PER_DIFFUSER_FT2,
                 min_area_per_diffuser_ft2: float = MIN_AREA_PER_DIFFUSER_FT2):
        super().__init__(parent)
        self.setWindowTitle(f"Room Designer Pro - CAD / BIM Architecture [{system_name}]")
        self.resize(1340, 820)
        self.system_cfm = system_cfm
        self.system_name = system_name
        self.n_target = n_target
        self.n_target_provider = n_target_provider
        self.return_spec_provider = return_spec_provider
        self.max_area_per_diffuser_ft2 = float(max_area_per_diffuser_ft2)
        self.min_area_per_diffuser_ft2 = float(min_area_per_diffuser_ft2)
        self.active_throw_m = None
        self.active_throw_basis = "legacy_unverified"
        self.active_option_key = ""
        self.active_operating_point_signature = ""
        self.active_throw_calculation: dict[str, object] = {}
        self.face_half_extent_m = None
        self.active_spec = None
        self._adpi_result = None
        self._adpi_samples = ()
        self._adpi_source = ""
        self._adpi_control_temperature_c = None
        self._adpi_input_signature = None
        self._adpi_restore_warning = ""
        self._cfd_result_metadata = {}
        self.pattern_warnings: list[str] = []
        self.return_warnings: list[str] = []
        self.layout_validation_errors = list(
            room_data.get("layout_validation_errors", [])
            if isinstance(room_data, dict) else [])

        if room_data and isinstance(room_data, dict):
            self.room = Room.from_dict(room_data)
            self.layout_stale = self.room.layout_stale
        else:
            self.layout_validation_errors = []
            self.room = default_cad_room()
            self.layout_stale = False
            if system_name:
                self.room.name = system_name

        if self.n_target_provider is not None and self.room.geometry.is_valid:
            self._apply_diffuser_spec(self.n_target_provider(
                room_layout_from_cad(self.room.to_dict())))
            if hasattr(self, "plan"):
                self.plan.face_half_extent_m = self.face_half_extent_m

        if self.room.diffusers:
            if not self.room.geometry.is_valid:
                self.layout_validation_errors = [
                    "Saved diffuser layout cannot be verified because room "
                    "geometry is invalid: "
                    + "; ".join(self.room.geometry.validate())
                ]
            else:
                validation = validate_diffuser_layout(
                    self.room.geometry,
                    [(d.x_m, d.y_m) for d in self.room.diffusers],
                    wall_clearance_m=DEFAULT_WALL_CLEARANCE_M,
                    min_spacing_m=DEFAULT_MIN_SPACING_M,
                    face_half_extent_m=self.face_half_extent_m,
                )
                if not validation.valid:
                    self.layout_validation_errors = [validation.reason]
                elif validation.limitations:
                    self.layout_validation_errors.extend(validation.limitations)
            if self.layout_validation_errors:
                self.layout_stale = True
        if self.layout_stale:
            self.room.layout_validation_errors = list(
                self.layout_validation_errors)
        self._syncing = False
        self._3d_dirty = True
        self._last_geometry_signature = self._geometry_signature()
        self._restore_adpi_assessment(room_data)
        self._canvas_refresh_timer = QTimer(self)
        self._canvas_refresh_timer.setSingleShot(True)
        self._canvas_refresh_timer.setInterval(50)
        self._canvas_refresh_timer.timeout.connect(
            self._flush_canvas_refresh)
        self.build_ui()

    def _restore_adpi_assessment(self, room_data):
        if not isinstance(room_data, dict):
            return
        saved = room_data.get("air_distribution_assessment")
        if not isinstance(saved, dict):
            return
        saved_status = saved.get("adpi_status")
        if saved_status == "stale":
            self._adpi_restore_warning = (
                "Saved ADPI samples were stale for the previous design; "
                "re-import field data to calculate ADPI.")
            return
        if saved_status not in {"meets_target", "below_target"}:
            return
        cfd_metadata = saved.get("cfd_metadata") or {}
        cfd_inputs = cfd_metadata.get("input_conditions") or {}
        if cfd_inputs:
            saved_vertices = cfd_inputs.get("room_vertices")
            current_vertices = [list(point) for point in self.room.geometry.vertices]
            saved_height = cfd_inputs.get("room_height_m")
            if (saved_vertices != current_vertices or saved_height is None
                    or not math.isclose(float(saved_height), self.room.height,
                                        rel_tol=0.0, abs_tol=1e-6)):
                self._adpi_restore_warning = (
                    "Saved OpenFOAM field belongs to a different room geometry; "
                    "re-run CFD before using its ADPI result.")
                return
            current_inlets = {item.tag: item for item in self.room.diffusers}
            current_returns = {item.tag: item for item in self.room.returns}
            saved_inlets = cfd_inputs.get("inlets", [])
            saved_returns = cfd_inputs.get("returns", [])
            if ({record.get("diffuser_id") for record in saved_inlets} != set(current_inlets)
                    or {record.get("return_id") for record in saved_returns} != set(current_returns)):
                self._adpi_restore_warning = (
                    "Saved OpenFOAM field belongs to a different diffuser / return count; "
                    "re-run CFD before using its ADPI result.")
                return
            for record in saved_inlets:
                placement = current_inlets.get(record.get("diffuser_id"))
                if (placement is None
                        or not math.isclose(placement.x_m, float(record["x_m"]), rel_tol=0.0, abs_tol=1e-6)
                        or not math.isclose(placement.y_m, float(record["y_m"]), rel_tol=0.0, abs_tol=1e-6)):
                    self._adpi_restore_warning = (
                        "Saved OpenFOAM field belongs to a different diffuser layout; "
                        "re-run CFD before using its ADPI result.")
                    return
            for record in saved_returns:
                placement = current_returns.get(record.get("return_id"))
                if (placement is None
                        or not math.isclose(placement.x_m, float(record["x_m"]), rel_tol=0.0, abs_tol=1e-6)
                        or not math.isclose(placement.y_m, float(record["y_m"]), rel_tol=0.0, abs_tol=1e-6)):
                    self._adpi_restore_warning = (
                        "Saved OpenFOAM field belongs to a different return layout; "
                        "re-run CFD before using its ADPI result.")
                    return
        records = saved.get("adpi_samples")
        if not isinstance(records, list) or not records:
            self._adpi_restore_warning = (
                "Saved ADPI result has no sample records; re-import the field CSV.")
            return
        try:
            samples = tuple(OccupiedZonePoint(**record) for record in records)
            for point in samples:
                if not self.room.geometry.contains_point(point.x_m, point.y_m):
                    raise ADPIError(
                        f"saved ADPI point {point.point_id} is outside the room footprint")
                if not 0.0 <= float(point.z_m) <= self.room.height:
                    raise ADPIError(
                        f"saved ADPI point {point.point_id} is outside the room height")
            control_temperature = float(saved["adpi_control_temperature_c"])
            application = saved["adpi_application"]
            result = calculate_adpi(
                samples,
                control_temperature_c=control_temperature,
                application=application,
            )
        except (ADPIError, KeyError, TypeError, ValueError) as exc:
            self._adpi_restore_warning = (
                "Saved ADPI samples could not be restored safely; "
                f"re-import the field CSV. Details: {exc}")
            return

        self._adpi_samples = samples
        self._adpi_result = result
        self._adpi_source = str(saved.get("adpi_source") or "saved field samples")
        self._cfd_result_metadata = dict(saved.get("cfd_metadata") or {})
        self._adpi_control_temperature_c = control_temperature
        self._adpi_input_signature = self._air_distribution_input_signature()
        self._adpi_restore_warning = ""

    def done(self, result):
        self._canvas_refresh_timer.stop()
        view3d = getattr(self, "view3d", None)
        if view3d is not None:
            view3d.close_plotter()
        super().done(result)

    def closeEvent(self, event):
        self._canvas_refresh_timer.stop()
        view3d = getattr(self, "view3d", None)
        if view3d is not None:
            view3d.close_plotter()
        super().closeEvent(event)

    def _apply_diffuser_spec(self, spec):
        if spec is None:
            self.active_spec = None
            self.active_throw_m = None
            self.active_family_id = "square_scd1_scd2_supply"
            self.active_throw_basis = "legacy_unverified"
            self.active_option_key = ""
            self.active_operating_point_signature = ""
            self.active_throw_calculation = {}
            self.face_half_extent_m = None
            self.room.air_distribution_screening = {}
            self.room.engineering_status = "PRELIMINARY"
            if hasattr(self, "plan"):
                self.plan.active_throw_m = None
                self.plan.active_family_id = "square_scd1_scd2_supply"
                self.plan.active_discharge_pattern = "4-way"
                self.plan.active_throw_target_velocity_fpm = 50.0
                self.plan.active_face_width_m = None
                self.plan.active_face_height_m = None
                self.plan.active_neck_width_m = None
                self.plan.active_neck_height_m = None
                self.plan.active_dimensions_basis = "nominal_size_proxy"
                self.plan.active_throw_base_t50_ft = None
                self.plan.active_throw_direction_factor_ranges = {}
                self.plan.active_throw_basis = "legacy_unverified"
                self.plan.active_option_key = ""
                self.plan.active_operating_point_signature = ""
                self.plan.face_half_extent_m = None
            return
        if not (hasattr(spec, "throw_t50_ft") and hasattr(spec, "size_label")
                and hasattr(spec, "kind") and hasattr(spec, "cfm_per_unit")
                and hasattr(spec, "qty") and hasattr(spec, "model")):
            logging.getLogger(__name__).warning(
                "Ignoring diffuser specification with unexpected type: %s",
                type(spec).__name__)
            self.active_spec = None
            self.active_throw_m = None
            self.active_family_id = "square_scd1_scd2_supply"
            self.active_throw_basis = "legacy_unverified"
            self.active_option_key = ""
            self.active_operating_point_signature = ""
            self.active_throw_calculation = {}
            self.face_half_extent_m = None
            self.room.air_distribution_screening = {}
            self.room.engineering_status = "PRELIMINARY"
            if hasattr(self, "plan"):
                self.plan.active_throw_m = None
                self.plan.active_family_id = "square_scd1_scd2_supply"
                self.plan.active_discharge_pattern = "4-way"
                self.plan.active_throw_target_velocity_fpm = 50.0
                self.plan.active_throw_base_t50_ft = None
                self.plan.active_throw_direction_factor_ranges = {}
                self.plan.active_throw_basis = "legacy_unverified"
                self.plan.active_option_key = ""
                self.plan.active_operating_point_signature = ""
                self.plan.face_half_extent_m = None
            return

        from room_designer_engineering import resolve_room_designer_throw

        decision = resolve_room_designer_throw(
            spec, mounting_height_m=float(self.room.height))
        self.active_spec = spec
        family_text = " ".join(
            str(getattr(spec, name, "") or "")
            for name in ("family_id", "family", "model_id", "model", "kind")
        ).strip().lower()
        if "round_ccd" in family_text or (
            "round" in family_text and "return" not in family_text
        ) or ("ccd" in family_text and "square" not in family_text):
            self.active_family_id = "round_ccd_supply"
        elif "square_scd3" in family_text or "3scd" in family_text:
            self.active_family_id = "square_scd3"
        elif "square_scd1_scd2_return" in family_text:
            self.active_family_id = "square_scd1_scd2_return"
        elif "4scd" in family_text or "square_scd4" in family_text:
            self.active_family_id = "4scd"
        else:
            self.active_family_id = "square_scd1_scd2_supply"
        self.active_throw_m = decision.throw_m
        self.active_throw_calculation = {
            "status": decision.status,
            "throw_m": decision.throw_m,
            "warnings": list(decision.warnings),
            **dict(decision.metadata),
        }
        from diffuser_calculator import option_key
        self.active_option_key = option_key(spec)
        self.active_throw_basis = str(
            decision.metadata.get("method") or decision.status
        )
        if self.active_throw_m is not None:
            base_throw_ft = getattr(spec, "base_throw_t50_ft", None)
            base_throw_m = (
                float(base_throw_ft) * 0.3048
                if self.active_family_id == "square_scd1_scd2_supply"
                and base_throw_ft is not None
                else float(self.active_throw_m)
            )
            target_velocity_fpm = float(
                decision.metadata.get("target_velocity_fpm", 50.0)
            )
            self.active_operating_point_signature = (
                f"{self.active_option_key}|CFM={float(spec.cfm_per_unit):.6f}"
                f"|BASE_THROW={base_throw_m:.6f}"
                f"|TARGET_VELOCITY_FPM={target_velocity_fpm:.6f}"
                f"|FAMILY={self.active_family_id}"
                f"|BASIS={self.active_throw_basis}"
                f"|HEIGHT={float(self.room.height):.6f}"
            )
        else:
            self.active_operating_point_signature = ""
        for placement in self.room.diffusers:
            if (
                placement.diffuser_option_key != self.active_option_key
                or placement.diffuser_operating_point_signature
                != self.active_operating_point_signature
                or placement.canonical_room_id != self.room.canonical_room_id
                or placement.geometry_revision != self.room.geometry_revision
            ):
                placement.stale = True
                placement.stale_reason = (
                    "Selected diffuser identity or operating point changed; "
                    "re-run supply placement."
                )
        if any(placement.stale for placement in self.room.diffusers):
            self.room.layout_stale = True
            if hasattr(self, "layout_stale"):
                self.layout_stale = True
        self.room.air_distribution_screening = dict(self.active_throw_calculation)
        self.room.engineering_status = "PRELIMINARY"
        from diffuser_calculator import diffuser_nominal_dimensions_m
        self.face_half_extent_m = diffuser_face_half_extent_m(spec)
        try:
            nominal_width_m, nominal_height_m = diffuser_nominal_dimensions_m(spec)
        except (TypeError, ValueError):
            nominal_width_m = nominal_height_m = None
        supplied_face_width = getattr(spec, "face_width_m", None)
        supplied_face_height = getattr(spec, "face_height_m", None)
        face_dimensions_verified = (
            getattr(spec, "face_dimensions_verified", False) is True
            and supplied_face_width is not None
            and supplied_face_height is not None
        )
        active_face_width = (
            float(supplied_face_width) if face_dimensions_verified else nominal_width_m
        )
        active_face_height = (
            float(supplied_face_height) if face_dimensions_verified else nominal_height_m
        )
        active_neck_width = getattr(spec, "neck_width_m", None) or nominal_width_m
        active_neck_height = getattr(spec, "neck_height_m", None) or nominal_height_m
        dimensions_basis = (
            "manufacturer_face_dimensions"
            if face_dimensions_verified else "nominal_size_proxy"
        )
        source_evidence = dict(getattr(spec, "source", {}) or {})
        selection_approved = (
            source_evidence.get("approval_status") == "ENGINEERING_APPROVED"
            or (
                getattr(spec, "automatic_selection_approved", False) is True
                and getattr(spec, "family_engine_approved", False) is True
            )
        )
        self.room.engineering_status = (
            "VERIFIED"
            if decision.status == "manufacturer_verified"
            and face_dimensions_verified and selection_approved
            else "PRELIMINARY"
        )
        if hasattr(self, "plan"):
            self.plan.active_face_width_m = active_face_width
            self.plan.active_face_height_m = active_face_height
            self.plan.active_neck_width_m = active_neck_width
            self.plan.active_neck_height_m = active_neck_height
            self.plan.active_dimensions_basis = dimensions_basis
            self.plan.active_throw_m = self.active_throw_m
            self.plan.active_family_id = self.active_family_id
            self.plan.active_discharge_pattern = str(
                getattr(spec, "discharge_pattern", "4-way") or "4-way"
            )
            self.plan.active_throw_target_velocity_fpm = float(
                decision.metadata.get("target_velocity_fpm", 50.0)
            )
            self.plan.active_throw_base_t50_ft = getattr(spec, "base_throw_t50_ft", None)
            self.plan.active_throw_direction_factor_ranges = dict(
                getattr(spec, "throw_direction_factor_ranges", {}) or {}
            )
            self.plan.active_throw_basis = self.active_throw_basis
            self.plan.active_option_key = self.active_option_key
            self.plan.active_operating_point_signature = (
                self.active_operating_point_signature
            )
            self.plan.face_half_extent_m = self.face_half_extent_m

    def _geometry_signature(self):
        geometry = self.room.geometry
        return geometry.vertices, geometry.height_m

    def _mark_canonical_placements_stale(self, reason):
        if not self.room.canonical_room_id:
            return
        for placement in (*self.room.diffusers, *self.room.returns):
            if placement.canonical_room_id in (None, self.room.canonical_room_id):
                placement.canonical_room_id = self.room.canonical_room_id
                placement.stale = True
                placement.stale_reason = str(reason)

    def _invalidate_layout_if_geometry_changed(self):
        signature = self._geometry_signature()
        if signature != self._last_geometry_signature:
            self.plan._revalidate_room_layout()
            self.layout_stale = self.room.layout_stale
            self.layout_validation_errors = list(
                self.room.layout_validation_errors)
            if self.room.canonical_room_id:
                self.room.geometry_revision = int(
                    self.room.geometry_revision or 0) + 1
                self._mark_canonical_placements_stale(
                    f"Canonical room geometry changed to revision {self.room.geometry_revision}.")
            self._last_geometry_signature = signature

    def build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        tb = QToolBar("Drafting Tools")
        self.btn_draw = QPushButton("✏️ Draw Wall")
        self.btn_select = QPushButton("✋ Select / Edit")
        self.btn_select.setToolTip(
            "Select a diffuser, then press 1/2/3/4 to change its discharge pattern; "
            "press R to rotate it 90°. Right-click deletes the selected diffuser."
        )
        self.btn_pick_close = QPushButton("🔒 Close to Point")
        self.btn_del_wall = QPushButton("🗑️ Delete Wall (Del)")
        self.btn_door = QPushButton("🚪 Place Door")
        self.btn_window = QPushButton("🪟 Place Window")
        self.btn_damper = QPushButton("Place Damper")
        self.btn_indoor_unit = QPushButton("Place Indoor Unit")
        component_help = (
            "Click to place the component center; select and drag to move, "
            "press R to rotate 90°, Delete or right-click to remove.")
        self.btn_damper.setToolTip(component_help)
        self.btn_indoor_unit.setToolTip(component_help)
        self.btn_auto_dist = QPushButton("🎯 Auto-Space (Balanced Distribution)")
        self.btn_fit = QPushButton("🔍 Fit View")
        self.btn_clear = QPushButton("🗑️ Clear")
        self.btn_export_dxf = QPushButton("Export Room DXF")
        icons.set_button(self.btn_indoor_unit, "rooftop_unit", role="default")
        icons.set_button(self.btn_auto_dist, "diffuser", role="accent")
        icons.set_button(self.btn_export_dxf, "export", role="accent")

        self.chk_osnap = QCheckBox("OSNAP")
        self.chk_osnap.setChecked(True)
        self.chk_ortho = QCheckBox("Ortho/45°")
        self.chk_ortho.setChecked(True)

        tb.addWidget(self.btn_draw)
        tb.addWidget(self.btn_select)
        tb.addWidget(self.btn_pick_close)
        tb.addWidget(self.btn_del_wall)
        tb.addSeparator()
        tb.addWidget(self.btn_door)
        tb.addWidget(self.btn_window)
        tb.addWidget(self.btn_damper)
        tb.addWidget(self.btn_indoor_unit)
        tb.addSeparator()
        tb.addWidget(self.btn_auto_dist)
        tb.addWidget(self.btn_fit)
        tb.addWidget(self.btn_clear)
        tb.addWidget(self.btn_export_dxf)
        tb.addSeparator()
        tb.addWidget(self.chk_osnap)
        tb.addWidget(self.chk_ortho)
        root.addWidget(tb)

        self.btn_draw.clicked.connect(self.start_draw_mode)
        self.btn_select.clicked.connect(self.set_select_mode)
        self.btn_pick_close.clicked.connect(self.start_pick_close_mode)
        self.btn_del_wall.clicked.connect(self.action_delete_selected_wall)
        self.btn_door.clicked.connect(self.set_door_mode)
        self.btn_window.clicked.connect(self.set_window_mode)
        self.btn_damper.clicked.connect(self.set_damper_mode)
        self.btn_indoor_unit.clicked.connect(self.set_indoor_unit_mode)
        self.btn_auto_dist.clicked.connect(self.auto_distribute_diffusers)
        self.btn_fit.clicked.connect(lambda: self.plan.zoom_extents())
        self.btn_clear.clicked.connect(self.action_clear)
        self.btn_export_dxf.clicked.connect(self.export_room_dxf)
        self.chk_osnap.toggled.connect(lambda v: setattr(self.plan, 'osnap_active', v))
        self.chk_ortho.toggled.connect(lambda v: setattr(self.plan, 'ortho_snap', v))

        splitter = QSplitter(Qt.Horizontal)

        left_widget = QWidget()
        ll = QVBoxLayout(left_widget)

        form = QFormLayout()
        self.name_edit = QLineEdit(self.room.name)
        self.height_spin = QDoubleSpinBox()
        self.height_spin.setRange(1.0, 20.0)
        self.height_spin.setSingleStep(0.1)
        self.height_spin.setValue(self.room.height)
        self.height_spin.setSuffix(" m")

        self.thick_spin = QDoubleSpinBox()
        self.thick_spin.setRange(0.05, 1.0)
        self.thick_spin.setSingleStep(0.05)
        self.thick_spin.setValue(self.room.wall_thickness)
        self.thick_spin.setSuffix(" m")

        form.addRow("Room Name:", self.name_edit)
        form.addRow("Ceiling Height:", self.height_spin)
        form.addRow("Wall Thickness:", self.thick_spin)
        ll.addLayout(form)

        ll.addWidget(QLabel("<b>Wall Table (edit a wall or select one to delete):</b>"))
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Length (m)", "Direction (°)"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self.on_table_row_selected)
        ll.addWidget(self.table)

        btn_row = QHBoxLayout()
        b_add_w = QPushButton("+ Add Wall")
        self.btn_del_selected = QPushButton("🗑️ Delete Selected")
        b_add_w.clicked.connect(self.add_manual_wall)
        self.btn_del_selected.clicked.connect(self.action_delete_selected_wall)
        btn_row.addWidget(b_add_w)
        btn_row.addWidget(self.btn_del_selected)
        ll.addLayout(btn_row)

        air_box = QGroupBox("Air Distribution Assessment")
        air_layout = QVBoxLayout(air_box)
        self.btn_import_adpi = QPushButton("Import Occupied-Zone Field CSV")
        self.btn_import_adpi.setToolTip(
            "Import measured or validated CFD samples with columns: "
            "point_id, x_m, y_m, z_m, local_temperature_c, "
            "local_velocity_m_s, occupied_zone."
        )
        air_layout.addWidget(self.btn_import_adpi)
        self.btn_import_adpi.clicked.connect(self._import_adpi_samples_csv)
        self.btn_run_openfoam = QPushButton("Generate Room Mesh & Run OpenFOAM CFD")
        self.btn_run_openfoam.setToolTip("Configure diffuser inlets and return outlets, generate a 3-D room mesh, run thermal CFD, and import velocity/temperature fields.")
        air_layout.addWidget(self.btn_run_openfoam)
        self.btn_run_openfoam.clicked.connect(self._run_openfoam_cfd)
        self.btn_view_cfd_fields = QPushButton("View CFD Velocity / Temperature Samples")
        self.btn_view_cfd_fields.setEnabled(bool(self._adpi_samples))
        self.btn_view_cfd_fields.clicked.connect(self._show_cfd_field_viewer)
        air_layout.addWidget(self.btn_view_cfd_fields)
        self.lbl_air_distribution = QLabel()
        self.lbl_air_distribution.setWordWrap(True)
        self.lbl_air_distribution.setTextInteractionFlags(
            Qt.TextSelectableByMouse)
        air_layout.addWidget(self.lbl_air_distribution)
        ll.addWidget(air_box)

        res_box = QGroupBox("Room & HVAC Metrics")
        res_l = QVBoxLayout(res_box)
        self.lbl_stats = QLabel()
        self.lbl_stats.setWordWrap(True)
        res_l.addWidget(self.lbl_stats)
        ll.addWidget(res_box)

        self.lbl_warn = QLabel()
        self.lbl_warn.setWordWrap(True)
        self.lbl_warn.setStyleSheet("color:#e74c3c; font-weight:bold;")
        ll.addWidget(self.lbl_warn)

        self.btn_apply = QPushButton("Save Preliminary Draft")
        icons.set_button(self.btn_apply, "apply", role="on_primary")
        self.btn_apply.setStyleSheet("background-color: #059669; color: white; font-weight: bold; padding: 10px; font-size: 13px;")
        self.btn_apply.clicked.connect(self.accept)
        ll.addWidget(self.btn_apply)

        right_container = QWidget()
        right_layout = QVBoxLayout(right_container)
        right_layout.setContentsMargins(0, 0, 0, 0)

        self.plan = PlanView(on_change_callback=self.on_canvas_modified)
        self.plan.active_throw_m = self.active_throw_m
        self.plan.active_throw_basis = self.active_throw_basis
        self.plan.active_option_key = self.active_option_key
        self.plan.active_operating_point_signature = (
            self.active_operating_point_signature
        )
        self.plan.face_half_extent_m = self.face_half_extent_m
        self.plan.min_spacing_m = DEFAULT_MIN_SPACING_M
        self.plan.polygon_drawn.connect(self.on_free_polygon_finished)
        self.plan.cursor_info_changed.connect(self.on_cursor_info_update)
        self.plan.wall_selected.connect(self.on_wall_selected_from_canvas)
        self.plan.wall_double_clicked.connect(self.prompt_edit_wall_length)
        self.view3d = View3D()

        self.tabs = QTabWidget()
        self.tabs.addTab(self.plan, "📐 2D Floor Plan & Diffusers")
        self.tabs.addTab(self.view3d, "🧊 3D Solid Model")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        right_layout.addWidget(self.tabs)

        cmd_bar = QWidget()
        cmd_bar.setStyleSheet("background-color: #1a1e24; border-top: 1px solid #2d3436; padding: 4px;")
        cmd_layout = QHBoxLayout(cmd_bar)
        cmd_layout.setContentsMargins(6, 2, 6, 2)

        self.lbl_cmd_info = QLabel("Click a wall to select and delete it, or draw and enter a length:")
        self.lbl_cmd_info.setStyleSheet("color: #00cec9; font-weight: bold;")
        self.cmd_length_input = QDoubleSpinBox()
        self.cmd_length_input.setRange(0.05, 50.0)
        self.cmd_length_input.setDecimals(2)
        self.cmd_length_input.setValue(4.0)
        self.cmd_length_input.setSuffix(" m")

        btn_cmd_apply = QPushButton("➕ Add Wall (Enter)")
        btn_cmd_apply.clicked.connect(self.apply_cmd_length)
        btn_cmd_close = QPushButton("🔒 Pick Closing Point (C)")
        btn_cmd_close.clicked.connect(self.start_pick_close_mode)

        cmd_layout.addWidget(self.lbl_cmd_info)
        cmd_layout.addWidget(QLabel("Length:"))
        cmd_layout.addWidget(self.cmd_length_input)
        cmd_layout.addWidget(btn_cmd_apply)
        cmd_layout.addWidget(btn_cmd_close)
        right_layout.addWidget(cmd_bar)

        splitter.addWidget(left_widget)
        splitter.addWidget(right_container)
        splitter.setSizes([380, 960])
        root.addWidget(splitter)

        self.table.itemChanged.connect(self.on_table_modified)
        self.height_spin.valueChanged.connect(self.on_meta_changed)
        self.thick_spin.valueChanged.connect(self.on_meta_changed)
        self.name_edit.textChanged.connect(self.on_meta_changed)

        self.update_ui_from_room()

    TAB_2D, TAB_3D = 0, 1

    def _on_tab_changed(self, index):
        if index == self.TAB_3D:
            if self._3d_dirty:
                self._3d_dirty = False
                self.view3d.set_room(self.room)
        elif index == self.TAB_2D:
            # Keys (Delete, Esc, C, typed wall lengths) go to the canvas.
            self.plan.setFocus()

    def _update_3d(self):
        """Rebuild the 3D model only while its tab is visible; otherwise
        remember that it is stale and rebuild when the tab is opened."""
        tabs = getattr(self, "tabs", None)
        if tabs is not None and tabs.currentIndex() != self.TAB_3D:
            self._3d_dirty = True
            return
        self._3d_dirty = False
        self.view3d.set_room(self.room)

    def auto_distribute_diffusers(self):
        """Place diffusers evenly near the room center and clear of the walls."""
        validation_errors = self.room.validate()
        if validation_errors:
            QMessageBox.warning(
                self, "Invalid room geometry", "\n".join(validation_errors))
            return
        self._invalidate_layout_if_geometry_changed()

        if self.active_spec is None and self.n_target_provider is not None:
            try:
                spec = self.n_target_provider(
                    room_layout_from_cad(self.room.to_dict()))
            except (TypeError, ValueError, RuntimeError) as exc:
                QMessageBox.warning(
                    self, "Diffuser selection failed",
                    f"The selected diffuser could not be revalidated: {exc}")
                return
            self._apply_diffuser_spec(spec)
            self.plan.face_half_extent_m = self.face_half_extent_m

        if self.active_spec is None or self.active_throw_m is None:
            QMessageBox.warning(
                self, "Diffuser selection required",
                "Auto Distribution requires a valid diffuser candidate and a "
                "documented manufacturer T50 or supported ASHRAE Zone 3 "
                "50 fpm estimate. Area-based diffuser counts are not an "
                "engineering substitute. Select a supported diffuser first.")
            return

        selected_quantity = getattr(self.active_spec, "qty", None)
        if (isinstance(selected_quantity, bool)
                or not isinstance(selected_quantity, int)
                or selected_quantity < 1):
            QMessageBox.warning(
                self, "Invalid diffuser quantity",
                "The selected diffuser candidate does not contain a valid "
                "positive quantity. Re-run Diffuser Selection.")
            return
        if self.n_target is not None and int(self.n_target) != selected_quantity:
            QMessageBox.warning(
                self, "Selection quantity changed",
                "The requested layout quantity differs from the selected "
                "diffuser candidate. Re-run Diffuser Selection instead of "
                "silently changing the selected candidate.")
            return
        n_target = selected_quantity
        active_throw = float(self.active_throw_m)
        placement = place_diffusers_in_geometry(
            self.room.geometry, n_target, min_wall_clearance_m=0.30,
            min_spacing_m=0.60, throw_t50_m=active_throw,
            face_half_extent_m=self.face_half_extent_m or 0.0)
        if not placement.success:
            if not self.room.diffusers:
                self.layout_stale = True
            QMessageBox.warning(
                self, "Diffuser placement",
                f"Could not place {n_target} diffusers inside the room "
                "polygon with 0.30 m wall clearance and 0.60 m spacing.\n"
                + "\n".join(placement.errors))
            return
        self.room.diffusers = [
            DiffuserPlacement(
                f"D{i + 1}", x, y, active_throw,
                throw_basis=self.active_throw_basis,
                diffuser_option_key=self.active_option_key,
                diffuser_operating_point_signature=(
                    self.active_operating_point_signature
                ),
                canonical_room_id=self.room.canonical_room_id,
                geometry_revision=self.room.geometry_revision)
            for i, (x, y) in enumerate(placement.positions_m)
        ]
        self._place_returns()
        self._refresh_diffuser_patterns()
        self.layout_validation_errors = []
        self.layout_stale = bool(self.return_warnings)
        self.room.layout_stale = self.layout_stale
        self.room.layout_validation_errors = list(self.layout_validation_errors)
        self.room.engineering_status = "PRELIMINARY"
        self.on_canvas_modified()
        self.plan.update()

    def _area_based_diffuser_count(self) -> int:
        area_ft2 = m2_to_ft2(self.room.area_m2())
        needed = math.ceil(area_ft2 / self.max_area_per_diffuser_ft2 - 1e-9)
        density_cap = math.floor(area_ft2 / self.min_area_per_diffuser_ft2)
        return max(1, min(needed, density_cap, 24))

    def _place_returns(self):
        previous_returns = list(self.room.returns)
        self.return_warnings = []

        def preserve_previous_as_stale(reason):
            self.room.returns = previous_returns
            for placement in self.room.returns:
                placement.stale = True
                placement.stale_reason = str(reason)
            self.return_warnings = [str(reason)]

        if self.return_spec_provider is None:
            if previous_returns:
                preserve_previous_as_stale(
                    "No return diffuser selection provider is available; "
                    "the previous return layout is retained as STALE.")
            return
        try:
            spec = self.return_spec_provider(
                room_layout_from_cad(self.room.to_dict()))
        except (TypeError, ValueError, RuntimeError) as exc:
            preserve_previous_as_stale(
                f"Return diffuser specification could not be recalculated: {exc}")
            return
        if spec is None:
            if previous_returns:
                preserve_previous_as_stale(
                    "No current return diffuser specification is available; "
                    "the previous return layout is retained as STALE.")
            return
        quantity = getattr(spec, "quantity", None)
        size_in = getattr(spec, "size_in", None)
        if (isinstance(quantity, bool) or not isinstance(quantity, int)
                or quantity < 1 or isinstance(size_in, bool)
                or not isinstance(size_in, int) or size_in <= 0):
            preserve_previous_as_stale(
                "Return diffuser specification is incomplete; the previous "
                "return layout was retained as STALE.")
            return
        if self.active_throw_m is None:
            preserve_previous_as_stale(
                "Return placement requires a valid supply throw estimate; "
                "the previous return layout was retained as STALE.")
            return

        result = place_return_diffusers(
            self.room.geometry, quantity,
            [(d.x_m, d.y_m) for d in self.room.diffusers],
            min_wall_clearance_m=DEFAULT_WALL_CLEARANCE_M,
            min_spacing_m=DEFAULT_MIN_SPACING_M,
            face_half_extent_m=return_face_half_extent_m(size_in),
            supply_throw_t50_m=self.active_throw_m)
        if not result.success:
            preserve_previous_as_stale(
                "Return diffuser re-placement failed: " + "; ".join(result.errors))
            return
        self.room.returns = [
            ReturnPlacement(
                f"R{i + 1}", x, y, size_in,
                airflow_cfm=float(getattr(spec, "cfm_each", 0.0) or 0.0),
                canonical_room_id=self.room.canonical_room_id,
                geometry_revision=self.room.geometry_revision,
            )
            for i, (x, y) in enumerate(result.positions_m)
        ]
        self.return_warnings = list(result.warnings)

    def _return_layout_validation_errors(self) -> list[str]:
        """Validate saved returns against the current return selection and room."""
        errors: list[str] = []
        if self.return_spec_provider is None:
            if self.room.returns:
                errors.append(
                    "Return diffusers exist but no current return-selection provider is available."
                )
        else:
            try:
                spec = self.return_spec_provider(
                    room_layout_from_cad(self.room.to_dict()))
            except (TypeError, ValueError, RuntimeError) as exc:
                errors.append(f"Current return selection could not be validated: {exc}")
                spec = None
            if spec is None:
                if self.room.returns:
                    errors.append(
                        "The saved return layout has no current return specification."
                    )
            else:
                raw_quantity = getattr(spec, "quantity", None)
                raw_size_in = getattr(spec, "size_in", None)
                raw_cfm_each = getattr(spec, "cfm_each", None)
                try:
                    if isinstance(raw_quantity, bool) or isinstance(raw_size_in, bool):
                        raise ValueError("Boolean return size or quantity is invalid.")
                    quantity = int(raw_quantity)
                    size_in = int(raw_size_in)
                    cfm_each = float(raw_cfm_each)
                except (TypeError, ValueError, OverflowError):
                    quantity, size_in, cfm_each = -1, -1, float("nan")
                if (
                    quantity < 0
                    or size_in < 0
                    or not math.isfinite(cfm_each)
                    or (quantity > 0 and (size_in <= 0 or cfm_each <= 0))
                ):
                    errors.append("The current return diffuser specification is invalid.")
                elif len(self.room.returns) != quantity:
                    errors.append(
                        f"Return quantity mismatch: {quantity} required, "
                        f"{len(self.room.returns)} currently placed."
                    )
                for placement in self.room.returns:
                    if placement.stale:
                        errors.append(
                            f"Return {placement.tag} is STALE: "
                            f"{placement.stale_reason or 'revalidation required'}"
                        )
                    if placement.geometry_revision != self.room.geometry_revision:
                        errors.append(
                            f"Return {placement.tag} belongs to an older room geometry revision."
                        )
                    if placement.canonical_room_id != self.room.canonical_room_id:
                        errors.append(
                            f"Return {placement.tag} belongs to a different canonical room."
                        )
                    if placement.size_in != size_in:
                        errors.append(
                            f"Return {placement.tag} size does not match the current selection."
                        )
                    tolerance = max(0.5, abs(cfm_each) * 0.01)
                    if abs(float(placement.airflow_cfm) - cfm_each) > tolerance:
                        errors.append(
                            f"Return {placement.tag} airflow does not match the current selection."
                        )
        if hasattr(self, "plan"):
            errors.extend(self.plan.validate_return_positions())
            if self.room.diffusers:
                supply_validation = self.plan.validate_diffuser_positions(
                    [(diffuser.x_m, diffuser.y_m)
                     for diffuser in self.room.diffusers]
                )
                if not supply_validation.valid:
                    errors.append(supply_validation.reason)
        return list(dict.fromkeys(errors))

    def _refresh_diffuser_patterns(self):
        self.pattern_warnings = []
        spec = self.active_spec
        if (spec is None or not self.room.diffusers
                or not self.room.geometry.is_valid):
            return
        orientations = orient_supply_diffusers(
            self.room.geometry,
            [(d.x_m, d.y_m) for d in self.room.diffusers], spec)
        for index, (diffuser, orient) in enumerate(zip(
                self.room.diffusers, orientations, strict=True)):
            diffuser.pattern = orient.pattern
            diffuser.discharge_pattern = orient.pattern
            diffuser.blank_side_deg = orient.blank_side_deg
            self.pattern_warnings.extend(
                w.replace(f"D{index + 1}:", f"{diffuser.tag}:", 1)
                for w in orient.warnings)

    def start_draw_mode(self):
        self.plan.mode = "DRAW"
        self.plan.drawing_points = []
        self.plan.selected_wall_idx = -1
        self._highlight_btn(self.btn_draw)
        self.plan.setFocus()

    def set_select_mode(self):
        self.plan.mode = "SELECT"
        self._highlight_btn(self.btn_select)
        self.plan.setFocus()

    def start_pick_close_mode(self):
        self.plan.mode = "PICK_CLOSE"
        self._highlight_btn(self.btn_pick_close)
        self.plan.setFocus()

    def set_door_mode(self):
        self.plan.mode = "ADD_DOOR"
        self._highlight_btn(self.btn_door)
        self.plan.setFocus()

    def set_window_mode(self):
        self.plan.mode = "ADD_WINDOW"
        self._highlight_btn(self.btn_window)
        self.plan.setFocus()

    def set_damper_mode(self):
        self.plan.mode = "ADD_DAMPER"
        self._highlight_btn(self.btn_damper)
        self.plan.setFocus()

    def set_indoor_unit_mode(self):
        self.plan.mode = "ADD_INDOOR_UNIT"
        self._highlight_btn(self.btn_indoor_unit)
        self.plan.setFocus()

    def _highlight_btn(self, target):
        for b in (self.btn_draw, self.btn_select, self.btn_pick_close,
                  self.btn_door, self.btn_window, self.btn_damper,
                  self.btn_indoor_unit):
            if b == target:
                b.setStyleSheet("background-color: #0984e3; color: white; font-weight: bold;")
            else:
                b.setStyleSheet("")

    def action_delete_selected_wall(self):
        self.plan.delete_selected_wall()

    def on_wall_selected_from_canvas(self, wall_idx):
        if self._syncing:
            return
        self._syncing = True
        if 0 <= wall_idx < self.table.rowCount():
            self.table.selectRow(wall_idx)
            self.btn_del_wall.setText(f"🗑️ Delete Wall W{wall_idx + 1} (Del)")
        else:
            self.table.clearSelection()
            self.btn_del_wall.setText("🗑️ Delete Selected Wall (Del)")
        self._update_action_buttons()
        self._syncing = False

    def on_table_row_selected(self):
        if self._syncing:
            return
        selected_rows = self.table.selectionModel().selectedRows()
        if selected_rows:
            row = selected_rows[0].row()
            self.plan.selected_wall_idx = row
            self.btn_del_wall.setText(f"🗑️ Delete Wall W{row + 1} (Del)")
        else:
            self.plan.selected_wall_idx = -1
            self.btn_del_wall.setText("🗑️ Delete Selected Wall (Del)")
        self._update_action_buttons()
        self.plan.update()

    def action_clear(self):
        self.room = Room(name=self.room.name, height=self.room.height, wall_thickness=self.room.wall_thickness)
        self.start_draw_mode()
        self.update_ui_from_room()

    def export_room_dxf(self):
        """Export the current room after an explicit overwrite confirmation."""
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Room DXF", f"{self.room.name or 'room'}.dxf",
            "AutoCAD DXF Files (*.dxf)")
        if not path:
            return None
        destination = os.path.abspath(path)
        overwrite = False
        if os.path.exists(destination):
            answer = QMessageBox.question(
                self, "Overwrite DXF?",
                f"The file already exists:\n{destination}\n\nOverwrite it?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return None
            overwrite = True
        try:
            from symbols.room_export import export_room_dxf
            result = export_room_dxf(
                destination, self.room, face_half_extent_m=self.face_half_extent_m,
                overwrite=overwrite)
        except (OSError, TypeError, ValueError) as exc:
            QMessageBox.critical(self, "DXF export failed", str(exc))
            return None
        QMessageBox.information(self, "DXF exported", f"Room DXF saved to:\n{result}")
        return result

    def on_cursor_info_update(self, cur_len, cur_ang, total_pts):
        if self.plan.mode == "DRAW":
            self.lbl_cmd_info.setText(
                f"Direction: {cur_ang:.0f}° | Length: {cur_len:.2f} m | "
                f"Points: {total_pts} | (click or type and press Enter):")
            if cur_len > 0.05:
                self.cmd_length_input.setValue(round(cur_len, 2))

    def apply_cmd_length(self):
        val = self.cmd_length_input.value()
        self.plan.add_wall_with_exact_length(val)

    def prompt_edit_wall_length(self, wall_idx):
        cur_w = self.room.walls[wall_idx]
        new_len, ok = QInputDialog.getDouble(
            self, "Edit Wall Length",
            f"Enter the new length for wall W{wall_idx + 1} (current: {cur_w.length:.2f} m):",
            cur_w.length, 0.1, 100.0, 2
        )
        if ok:
            self.room.walls[wall_idx].length = round(new_len, 3)
            self.update_ui_from_room()

    def on_free_polygon_finished(self, points):
        if len(points) < 3:
            return
        ox, oy = points[0]
        pts = [(x - ox, y - oy) for x, y in points]
        walls = []
        for i in range(len(pts) - 1):
            x1, y1 = pts[i]
            x2, y2 = pts[i + 1]
            l = math.hypot(x2 - x1, y2 - y1)
            a = math.degrees(math.atan2(y2 - y1, x2 - x1)) % 360.0
            walls.append(Wall(round(l, 3), round(a, 1)))

        self.room.origin = (ox, oy)
        self.room.walls = walls
        self.set_select_mode()
        self.update_ui_from_room()
        self.plan.zoom_extents()

    def on_canvas_modified(self):
        if self._syncing:
            return
        self._invalidate_layout_if_geometry_changed()
        self._refresh_diffuser_patterns()
        self._update_action_buttons()
        self._canvas_refresh_timer.start()

    def _flush_canvas_refresh(self):
        if self._syncing:
            return
        self._syncing = True
        try:
            self.populate_table()
            self.refresh_metrics()
            self._update_3d()
            self._update_action_buttons()
        finally:
            self._syncing = False

    def on_table_modified(self, _=None):
        if self._syncing:
            return
        self._syncing = True
        walls = []
        for r in range(self.table.rowCount()):
            try:
                L = float(self.table.item(r, 0).text())
                A = float(self.table.item(r, 1).text())
            except (ValueError, AttributeError):
                L, A = 0.0, 0.0
            walls.append(Wall(L, A))
        self.room.walls = walls
        self._invalidate_layout_if_geometry_changed()
        self.plan.set_room(self.room)
        self._update_3d()
        self.refresh_metrics()
        self._update_action_buttons()
        self._syncing = False

    def on_meta_changed(self):
        self.room.name = self.name_edit.text()
        self.room.height = self.height_spin.value()
        self.room.wall_thickness = self.thick_spin.value()
        self._invalidate_layout_if_geometry_changed()
        self.plan.update()
        self._update_3d()
        self.refresh_metrics()
        self._update_action_buttons()

    def update_ui_from_room(self):
        self._invalidate_layout_if_geometry_changed()
        self._syncing = True
        self.name_edit.setText(self.room.name)
        self.height_spin.setValue(self.room.height)
        self.thick_spin.setValue(self.room.wall_thickness)
        self.populate_table()
        self.plan.set_room(self.room)
        self._update_3d()
        self.refresh_metrics()
        self._update_action_buttons()
        self._syncing = False

    def populate_table(self):
        self.table.setRowCount(len(self.room.walls))
        for i, w in enumerate(self.room.walls):
            self.table.setItem(i, 0, QTableWidgetItem(f"{w.length:.3f}"))
            self.table.setItem(i, 1, QTableWidgetItem(f"{w.angle:.1f}"))
        self.table.setVerticalHeaderLabels([f"W{i + 1}" for i in range(len(self.room.walls))])
        if 0 <= self.plan.selected_wall_idx < self.table.rowCount():
            self.table.selectRow(self.plan.selected_wall_idx)

    def _update_action_buttons(self):
        """Keep destructive and export actions aligned with room state."""
        has_selected_wall = 0 <= self.plan.selected_wall_idx < len(self.room.walls)
        has_content = bool(
            self.room.walls or self.room.diffusers or self.room.returns
            or self.room.dampers or self.room.indoor_units
        )
        geometry_valid = bool(len(self.room.walls) >= 3 and self.room.geometry.is_valid)

        self.btn_del_wall.setEnabled(has_selected_wall)
        self.btn_del_wall.setToolTip(
            "Delete the selected wall." if has_selected_wall
            else "Select a wall in the plan or table before deleting it."
        )
        self.btn_del_selected.setEnabled(has_selected_wall)
        self.btn_del_selected.setToolTip(
            "Delete the selected wall." if has_selected_wall
            else "Select a wall in the plan or table before deleting it."
        )
        self.btn_clear.setEnabled(has_content)
        self.btn_clear.setToolTip(
            "Clear all room geometry and placed components." if has_content
            else "The room is already empty. Add walls or components before clearing it."
        )
        self.btn_auto_dist.setEnabled(geometry_valid)
        self.btn_auto_dist.setToolTip(
            "Distribute diffusers within the current room boundary." if geometry_valid
            else "Create a valid closed room boundary with at least three walls first."
        )
        self.btn_export_dxf.setEnabled(geometry_valid)
        self.btn_export_dxf.setToolTip(
            "Export the current room geometry and HVAC placements to DXF." if geometry_valid
            else "Create a valid closed room boundary with at least three walls before exporting."
        )
        from room_designer_engineering import room_layout_apply_blockers

        blockers = room_layout_apply_blockers(
            geometry_valid=geometry_valid,
            layout_stale=self.layout_stale,
            validation_errors=self.layout_validation_errors,
            active_spec=self.active_spec,
            active_option_key=self.active_option_key,
            active_operating_point_signature=self.active_operating_point_signature,
            active_throw_m=self.active_throw_m,
            supply_count=len(self.room.diffusers),
            placements=(*self.room.diffusers, *self.room.returns),
            return_warnings=(
                *self.return_warnings,
                *self._return_layout_validation_errors(),
            ),
        )
        self.btn_apply.setEnabled(not blockers)
        self.btn_apply.setToolTip(
            "Create a valid closed room boundary with at least three walls before saving."
            if not geometry_valid else
            "Save this layout as PRELIMINARY; it is not engineering approval."
            if not blockers else
            "Cannot save layout: " + " ".join(blockers))

    def _air_distribution_input_signature(self):
        return (
            self._geometry_signature(),
            float(self.system_cfm),
            self.active_option_key,
            self.active_operating_point_signature,
            self.active_throw_m,
            repr(self.active_spec),
            repr(self.active_throw_calculation),
            tuple(
                (
                    item.id, item.x_m, item.y_m, item.throw_t50_m,
                    item.pattern, item.blank_side_deg, item.stale,
                    item.throw_basis, item.diffuser_option_key,
                    item.diffuser_operating_point_signature,
                    item.geometry_revision,
                )
                for item in self.room.diffusers
            ),
            tuple(
                (
                    item.id, item.x_m, item.y_m, item.size_in,
                    item.airflow_cfm, item.stale,
                )
                for item in self.room.returns
            ),
            repr(self.room.openings),
            repr(self.room.dampers),
            self.layout_stale,
        )

    def _air_distribution_assessment_data(self):
        assessment = uncalculated_air_distribution_assessment()
        if self._adpi_result is None:
            return assessment
        verification_status = (
            "openfoam_solver_output_not_independently_validated"
            if self._cfd_result_metadata else
            "user_supplied_samples_not_independently_verified"
        )
        sample_records = [
            {
                "point_id": point.point_id,
                "x_m": point.x_m,
                "y_m": point.y_m,
                "z_m": point.z_m,
                "local_temperature_c": point.local_temperature_c,
                "local_velocity_m_s": point.local_velocity_m_s,
            }
            for point in self._adpi_samples
        ]
        if self._adpi_input_signature != self._air_distribution_input_signature():
            assessment["adpi_status"] = "stale"
            assessment["adpi_source"] = self._adpi_source
            assessment["adpi_samples"] = sample_records
            assessment["adpi_verification_status"] = verification_status
            return assessment
        velocity_compliant = sum(
            point.local_velocity_m_s < 0.25 for point in self._adpi_samples)
        vertical_gradient = maximum_vertical_temperature_gradient_k_per_m(
            self._adpi_samples)
        assessment.update({
            "vertical_temperature_gradient_status": (
                "calculated_from_sampled_vertical_pairs"
                if vertical_gradient is not None else "not_evaluated"),
            "vertical_temperature_gradient_max_k_per_m": vertical_gradient,
            "vertical_temperature_gradient_limit_k_per_m": 3.0,
            "occupied_zone_velocity_status": "calculated_from_imported_field",
            "occupied_zone_velocity_below_0_25_m_s_percent": (
                velocity_compliant / len(self._adpi_samples) * 100.0),
            "occupied_zone_velocity_below_0_25_m_s_points": velocity_compliant,
            "adpi_status": self._adpi_result.status,
            "adpi_percent": self._adpi_result.adpi_percent,
            "adpi_sample_count": self._adpi_result.total_points,
            "adpi_comfortable_points": self._adpi_result.comfortable_points,
            "adpi_target_percent": self._adpi_result.target_percent,
            "adpi_control_temperature_c": self._adpi_control_temperature_c,
            "adpi_application": self._adpi_result.application,
            "adpi_source": self._adpi_source,
            "adpi_sample_point_ids": list(self._adpi_result.sample_point_ids),
            "adpi_samples": sample_records,
            "adpi_reference": self._adpi_result.reference,
            "adpi_verification_status": verification_status,
            "cfd_metadata": dict(self._cfd_result_metadata),
        })
        return assessment

    def _import_adpi_samples_csv(self):
        filename, _ = QFileDialog.getOpenFileName(
            self,
            "Import Occupied-Zone Temperature and Velocity Samples",
            "",
            "CSV files (*.csv)",
        )
        if not filename:
            return
        try:
            samples = read_adpi_samples_csv(
                filename, room_geometry=self.room.geometry)
        except (ADPIError, OSError, ValueError) as exc:
            QMessageBox.warning(
                self, "ADPI Sample Import Failed", str(exc))
            return

        control_temperature, accepted = QInputDialog.getDouble(
            self,
            "ADPI Control Temperature",
            "Average room control dry-bulb temperature (°C):",
            24.0,
            -20.0,
            60.0,
            2,
        )
        if not accepted:
            return
        application_confirmed = QMessageBox.question(
            self,
            "ADPI Application Check",
            "This ADPI method applies to mixed-air cooling systems. "
            "Confirm this room is a mixed-air cooling application?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if application_confirmed != QMessageBox.Yes:
            return
        try:
            result = calculate_adpi(
                samples,
                control_temperature_c=control_temperature,
                application="mixed_air_cooling",
            )
        except ADPIError as exc:
            QMessageBox.warning(self, "ADPI Calculation Failed", str(exc))
            return

        self._adpi_samples = samples
        self._adpi_result = result
        self._adpi_source = os.path.basename(filename)
        self._cfd_result_metadata = {}
        self.btn_view_cfd_fields.setEnabled(True)
        self._adpi_control_temperature_c = control_temperature
        self._adpi_input_signature = self._air_distribution_input_signature()
        self._adpi_restore_warning = ""
        self.refresh_metrics()
        QMessageBox.information(
            self,
            "ADPI Calculation Complete",
            f"ADPI = {result.adpi_percent:.1f}% "
            f"({result.comfortable_points}/{result.total_points} points).\n"
            f"Target: {result.target_percent:.0f}%.\n"
            "The imported field source has not been independently verified.",
        )

    def _run_openfoam_cfd(self):
        """Run external OpenFOAM CFD without blocking the Room Designer UI."""
        if not self.room.geometry.is_valid:
            QMessageBox.warning(self, "Invalid Room Geometry", "Close and validate the room boundary before generating a CFD mesh.")
            return
        if self.layout_stale or any(item.stale for item in (*self.room.diffusers, *self.room.returns)):
            QMessageBox.warning(self, "Stale HVAC Layout", "Resolve stale diffuser / return placements before CFD.")
            return
        if not self.room.diffusers or not self.room.returns:
            QMessageBox.warning(self, "Incomplete Air Distribution", "At least one placed Supply Diffuser and one Return Grille are required.")
            return
        cfm_per_diffuser = getattr(self.active_spec, "cfm_per_unit", None)
        if cfm_per_diffuser is None or float(cfm_per_diffuser) <= 0:
            cfm_per_diffuser, accepted = QInputDialog.getDouble(self, "Supply Operating Point", "Verified airflow per Supply Diffuser (CFM):", 300.0, 1.0, 100000.0, 1)
            if not accepted:
                return
        dialog = OpenFOAMRunDialog(self.room, float(cfm_per_diffuser), self)
        if dialog.exec() != QDialog.Accepted or not dialog.samples_path:
            return
        try:
            samples = read_adpi_samples_csv(dialog.samples_path, room_geometry=self.room.geometry)
            result = calculate_adpi(samples, control_temperature_c=dialog.room_temp.value(), application="mixed_air_cooling")
        except (ADPIError, OSError, ValueError) as exc:
            QMessageBox.critical(self, "CFD Result Import Failed", f"OpenFOAM completed, but its field samples failed Room Designer validation. No ADPI result was accepted.\n{exc}")
            return
        self._adpi_samples = samples
        self._adpi_result = result
        self._adpi_source = f"OpenFOAM CFD: {os.path.basename(dialog.samples_path)}"
        self._cfd_result_metadata = {
            "case_directory": dialog.result.case_directory,
            "solver": dialog.result.solver,
            "mesh_cells": dialog.result.mesh_cells,
            "sample_count": dialog.result.sample_count,
            "elapsed_seconds": dialog.result.elapsed_seconds,
            "residuals": dict(dialog.result.residuals),
            "input_conditions": dict(dialog.result.input_conditions),
            "provenance": dialog.result.provenance,
            "solver_converged": dialog.result.converged,
        }
        self._adpi_control_temperature_c = dialog.room_temp.value()
        self._adpi_input_signature = self._air_distribution_input_signature()
        self._adpi_restore_warning = ""
        self.refresh_metrics()
        QMessageBox.information(self, "OpenFOAM Results Imported", f"Imported {len(samples)} CFD field samples.\nADPI = {result.adpi_percent:.1f}% ({result.comfortable_points}/{result.total_points} points).\nReview mesh quality, solver residuals and boundary conditions before engineering use.")
    def _show_cfd_field_viewer(self):
        """Show imported occupied-zone samples without synthetic interpolation."""
        if not self._adpi_samples:
            QMessageBox.information(self, "No CFD Field", "Import CFD or measured field samples first.")
            return
        if self._adpi_input_signature != self._air_distribution_input_signature():
            QMessageBox.warning(self, "Stale CFD Field", "Room or HVAC layout changed after this field was calculated. Re-run CFD.")
            return
        if not HAS_3D:
            QMessageBox.information(self, "3-D Viewer Unavailable", "Install the optional room3d dependencies to view the CFD point cloud.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Room Designer — CFD Field Samples")
        dialog.resize(900, 700)
        layout = QVBoxLayout(dialog)
        selector = QComboBox()
        selector.addItems(["Velocity Magnitude (m/s)", "Air Temperature (°C)"])
        layout.addWidget(selector)
        plotter = QtInteractor(dialog)
        layout.addWidget(plotter.interactor)
        points = np.array([(p.x_m, p.y_m, p.z_m) for p in self._adpi_samples], dtype=float)
        cloud = pv.PolyData(points)
        cloud["Velocity Magnitude (m/s)"] = np.array([p.local_velocity_m_s for p in self._adpi_samples])
        cloud["Air Temperature (°C)"] = np.array([p.local_temperature_c for p in self._adpi_samples])
        def render(field):
            plotter.clear()
            plotter.add_mesh(cloud, scalars=field, cmap="viridis",
                             point_size=10, render_points_as_spheres=True,
                             scalar_bar_args={"title": field})
            footprint = np.asarray(self.room.geometry.vertices, dtype=float)
            floor_points = np.column_stack((footprint, np.zeros(len(footprint), dtype=float)))
            ceiling_points = np.column_stack((footprint, np.full(len(footprint), self.room.height)))
            plotter.add_mesh(pv.lines_from_points(floor_points, close=True), color="#aab4c3", line_width=2, label="Room boundary")
            plotter.add_mesh(pv.lines_from_points(ceiling_points, close=True), color="#aab4c3", line_width=2)
            for floor_point, ceiling_point in zip(floor_points, ceiling_points, strict=True):
                plotter.add_mesh(pv.Line(floor_point, ceiling_point), color="#778399", line_width=1)
            if self.room.diffusers:
                supply_points = np.asarray([(item.x_m, item.y_m, self.room.height) for item in self.room.diffusers], dtype=float)
                plotter.add_mesh(pv.PolyData(supply_points), color="#f59e0b", point_size=15, render_points_as_spheres=True, label="Supply diffusers")
            if self.room.returns:
                return_points = np.asarray([(item.x_m, item.y_m, self.room.height) for item in self.room.returns], dtype=float)
                plotter.add_mesh(pv.PolyData(return_points), color="#38bdf8", point_size=15, render_points_as_spheres=True, label="Return grilles")
            plotter.add_axes()
            plotter.add_legend()
            plotter.view_isometric()
            plotter.render()
        selector.currentTextChanged.connect(render)
        render(selector.currentText())
        close_button = QPushButton("Close")
        close_button.clicked.connect(dialog.accept)
        layout.addWidget(close_button)
        dialog.exec()
        plotter.close()
    def refresh_metrics(self):
        r = self.room
        vol_ft3 = r.volume_m3() * 35.3147
        ach_txt = f"{(self.system_cfm * 60.0 / vol_ft3):.1f}" if (vol_ft3 > 0 and self.system_cfm > 0) else "—"

        self.lbl_stats.setText(
            f"Walls Count: {len(r.walls)}\n"
            f"Net Area: {r.area_m2():.2f} m² ({r.area_sqft():,.0f} ft²)\n"
            f"Perimeter: {r.perimeter_m():.2f} m\n"
            f"Ceiling Height: {r.height:.2f} m ({m_to_ft(r.height):.1f} ft)\n"
            f"Room Volume: {r.volume_m3():.2f} m³\n"
            f"System CFM: {self.system_cfm:,.0f} CFM | ACH: {ach_txt}\n"
            f"Diffusers: {len(r.diffusers)} unit(s) placed"
            f" ({sum(1 for d in r.diffusers if d.pattern == '3-way')} 3-way)\n"
            f"Returns: {len(r.returns)} unit(s) placed\n"
            f"Status: {'Valid Closed Room' if r.geometry.is_valid else 'Invalid Room Geometry'}"
        )
        messages = r.validate()
        messages.extend(self.layout_validation_errors)
        if self.active_throw_calculation:
            messages.extend(
                warning for warning in self.active_throw_calculation.get("warnings", [])
                if warning not in messages
            )
        if self.active_spec is not None:
            messages.append(
                "Engineering status: PRELIMINARY — this layout is not an engineering approval."
            )
        if getattr(self.plan, "active_dimensions_basis", "nominal_size_proxy") == "nominal_size_proxy":
            messages.append(
                "Block dimensions: nominal catalog size is used as a schematic footprint; "
                "separate manufacturer face dimensions are not published/verified. "
                "Engineering approval remains blocked."
            )
        screening = self.active_throw_calculation
        if screening.get("method"):
            messages.append(
                "Throw screening: "
                f"{screening.get('method')} | "
                + (
                    f"Kc3={screening.get('kc3')} | "
                    if screening.get("kc3") is not None else ""
                )
                + f"Ao={screening.get('ao_m2', '—')} m² "
                f"({screening.get('ao_basis', '—')}) | "
                f"{float(screening.get('target_velocity_fpm', 50.0)):.2f} fpm Throw="
                f"{screening.get('throw_m', self.active_throw_m)} m."
            )
        if screening.get("throw_profile_status") == "owner_reviewed":
            factor = screening.get("direction_factor_range") or {}
            source = screening.get("source") or {}
            messages.append(
                "Throw evidence: OWNER REVIEWED — preliminary distribution only; "
                "not manufacturer-verified and not an engineering approval."
            )
            if factor:
                messages.append(
                    "Discharge factor range: "
                    f"{factor.get('min')}–{factor.get('max')} "
                    f"(applied conservative upper bound {screening.get('applied_direction_factor')})."
                )
            if source:
                messages.append(
                    "Catalog authority: "
                    f"{source.get('approval_status', 'NOT_VERIFIED')} | "
                    f"selection={source.get('selection_authority', 'not_verified')} | "
                    f"source verification={source.get('source_verification_status', '—')}."
                )
                messages.append(
                    "Throw source: "
                    f"{source.get('source_pdf', '—')} | PDF page "
                    f"{source.get('source_pdf_page', '—')} | "
                    f"{source.get('source_table_id', '—')} / "
                    f"{source.get('source_row_id', '—')}."
                )
        elif screening.get("verification_status") == "generic_standard_reference_not_product_verified":
            messages.append(
                "Throw evidence: GENERIC ASHRAE ESTIMATE — preliminary only; "
                "not manufacturer product verification."
            )
        elif screening.get("verification_status") == "verified":
            messages.append("Throw evidence: MANUFACTURER VERIFIED for the recorded operating point.")
        elif screening:
            messages.append("Throw evidence: NOT VERIFIED — engineering approval is blocked.")
        messages.extend(self.pattern_warnings)
        messages.extend(self.return_warnings)
        messages.extend(self._return_layout_validation_errors())
        if self._adpi_restore_warning:
            messages.append(self._adpi_restore_warning)
        messages = list(dict.fromkeys(messages))
        if self.layout_stale:
            messages.append(
                "Diffuser layout is stale or not fully verified; recalculate "
                "or resolve the listed validation warnings.")
        assessment = self._air_distribution_assessment_data()
        if hasattr(self, "btn_view_cfd_fields"):
            self.btn_view_cfd_fields.setEnabled(
                bool(self._adpi_samples) and assessment["adpi_status"] != "stale")
        adpi_status = assessment["adpi_status"].replace("_", " ").upper()
        if assessment["occupied_zone_velocity_status"] == "calculated_from_imported_field":
            velocity_line = (
                "Occupied-zone velocity: "
                f"{assessment['occupied_zone_velocity_below_0_25_m_s_percent']:.1f}% "
                "of imported points below 0.25 m/s"
            )
        else:
            velocity_line = "Occupied-zone velocity: NOT CALCULATED"
        if self._adpi_result is not None and assessment["adpi_status"] != "stale":
            adpi_line = (
                f"ADPI: {self._adpi_result.adpi_percent:.1f}% "
                f"({self._adpi_result.comfortable_points}/"
                f"{self._adpi_result.total_points} points) — "
                f"{adpi_status}; target {self._adpi_result.target_percent:.0f}%"
            )
        elif assessment["adpi_status"] == "stale":
            adpi_line = "ADPI: STALE — re-import field samples after design changes"
        else:
            adpi_line = (
                "ADPI: NOT CALCULATED — import measured or validated "
                "occupied-zone temperature and velocity samples"
            )
        if assessment["adpi_status"] == "stale":
            cfd_line = "CFD: STALE — room or HVAC layout changed; re-run CFD\n"
        elif self._cfd_result_metadata.get("solver_converged"):
            residuals = self._cfd_result_metadata.get("residuals", {})
            maximum_residual = max(residuals.values(), default=0.0)
            cfd_line = (
                f"CFD: OPENFOAM FIELD IMPORTED | "
                f"{self._cfd_result_metadata.get('mesh_cells', 0):,} cells | "
                f"max residual {maximum_residual:.2e}\n"
            )
        else:
            cfd_line = "CFD: NOT RUN — measurement / validated external CSV only\n"
        source_line = (
            "CFD model is not independently validated against manufacturer data or measurements. "
            if self._cfd_result_metadata else
            "Imported sample provenance is not independently verified. "
        )
        vertical_gradient = assessment.get(
            "vertical_temperature_gradient_max_k_per_m")
        if vertical_gradient is None:
            vertical_gradient_line = "Vertical temperature gradient: NOT EVALUATED\n"
        else:
            gradient_status = "within" if vertical_gradient < 3.0 else "above"
            vertical_gradient_line = (
                f"Vertical temperature gradient: {vertical_gradient:.2f} K/m "
                f"({gradient_status} 3.0 K/m screening limit)\n")
        self.lbl_air_distribution.setText(
            "Throw: preliminary screening only\n"
            f"Geometric coverage: {assessment['geometric_coverage_status'].replace('_', ' ').upper()}\n"
            f"{velocity_line}\n"
            f"{adpi_line}\n"
            f"{cfd_line}"
            f"{vertical_gradient_line}"
            f"Jet interaction: {assessment['jet_interaction_status'].replace('_', ' ').upper()}\n"
            f"{source_line}"
            "This assessment is not proof of ASHRAE Standard 55 compliance."
        )
        self.lbl_warn.setText("\n".join(messages))

    def add_manual_wall(self):
        self.room.walls.append(Wall(2.0, 0.0))
        self.update_ui_from_room()

    def get_result_data(self):
        room_w_ft, room_l_ft, _ = self.room.equivalent_rect_ft()
        self.room.layout_stale = self.layout_stale
        self.room.layout_validation_errors = list(
            self.layout_validation_errors)
        room_dict = self.room.to_dict()
        room_dict["air_distribution_assessment"] = (
            self._air_distribution_assessment_data())
        room_dict["layout_stale"] = self.layout_stale
        room_dict["layout_validation_errors"] = list(
            self.layout_validation_errors)
        room_dict["engineering_status"] = "PRELIMINARY"
        room_dict["air_distribution_screening"] = dict(
            self.active_throw_calculation or self.room.air_distribution_screening)
        from room_designer_engineering import room_layout_apply_blockers
        apply_blockers = room_layout_apply_blockers(
            geometry_valid=self.room.geometry.is_valid,
            layout_stale=self.layout_stale,
            validation_errors=self.layout_validation_errors,
            active_spec=self.active_spec,
            active_option_key=self.active_option_key,
            active_operating_point_signature=self.active_operating_point_signature,
            active_throw_m=self.active_throw_m,
            supply_count=len(self.room.diffusers),
            placements=(*self.room.diffusers, *self.room.returns),
            return_warnings=(
                *self.return_warnings,
                *self._return_layout_validation_errors(),
            ),
        )
        return {
            "room_dict": room_dict,
            "area_sqft": self.room.area_sqft(),
            "area_m2": self.room.area_m2(),
            "room_w_ft": room_w_ft,
            "room_l_ft": room_l_ft,
            "height_ft": m_to_ft(self.room.height),
            "height_m": self.room.height,
            "geometry_valid": self.room.geometry.is_valid,
            "geometry_errors": self.room.geometry.validate(),
            "layout_stale": self.layout_stale,
            "layout_validation_errors": list(self.layout_validation_errors),
            "engineering_status": "PRELIMINARY",
            "selected_diffuser_option_key": self.active_option_key,
            "selected_operating_point_signature": self.active_operating_point_signature,
            "air_distribution_screening": dict(
                self.active_throw_calculation or self.room.air_distribution_screening),
            "air_distribution_assessment": self._air_distribution_assessment_data(),
            "apply_blockers": list(apply_blockers),
            "diffusers": [
                {
                    "id": d.id,
                    "tag": d.tag,
                    "x_m": d.x_m,
                    "y_m": d.y_m,
                    "x_ft": m_to_ft(d.x_m),
                    "y_ft": m_to_ft(d.y_m),
                    "throw_m": d.throw_m,
                    "throw_distance_ft": m_to_ft(d.throw_m),
                    "throw_t50_m": (
                        d.throw_m if abs(d.throw_target_velocity_fpm - 50.0) < 1e-6 else None
                    ),
                    "throw_50fpm_m": (
                        d.throw_m if abs(d.throw_target_velocity_fpm - 50.0) < 1e-6 else None
                    ),
                    "throw_t50_ft": (
                        m_to_ft(d.throw_m)
                        if abs(d.throw_target_velocity_fpm - 50.0) < 1e-6 else None
                    ),
                    "throw_basis": d.throw_basis,
                    "diffuser_option_key": d.diffuser_option_key,
                    "diffuser_operating_point_signature": (
                        d.diffuser_operating_point_signature
                    ),
                    "pattern": d.pattern,
                    "blank_side_deg": d.blank_side_deg,
                    "discharge_pattern": d.discharge_pattern,
                    "direction_deg": d.direction_deg,
                    "rotation_deg": d.rotation_deg,
                    "face_width_m": d.face_width_m,
                    "face_height_m": d.face_height_m,
                    "neck_width_m": d.neck_width_m,
                    "neck_height_m": d.neck_height_m,
                    "family_id": d.family_id,
                    "throw_target_velocity_fpm": d.throw_target_velocity_fpm,
                    "dimensions_basis": d.dimensions_basis,
                    "canonical_room_id": d.canonical_room_id or self.room.canonical_room_id,
                    "geometry_revision": (
                        d.geometry_revision if d.geometry_revision is not None
                        else self.room.geometry_revision),
                }
                for d in self.room.diffusers
            ],
            "returns": [
                {"id": ret.id, "tag": ret.tag, "x_m": ret.x_m,
                 "y_m": ret.y_m, "size_in": ret.size_in,
                 "airflow_cfm": ret.airflow_cfm,
                 "canonical_room_id": (
                     ret.canonical_room_id or self.room.canonical_room_id),
                 "geometry_revision": (
                     ret.geometry_revision
                     if ret.geometry_revision is not None
                     else self.room.geometry_revision),
                 "stale": ret.stale, "stale_reason": ret.stale_reason}
                for ret in self.room.returns
            ],
        }

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.dlg = RoomDesignerDialog(self, system_name="Standalone Test", system_cfm=1200)
        self.setCentralWidget(self.dlg)
        self.setWindowTitle("Room Designer Standalone")
        self.resize(1340, 840)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    win = MainWindow()
    win.show()
    sys.exit(app.exec())
