"""Unified CAD data model.

Every workflow (automatic detection, graph detection, ensemble, Magic Fill,
manual drawing, editing, merging, splitting) produces the same :class:`Room`
object, so the UI and the exporters only ever deal with one representation.

Coordinate system
-----------------
* ``Drawing.polylines`` / ``Drawing.texts`` / ``Room.points`` store *drawing
  units* exactly as they appear in the CAD file.
* ``Drawing.unit_scale`` converts drawing units to metres
  (``metres = drawing_units * unit_scale``).
* All geometric *analysis* (topology, area filters, gap tolerances) is done in
  metres; every Room carries ``unit_scale`` so its measurements can be
  reported in m / m² without the caller having to remember the scale.
"""
from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field


@dataclass
class Polyline:
    layer: str
    color: tuple
    points: list
    closed: bool = False
    entity_type: str = "POLYLINE"
    source: str = "geometry"


@dataclass
class Text:
    layer: str
    color: tuple
    text: str
    x: float
    y: float
    height: float
    rotation: float = 0.0


@dataclass
class Layer:
    name: str
    color: tuple = (255, 255, 255)
    visible: bool = True


def _clean_ring(points, tol: float = 1e-9) -> list:
    """Ordered, duplicate-free, not-closed ring of ``(x, y)`` float tuples."""
    out = []
    for point in points or ():
        try:
            q = (float(point[0]), float(point[1]))
        except (TypeError, ValueError, IndexError):
            continue
        if not math.isfinite(q[0]) or not math.isfinite(q[1]):
            continue
        if not out or math.hypot(q[0] - out[-1][0], q[1] - out[-1][1]) > tol:
            out.append(q)
    while len(out) > 1 and math.hypot(out[0][0] - out[-1][0],
                                      out[0][1] - out[-1][1]) <= tol:
        out.pop()
    return out


@dataclass
class Room:
    """Canonical room record shared by every workflow.

    ``points`` are the exterior ring in **drawing units** (not closed, no
    duplicate vertices). ``holes`` are inner rings (columns, shafts) in the
    same units. ``area_m2`` / ``perimeter_m`` are derived from the ring using
    the same geometry engine as the rest of the application.
    """

    points: list
    name: str = ""
    manual: bool = False
    source: str = "detected"
    holes: list = field(default_factory=list)   # inner rings (columns, shafts)
    color: tuple = None                         # custom (r, g, b); None = automatic colour
    # --- enhancement fields (all optional, backward compatible) -----------
    uid: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    confidence: float = None    # None = the method cannot justify a score
    status: str = "valid"       # "valid" | "warning" | "invalid"
    warnings: list = field(default_factory=list)
    unit_scale: float = None    # metres per drawing unit at creation time

    def __post_init__(self):
        self.points = _clean_ring(self.points)
        self.holes = [ring for ring in (_clean_ring(h) for h in (self.holes or ()))
                      if len(ring) >= 3]
        if not isinstance(self.warnings, list):
            self.warnings = list(self.warnings or ())
        if self.confidence is not None:
            try:
                self.confidence = max(0.0, min(1.0, float(self.confidence)))
            except (TypeError, ValueError):
                self.confidence = None

    # -- measurements ------------------------------------------------------
    def scale(self, fallback: float = 1.0) -> float:
        try:
            value = float(self.unit_scale) if self.unit_scale is not None else float(fallback)
        except (TypeError, ValueError):
            value = float(fallback)
        return value if value > 0 else 1.0

    def area_m2(self, unit_scale: float = None) -> float:
        try:
            from .geometry_engine import ring_area_perimeter
        except ImportError:  # pragma: no cover - direct-script compatibility
            from geometry_engine import ring_area_perimeter
        area, _ = ring_area_perimeter(self.points)
        for ring in self.holes:
            area -= ring_area_perimeter(ring)[0]
        s = self.scale(unit_scale if unit_scale is not None else 1.0)
        return max(area, 0.0) * s * s

    def perimeter_m(self, unit_scale: float = None) -> float:
        try:
            from .geometry_engine import ring_area_perimeter
        except ImportError:  # pragma: no cover - direct-script compatibility
            from geometry_engine import ring_area_perimeter
        _, perimeter = ring_area_perimeter(self.points)
        s = self.scale(unit_scale if unit_scale is not None else 1.0)
        return perimeter * s

    def clone(self) -> "Room":
        """Deep copy that keeps the same ``uid`` (used by undo/redo snapshots)."""
        return Room(points=list(self.points), name=self.name, manual=self.manual,
                    source=self.source, holes=[list(h) for h in self.holes],
                    color=self.color, uid=self.uid, confidence=self.confidence,
                    status=self.status, warnings=list(self.warnings),
                    unit_scale=self.unit_scale)

    def __repr__(self):                                    # compact debugging
        return (f"Room({self.name!r}, {len(self.points)} pts, "
                f"{self.area_m2():.2f} m², {self.source!r})")


@dataclass
class Drawing:
    path: str = ""
    layers: dict = field(default_factory=dict)
    polylines: list = field(default_factory=list)
    texts: list = field(default_factory=list)
    unit_scale: float = 0.001
