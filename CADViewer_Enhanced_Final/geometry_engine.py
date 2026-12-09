"""Canonical geometry engine.

This module is the **single source of truth** for every geometric operation in
the application: ring normalisation, area/perimeter, polygon validation,
overlap (IoU) tests, duplicate suppression, snapping, gap detection, and safe
merge/split helpers.

Conventions
-----------
* Rings are ordered lists of ``(x, y)`` tuples in **drawing units**, *not*
  closed (the last vertex is not repeated) and free of consecutive duplicates.
* Functions whose name ends in ``_m`` (or that take ``unit_scale``) operate in
  **metres**: ``metres = drawing_units * unit_scale``.
* Nothing here mutates the CAD entities it is given; every helper returns new
  objects.  This keeps detection and editing non-destructive.

Shapely is used for robust topology.  When it is unavailable the module still
imports and the cheap operations (area, perimeter, point-in-polygon, snapping,
orthogonal projection) keep working; the topology-heavy helpers then return a
clear "unavailable" reason instead of raising.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

try:  # Shapely is a hard requirement, but degrade gracefully if missing.
    from shapely.geometry import (GeometryCollection, LineString, MultiPolygon,
                                  Polygon)
    from shapely.ops import split as _shapely_split
    from shapely.ops import unary_union
    from shapely.validation import explain_validity

    try:
        from shapely import make_valid as _make_valid
    except Exception:  # pragma: no cover - very old Shapely
        from shapely.validation import make_valid as _make_valid

    HAS_SHAPELY = True
except Exception:  # pragma: no cover - exercised only on broken installs
    HAS_SHAPELY = False
    _make_valid = None


TAU = 2.0 * math.pi


# ---------------------------------------------------------------------------
# Ring primitives
# ---------------------------------------------------------------------------
def normalize_ring(points, tol: float = 1e-9) -> list:
    """Return an ordered, duplicate-free, *open* ring of float ``(x, y)``.

    Invalid entries (``None``, non-numeric, NaN/inf) are dropped.  Consecutive
    duplicates and a repeated closing vertex are removed.
    """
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


def ring_area_perimeter(points) -> tuple:
    """Shoelace area and closed perimeter of a ring (drawing units)."""
    ring = normalize_ring(points)
    n = len(ring)
    if n < 3:
        return 0.0, 0.0
    area = 0.0
    perimeter = 0.0
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        area += x1 * y2 - x2 * y1
        perimeter += math.hypot(x2 - x1, y2 - y1)
    return abs(area) * 0.5, perimeter


def centroid(points) -> tuple:
    """Area centroid, falling back to the vertex average for degenerate rings."""
    ring = normalize_ring(points)
    n = len(ring)
    if n == 0:
        return 0.0, 0.0
    if n < 3:
        return (sum(p[0] for p in ring) / n, sum(p[1] for p in ring) / n)
    a = 0.0
    cx = 0.0
    cy = 0.0
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        cross = x1 * y2 - x2 * y1
        a += cross
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross
    if abs(a) < 1e-12:
        return (sum(p[0] for p in ring) / n, sum(p[1] for p in ring) / n)
    a *= 0.5
    return cx / (6.0 * a), cy / (6.0 * a)


def point_in_polygon(x: float, y: float, points) -> bool:
    """Ray-casting point-in-polygon test (boundary counts as inside)."""
    ring = normalize_ring(points)
    n = len(ring)
    if n < 3:
        return False
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]
        xj, yj = ring[j]
        # on-edge test
        dx, dy = xj - xi, yj - yi
        seg = math.hypot(dx, dy)
        if seg > 1e-12:
            t = ((x - xi) * dx + (y - yi) * dy) / (seg * seg)
            if 0.0 <= t <= 1.0:
                px, py = xi + t * dx, yi + t * dy
                if math.hypot(x - px, y - py) <= 1e-9:
                    return True
        if ((yi > y) != (yj > y)):
            x_cross = xi + (y - yi) * (xj - xi) / (yj - yi)
            if x < x_cross:
                inside = not inside
        j = i
    return inside


def compactness(area: float, perimeter: float) -> float:
    """Polsby-Popper compactness in ``[0, 1]`` (1 = perfect circle)."""
    if perimeter <= 1e-12 or area <= 0:
        return 0.0
    return max(0.0, min(1.0, 4.0 * math.pi * area / (perimeter * perimeter)))


# ---------------------------------------------------------------------------
# Shapely conversions
# ---------------------------------------------------------------------------
def to_polygon(points, holes=(), unit_scale: float = 1.0):
    """Build a valid Shapely polygon in **metres**, or ``None`` on failure.

    Invalid input is repaired with ``make_valid`` / ``buffer(0)``.  A
    ``MultiPolygon`` result collapses to its largest component so callers always
    receive a single polygon.
    """
    if not HAS_SHAPELY:
        return None
    ring = normalize_ring(points)
    if len(ring) < 3:
        return None
    s = float(unit_scale) if unit_scale else 1.0
    exterior = [(x * s, y * s) for x, y in ring]
    inner = []
    for hole in holes or ():
        h = normalize_ring(hole)
        if len(h) >= 3:
            inner.append([(x * s, y * s) for x, y in h])
    try:
        poly = Polygon(exterior, inner)
    except Exception:
        return None
    if not poly.is_valid:
        try:
            poly = _make_valid(poly)
        except Exception:
            try:
                poly = poly.buffer(0)
            except Exception:
                return None
    if isinstance(poly, MultiPolygon):
        poly = max(poly.geoms, key=lambda g: g.area) if poly.geoms else None
    elif isinstance(poly, GeometryCollection):
        polys = [g for g in poly.geoms if isinstance(g, Polygon)]
        poly = max(polys, key=lambda g: g.area) if polys else None
    if poly is None or poly.is_empty or poly.area <= 0:
        return None
    return poly


def polygon_to_ring(poly, unit_scale: float = 1.0) -> list:
    """Convert a Shapely polygon exterior back to an open ring in drawing units."""
    if poly is None or poly.is_empty:
        return []
    s = float(unit_scale) if unit_scale else 1.0
    coords = list(poly.exterior.coords)
    if len(coords) > 1 and coords[0] == coords[-1]:
        coords = coords[:-1]
    return normalize_ring([(x / s, y / s) for x, y in coords])


def _flatten(geometry) -> list:
    """Flatten any Shapely geometry into a list of simple geometries."""
    if geometry is None or getattr(geometry, "is_empty", True):
        return []
    if isinstance(geometry, (MultiPolygon, GeometryCollection)):
        out = []
        for part in geometry.geoms:
            out.extend(_flatten(part))
        return out
    return [geometry]


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
@dataclass
class ValidationResult:
    ok: bool = True
    status: str = "valid"                 # valid | warning | invalid
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    area_m2: float = 0.0
    perimeter_m: float = 0.0

    @property
    def message(self) -> str:
        parts = list(self.errors) + list(self.warnings)
        if not parts:
            return f"Valid polygon ({self.area_m2:.2f} m²)"
        head = "Invalid" if self.status == "invalid" else "Warning"
        return f"{head}: " + "; ".join(parts)


def validate_room(points, holes=(), unit_scale: float = 1.0,
                  min_area_m2: float = 0.0, max_area_m2: float = 5000.0,
                  min_compactness: float = 0.02) -> ValidationResult:
    """Validate a room ring and return structured diagnostics.

    Checks: minimum vertex count, duplicate vertices, zero area,
    self-intersection / invalid geometry, hole validity & containment,
    suspicious area, and a thin-outline heuristic.  ``errors`` make the room
    invalid; ``warnings`` keep it usable but flagged.
    """
    s = float(unit_scale) if unit_scale else 1.0
    raw = [(float(x), float(y)) for x, y in points
           if math.isfinite(float(x)) and math.isfinite(float(y))]
    if len(raw) > 1 and raw[0] == raw[-1]:
        raw = raw[:-1]                       # drop the conventional closing vertex
    ring = normalize_ring(points)
    errors = []
    warnings = []

    # duplicate vertices must be checked on the *raw* ring: normalize_ring
    # would silently remove them and hide the problem from the user.
    if len({(round(x, 9), round(y, 9)) for x, y in raw}) != len(raw):
        warnings.append("duplicate vertices detected")

    if len(ring) < 3:
        errors.append("fewer than 3 distinct vertices")
        return ValidationResult(False, "invalid", errors, warnings, 0.0, 0.0)

    raw_area, raw_perimeter = ring_area_perimeter(ring)
    area_m2 = raw_area * s * s
    perimeter_m = raw_perimeter * s

    if raw_area <= 1e-12:
        errors.append("zero-area polygon")
    elif min_area_m2 and area_m2 < min_area_m2:
        warnings.append(f"area {area_m2:.2f} m² below minimum {min_area_m2:.2f} m²")
    if max_area_m2 and area_m2 > max_area_m2:
        warnings.append(f"area {area_m2:.2f} m² above maximum {max_area_m2:.2f} m²")

    if perimeter_m > 0 and compactness(area_m2, perimeter_m) < min_compactness:
        warnings.append("outline is unusually thin")

    # topology
    if HAS_SHAPELY:
        try:
            poly = Polygon([(x * s, y * s) for x, y in ring])
            if not poly.is_valid:
                errors.append(f"self-intersecting or invalid geometry ({explain_validity(poly)})")
            elif poly.area <= 0:
                errors.append("zero-area polygon")
        except Exception as exc:  # pragma: no cover - defensive
            errors.append(f"invalid geometry ({exc})")
    else:  # pragma: no cover - only when Shapely missing
        warnings.append("topology checks unavailable (Shapely not installed)")

    # holes
    valid_holes = []
    for hole in holes or ():
        h = normalize_ring(hole)
        if len(h) < 3:
            warnings.append("ignored a hole with fewer than 3 vertices")
            continue
        h_area, _ = ring_area_perimeter(h)
        if h_area <= 1e-12:
            warnings.append("ignored a zero-area hole")
            continue
        if not all(point_in_polygon(x, y, ring) for x, y in h):
            warnings.append("a hole extends outside the room boundary")
            continue
        valid_holes.append(h)
    if HAS_SHAPELY and valid_holes:
        try:
            outer = Polygon([(x * s, y * s) for x, y in ring])
            for h in valid_holes:
                hp = Polygon([(x * s, y * s) for x, y in h])
                if not outer.contains(hp):
                    warnings.append("a hole is not fully contained in the room")
                elif any(Polygon([(x * s, y * s) for x, y in other]).intersects(hp)
                         for other in valid_holes if other is not h):
                    warnings.append("holes overlap")
        except Exception:  # pragma: no cover
            pass

    status = "invalid" if errors else ("warning" if warnings else "valid")
    return ValidationResult(not errors, status, errors, warnings, area_m2, perimeter_m)


def apply_validation(room, unit_scale: float = None, **kwargs) -> ValidationResult:
    """Validate ``room`` in place (status + warnings) and return the result."""
    scale = unit_scale if unit_scale is not None else getattr(room, "unit_scale", None)
    result = validate_room(room.points, getattr(room, "holes", ()),
                           unit_scale=scale or 1.0, **kwargs)
    room.status = result.status
    room.warnings = list(result.errors) + list(result.warnings)
    return result


# ---------------------------------------------------------------------------
# Overlap / duplicate suppression
# ---------------------------------------------------------------------------
def _as_polygon(value):
    """Accept a Shapely polygon or a ring/point list and return a polygon."""
    if value is None:
        return None
    if hasattr(value, "geom_type"):
        return value if not value.is_empty else None
    return to_polygon(value)


def iou(a, b) -> float:
    """Intersection-over-union of two polygons/rings in ``[0, 1]``."""
    pa, pb = _as_polygon(a), _as_polygon(b)
    if pa is None or pb is None:
        return 0.0
    if HAS_SHAPELY:
        try:
            inter = pa.intersection(pb).area
            union = pa.union(pb).area
            return inter / union if union > 0 else 0.0
        except Exception:
            pass
    # bounding-box fallback
    ax0, ay0, ax1, ay1 = pa.bounds
    bx0, by0, bx1, by1 = pb.bounds
    iw = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    ih = max(0.0, min(ay1, by1) - max(ay0, by0))
    inter = iw * ih
    area_a = max((ax1 - ax0) * (ay1 - ay0), 1e-12)
    area_b = max((bx1 - bx0) * (by1 - by0), 1e-12)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def overlap_ratio(a, b) -> float:
    """Fraction of the smaller polygon covered by the other."""
    pa, pb = _as_polygon(a), _as_polygon(b)
    if pa is None or pb is None or not HAS_SHAPELY:
        return 0.0
    try:
        inter = pa.intersection(pb).area
        smaller = min(pa.area, pb.area)
        return inter / smaller if smaller > 0 else 0.0
    except Exception:
        return 0.0


def dedupe_polygons(polys, iou_threshold: float = 0.70,
                    containment: float = 0.98) -> tuple:
    """Split polygons into ``(unique, duplicates)``.

    A polygon is a duplicate when its IoU with an already-kept polygon exceeds
    ``iou_threshold`` or when it is almost entirely contained in one.  The
    original order is preserved and the first occurrence wins.
    ``duplicates`` is a list of ``(duplicate, kept_index)`` pairs.
    """
    unique = []
    duplicates = []
    for poly in polys:
        candidate = _as_polygon(poly)
        if candidate is None:
            continue
        matched = None
        for idx, kept in enumerate(unique):
            kept_poly = _as_polygon(kept)
            if kept_poly is None:
                continue
            # cheap bbox reject
            ax0, ay0, ax1, ay1 = candidate.bounds
            bx0, by0, bx1, by1 = kept_poly.bounds
            if ax1 < bx0 or bx1 < ax0 or ay1 < by0 or by1 < ay0:
                continue
            if iou(candidate, kept_poly) >= iou_threshold:
                matched = idx
                break
            if overlap_ratio(candidate, kept_poly) >= containment:
                matched = idx
                break
        if matched is None:
            unique.append(poly)
        else:
            duplicates.append((poly, matched))
    return unique, duplicates


# ---------------------------------------------------------------------------
# Confidence
# ---------------------------------------------------------------------------
# Base confidence per detection method.  These are *documented heuristics*, not
# measured probabilities; methods that cannot justify a score return ``None``.
METHOD_CONFIDENCE = {
    "manual": 1.00,
    "Magic Fill": 0.90,
    "HATCH/Closed boundary": 0.95,
    "Space/room outlines": 0.95,
    "Polygonized walls": 0.85,
    "Graph MCB": 0.75,
    "Raster connected components": 0.55,
    "AI-YOLOv8-seg": 0.50,
}


def heuristic_confidence(method: str, area: float, perimeter: float,
                         anchored: bool = False):
    """Blend a method's base confidence with a shape-quality factor.

    Returns ``None`` when the method is unknown so callers never invent a
    number for a detector that cannot justify one.
    """
    base = METHOD_CONFIDENCE.get(method)
    if base is None:
        return None
    c = compactness(area, perimeter)
    # A perfect shape keeps ~the method base; degenerate slivers lose up to 30%.
    score = base * (0.70 + 0.30 * c)
    if anchored:
        score += 0.03
    return round(max(0.0, min(1.0, score)), 3)


# ---------------------------------------------------------------------------
# Snapping
# ---------------------------------------------------------------------------
@dataclass
class SnapResult:
    x: float
    y: float
    kind: str = "none"          # endpoint | room | midpoint | intersection | extended | none

    @property
    def label(self) -> str:
        return {
            "endpoint": "Endpoint",
            "room": "Room vertex",
            "midpoint": "Midpoint",
            "intersection": "Intersection",
            "nearest": "Nearest",
            "extended": "Extended intersection",
            "none": "Free",
        }.get(self.kind, self.kind)

    def __bool__(self):
        return self.kind != "none"


def _segment_intersection(a, b, c, d):
    """Infinite-line intersection of segments AB and CD, or ``None``."""
    ax, ay = a
    bx, by = b
    cx, cy = c
    dx, dy = d
    r_x, r_y = bx - ax, by - ay
    s_x, s_y = dx - cx, dy - cy
    den = r_x * s_y - r_y * s_x
    scale = math.hypot(r_x, r_y) * math.hypot(s_x, s_y)
    if abs(den) < 1e-9 * max(scale, 1e-12):
        return None  # parallel / collinear
    t = ((cx - ax) * s_y - (cy - ay) * s_x) / den
    u = ((cx - ax) * r_y - (cy - ay) * r_x) / den
    return ax + t * r_x, ay + t * r_y, t, u


def segment_intersection_point(a, b, c, d, eps: float = 1e-9):
    """True intersection point of segments AB and CD, or ``None``.

    Unlike :func:`_segment_intersection` this returns a point only when the
    crossing lies **inside both** segments, so a wall intersection that is not
    an endpoint of either wall is still found while the extensions of parallel
    or non-overlapping walls are ignored.
    """
    hit = _segment_intersection(a, b, c, d)
    if hit is None:
        return None
    x, y, t, u = hit
    if -eps <= t <= 1 + eps and -eps <= u <= 1 + eps:
        return (x, y)
    return None


def nearest_point_on_segment(p, a, b, eps: float = 1e-12):
    """Perpendicular projection of ``p`` onto segment AB, or ``None``.

    Returns ``None`` when the projection falls outside the segment, so the
    cursor never snaps to a point on the infinite extension of a wall.
    """
    ax, ay = float(a[0]), float(a[1])
    bx, by = float(b[0]), float(b[1])
    px, py = float(p[0]), float(p[1])
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    if length2 <= eps:
        return None
    t = ((px - ax) * dx + (py - ay) * dy) / length2
    if t < 0.0 or t > 1.0:
        return None
    return (ax + t * dx, ay + t * dy)


# Priority used when several candidates are within tolerance.  Lower wins.
# Endpoint > room vertex > intersection > midpoint > nearest, matching the
# requested AutoCAD-like ordering; callers may override it per call.
SNAP_PRIORITY = {
    "endpoint": 0,
    "room": 1,
    "intersection": 2,
    "midpoint": 3,
    "nearest": 4,
    "extended": 5,
}


def _best_intersection(A, B, near, p, tol, require_inside):
    """Closest intersection of A/B to ``p`` within ``tol``.

    ``require_inside`` restricts to intersections that fall inside both
    segments; otherwise the infinite-line intersection is accepted.
    """
    hit = _segment_intersection(A[0], A[1], B[0], B[1])
    if hit is None:
        return None
    x, y, t, u = hit
    if require_inside and not (-1e-9 <= t <= 1 + 1e-9 and -1e-9 <= u <= 1 + 1e-9):
        return None
    dist = math.hypot(x - p[0], y - p[1])
    if dist <= tol and dist < near[0]:
        near[0] = dist
        return (x, y)
    return None


def compute_snap(x: float, y: float, tol: float, vertices=None, segments=None,
                 room_vertices=None, use_vertices: bool = True,
                 use_midpoints: bool = True, use_intersections: bool = True,
                 use_extended: bool = True, use_rooms: bool = True,
                 use_nearest: bool = False, priority=None,
                 intersections=None) -> SnapResult:
    """Find the best snap point near ``(x, y)``.

    Candidates are ranked by ``priority`` (default :data:`SNAP_PRIORITY`:
    endpoint > room vertex > intersection > midpoint > nearest) and, within the
    same rank, by distance.  ``use_nearest`` is opt-in so existing callers that
    only want the discrete snap modes keep their behaviour.  Returns a
    ``SnapResult`` with ``kind == "none"`` when nothing is within ``tol``.
    """
    p = (float(x), float(y))
    tol = max(float(tol), 0.0)
    ranks = dict(SNAP_PRIORITY)
    if priority:
        ranks.update(priority)
    best = SnapResult(x, y, "none")
    best_key = None

    def consider(px, py, kind):
        nonlocal best, best_key
        d = math.hypot(px - p[0], py - p[1])
        if d > tol:
            return
        key = (ranks.get(kind, 99), d)
        if best_key is None or key < best_key:
            best = SnapResult(px, py, kind)
            best_key = key

    verts = [tuple(v[:2]) for v in (vertices or ()) if v is not None]
    rooms = [tuple(v[:2]) for v in (room_vertices or ()) if v is not None]
    segs = [(tuple(s[0][:2]), tuple(s[1][:2])) for s in (segments or ())
            if s and len(s) >= 2]

    if use_vertices:
        for vx, vy in verts:
            consider(vx, vy, "endpoint")
    if use_rooms:
        for vx, vy in rooms:
            consider(vx, vy, "room")
    if use_midpoints:
        for (ax, ay), (bx, by) in segs:
            consider((ax + bx) * 0.5, (ay + by) * 0.5, "midpoint")

    if use_intersections:
        # Pre-computed intersections (from SnapIndex) come first; otherwise
        # intersect the nearby segments pairwise.
        if intersections:
            for hx, hy in intersections:
                consider(hx, hy, "intersection")
        elif len(segs) >= 2:
            for i in range(len(segs)):
                for j in range(i + 1, len(segs)):
                    hit = segment_intersection_point(segs[i][0], segs[i][1],
                                                     segs[j][0], segs[j][1])
                    if hit is not None:
                        consider(hit[0], hit[1], "intersection")

    if use_nearest and segs:
        for a, b in segs:
            hit = nearest_point_on_segment(p, a, b)
            if hit is not None:
                consider(hit[0], hit[1], "nearest")

    if use_extended and best.kind == "none" and len(segs) >= 2:
        near = [tol + 1e-12]
        found = None
        for i in range(len(segs)):
            for j in range(i + 1, len(segs)):
                hit = _best_intersection(segs[i], segs[j], near, p, tol, False)
                if hit is not None:
                    found = hit
        if found is not None:
            best = SnapResult(found[0], found[1], "extended")

    return best


class SnapIndex:
    """Spatially indexed snap candidates, built once per drawing load.

    Three products are produced from the segment list:

    * ``vertices`` / ``midpoints`` — every segment endpoint and midpoint,
      de-duplicated, stored in a uniform point grid so a cursor query only
      visits the cells around the cursor.
    * ``intersections`` — every *true* crossing point (inside both segments).
    * ``_seg_grid`` — segment ids per grid cell, for :meth:`segments_near`.

    Intersections are found with an **x-sweep** instead of an all-pairs scan.
    Segments are visited in order of their minimum x.  A segment joins an
    *active set* when the sweep reaches it and leaves after its maximum x.  A
    newly opened segment is only tested against segments that are already
    active — so they overlap it in x — and only against those whose y-range
    overlaps its own, because the active set is bucketed by y.  Every pair is
    therefore tested exactly once, when the later of the two opens, and never
    when the two are disjoint in x or in y.

    Complexity is ``O(n log n + n * B + C)`` for ``n`` segments, ``B`` y-buckets
    spanned by one segment, and ``C`` candidate pairs that overlap in both axes.
    ``C`` is proportional to the number of pairs that can actually intersect,
    which is the best any intersection algorithm can achieve because every real
    crossing has to be reported.

    The previous implementation intersected every pair of segments sharing a
    cell of a 64x64 uniform grid.  A segment spanning the whole drawing joined
    all ~4096 cells and was compared against every other long segment in each of
    them, so the cost grew with the *square* of the number of long segments even
    when none of them crossed — 800 parallel axis lines took ~45 s.  The sweep
    makes that case linear.

    Deliberate limitations
    ----------------------
    * Collinear overlapping segments yield **no** intersection point, because
      :func:`segment_intersection_point` rejects parallel/collinear pairs.  This
      preserves the existing snapping contract: an overlap has no single
      crossing to snap to, and both of its ends are already vertex candidates.
    * A drawing whose long segments all cross each other has a genuinely
      quadratic number of intersections.  That cost is inherent to the result,
      not to the algorithm.
    * ``_seg_grid`` buckets a segment by the cells its bounding box covers,
      unless that box exceeds ``_MAX_BBOX_CELLS``; then the cells its *line*
      actually crosses are used.  This keeps the segment grid linear in the
      segment count rather than quadratic for drawing-wide lines, and it is
      also more accurate: ``segments_near`` should not report a segment whose
      box overlaps the cursor but whose line does not pass nearby.
    """

    #: Above this many grid cells, index a segment by the cells its line
    #: crosses instead of every cell in its bounding box.
    _MAX_BBOX_CELLS = 64

    #: Upper bound on the number of y-buckets used by the intersection sweep.
    #: Bounds the work per segment to this many bucket touches.
    _MAX_Y_BUCKETS = 512

    def __init__(self, segments=None, cell_size: float = 1.0):
        self.cell = max(float(cell_size), 1e-9)
        self.segments = []
        self.vertices = []
        self.midpoints = []
        self.intersections = []
        self._seg_grid = {}
        self._point_grid = {}
        self._build(segments or [])

    # -- helpers -----------------------------------------------------------
    def _key(self, x, y):
        return (int(math.floor(x / self.cell)), int(math.floor(y / self.cell)))

    def _add_point(self, store, point):
        store.append(point)
        self._point_grid.setdefault(self._key(*point), []).append(
            (store, len(store) - 1))

    # -- construction ------------------------------------------------------
    def _build(self, segments):
        segs = []
        for s in segments:
            try:
                a = (float(s[0][0]), float(s[0][1]))
                b = (float(s[1][0]), float(s[1][1]))
            except (TypeError, ValueError, IndexError):
                continue
            # NaN/inf would poison every grid key and comparison downstream.
            if not all(math.isfinite(v) for v in a + b):
                continue
            if a != b:
                segs.append((a, b))
        self.segments = segs
        if not segs:
            return
        self._build_segment_grid(segs)
        self._build_intersections(segs)
        self._build_vertices(segs)

    def _cells_for_bbox(self, a, b):
        """Grid cells that should reference segment AB."""
        x0, x1 = sorted((a[0], b[0]))
        y0, y1 = sorted((a[1], b[1]))
        gx0, gy0 = self._key(x0, y0)
        gx1, gy1 = self._key(x1, y1)
        if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) <= self._MAX_BBOX_CELLS:
            for cx in range(gx0, gx1 + 1):
                for cy in range(gy0, gy1 + 1):
                    yield (cx, cy)
            return
        yield from self._line_cells(a, b)

    def _line_cells(self, a, b):
        """Grid cells crossed by segment AB (Amanatides-Woo traversal).

        Visits ``O(|dcx| + |dcy|)`` cells rather than the ``O(|dcx| * |dcy|)``
        of the bounding box, so a drawing-wide diagonal costs ~64 cells instead
        of ~4096.
        """
        cell = self.cell
        cx, cy = self._key(a[0], a[1])
        tx, ty = self._key(b[0], b[1])
        dx, dy = b[0] - a[0], b[1] - a[1]
        step_x = 1 if dx > 0 else -1
        step_y = 1 if dy > 0 else -1
        if dx != 0:
            boundary = (cx + (1 if dx > 0 else 0)) * cell
            t_max_x = (boundary - a[0]) / dx
            t_delta_x = abs(cell / dx)
        else:
            t_max_x = t_delta_x = float("inf")
        if dy != 0:
            boundary = (cy + (1 if dy > 0 else 0)) * cell
            t_max_y = (boundary - a[1]) / dy
            t_delta_y = abs(cell / dy)
        else:
            t_max_y = t_delta_y = float("inf")
        yield (cx, cy)
        for _ in range(abs(tx - cx) + abs(ty - cy) + 2):
            if (cx, cy) == (tx, ty):
                return
            if t_max_x < t_max_y:
                t_max_x += t_delta_x
                cx += step_x
            else:
                t_max_y += t_delta_y
                cy += step_y
            yield (cx, cy)
        if (cx, cy) != (tx, ty):        # float drift guard: always reach the end
            yield (tx, ty)

    def _build_segment_grid(self, segs):
        """One pass, one storage: cell -> segment ids."""
        grid = self._seg_grid
        for idx, (a, b) in enumerate(segs):
            # Both the rectangular and line-traversal paths yield each cell
            # once. Avoid allocating a temporary set for every segment: real
            # building DXFs can contain tens of thousands of short entities.
            for key in self._cells_for_bbox(a, b):
                grid.setdefault(key, []).append(idx)

    def _build_intersections(self, segs):
        """All true crossing points, via an x-sweep with a y-bucketed active set."""
        n = len(segs)
        if n < 2:
            return
        xlo = [0.0] * n
        xhi = [0.0] * n
        ylo = [0.0] * n
        yhi = [0.0] * n
        for i, (a, b) in enumerate(segs):
            xlo[i], xhi[i] = (a[0], b[0]) if a[0] <= b[0] else (b[0], a[0])
            ylo[i], yhi[i] = (a[1], b[1]) if a[1] <= b[1] else (b[1], a[1])

        y_origin = min(ylo)
        y_span = max(max(yhi) - y_origin, 1e-12)
        # Bucket height: the median segment height keeps typical segments inside
        # one or two buckets, while the floor stops a drawing full of tiny
        # segments from giving a few long segments thousands of buckets each.
        heights = sorted(yhi[i] - ylo[i] for i in range(n))
        bucket = max(heights[n // 2], y_span / self._MAX_Y_BUCKETS, 1e-12)

        def buckets(lo, hi):
            first = int(math.floor((lo - y_origin) / bucket))
            last = int(math.floor((hi - y_origin) / bucket))
            return range(first, last + 1)

        # Opens sort before closes at the same x, so two segments that only
        # touch at a shared vertical edge are still compared.
        events = [(xlo[i], 0, i) for i in range(n)]
        events.extend((xhi[i], 1, i) for i in range(n))
        events.sort()

        active = {}         # y-bucket -> list of active segment ids
        found = {}          # rounded point -> exact point (deterministic dedup)
        for _x, kind, i in events:
            span = buckets(ylo[i], yhi[i])
            if kind == 0:
                seen = set()        # a pair may share several y-buckets
                for key in span:
                    for j in active.get(key, ()):
                        if j in seen:
                            continue
                        seen.add(j)
                        hit = segment_intersection_point(
                            segs[i][0], segs[i][1], segs[j][0], segs[j][1])
                        if hit is None:
                            continue
                        rounded = (round(hit[0], 9), round(hit[1], 9))
                        if rounded not in found:
                            found[rounded] = hit
                for key in span:
                    active.setdefault(key, []).append(i)
            else:
                for key in span:
                    members = active.get(key)
                    if members is None:
                        continue
                    try:
                        members.remove(i)
                    except ValueError:
                        pass
                    if not members:
                        del active[key]

        for rounded in sorted(found):
            self._add_point(self.intersections, found[rounded])

    def _build_vertices(self, segs):
        seen = set()
        for a, b in segs:
            for v in (a, b):
                key = (round(v[0], 9), round(v[1], 9))
                if key in seen:
                    continue
                seen.add(key)
                self._add_point(self.vertices, v)
            mid = ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5)
            key = (round(mid[0], 9), round(mid[1], 9))
            if key not in seen:
                self._add_point(self.midpoints, mid)

    # -- query -------------------------------------------------------------
    def _span(self, tol):
        return max(1, int(math.ceil(float(tol) / self.cell)))

    def query(self, x, y, tol):
        """Vertices / midpoints / intersections inside the cells near (x, y)."""
        if not self._point_grid:
            return [], [], []
        span = self._span(tol)
        cx, cy = self._key(x, y)
        verts, mids, hits = [], [], []
        for gx in range(cx - span, cx + span + 1):
            for gy in range(cy - span, cy + span + 1):
                for store, index in self._point_grid.get((gx, gy), ()):
                    if store is self.vertices:
                        verts.append(self.vertices[index])
                    elif store is self.midpoints:
                        mids.append(self.midpoints[index])
                    else:
                        hits.append(self.intersections[index])
        return verts, mids, hits

    def segments_near(self, x, y, tol):
        """Segments whose bounding box is within ``tol`` of the cursor."""
        if not self._seg_grid:
            return []
        span = self._span(tol)
        cx, cy = self._key(x, y)
        found, seen = [], set()
        for gx in range(cx - span, cx + span + 1):
            for gy in range(cy - span, cy + span + 1):
                for index in self._seg_grid.get((gx, gy), ()):
                    if index in seen:
                        continue
                    seen.add(index)
                    found.append(self.segments[index])
        return found


def orthogonal_point(anchor, x: float, y: float) -> tuple:
    """Constrain ``(x, y)`` to the horizontal or vertical axis through ``anchor``."""
    ax, ay = anchor
    if abs(x - ax) >= abs(y - ay):
        return x, ay
    return ax, y


# ---------------------------------------------------------------------------
# Gap detection & repair
# ---------------------------------------------------------------------------
@dataclass
class Gap:
    a: tuple
    b: tuple
    width: float
    kind: str = "end-end"       # end-end | end-wall

    @property
    def midpoint(self) -> tuple:
        return ((self.a[0] + self.b[0]) * 0.5, (self.a[1] + self.b[1]) * 0.5)


def _key(point, digits: int = 6):
    return (round(point[0], digits), round(point[1], digits))


def _point_segment_distance(p, a, b):
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    seg2 = dx * dx + dy * dy
    if seg2 <= 1e-18:
        return math.hypot(p[0] - ax, p[1] - ay), 0.0
    t = max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / seg2))
    px, py = ax + t * dx, ay + t * dy
    return math.hypot(p[0] - px, p[1] - py), t


def find_gaps(lines_m, max_gap_m: float, min_piece_m: float = 0.25) -> list:
    """Detect small gaps between wall pieces, in metres.

    Only *free* endpoints (degree 1) of pieces at least ``min_piece_m`` long are
    considered, so tiny drafting slivers do not generate noise.  Two kinds are
    reported: ``end-end`` (two free ends facing each other) and ``end-wall`` (a
    free end close to another wall's interior).  Results are sorted by width.
    """
    pieces = []
    for seg in lines_m or ():
        try:
            a = (float(seg[0][0]), float(seg[0][1]))
            b = (float(seg[1][0]), float(seg[1][1]))
        except (TypeError, ValueError, IndexError):
            continue
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        if length >= min_piece_m:
            pieces.append((a, b, length))
    if not pieces or max_gap_m <= 0:
        return []

    counts = {}
    for a, b, _ in pieces:
        counts[_key(a)] = counts.get(_key(a), 0) + 1
        counts[_key(b)] = counts.get(_key(b), 0) + 1

    free_ends = []
    for idx, (a, b, _) in enumerate(pieces):
        for end in (a, b):
            if counts.get(_key(end), 0) == 1:
                free_ends.append((end, idx))

    gaps = []
    seen = set()
    for i, (p, pi) in enumerate(free_ends):
        for j in range(i + 1, len(free_ends)):
            q, pj = free_ends[j]
            if pi == pj:
                continue
            width = math.hypot(q[0] - p[0], q[1] - p[1])
            if 0 < width <= max_gap_m:
                key = tuple(sorted([_key(p), _key(q)]))
                if key not in seen:
                    seen.add(key)
                    gaps.append(Gap(p, q, width, "end-end"))

    # end -> wall interior
    for p, pi in free_ends:
        for idx, (a, b, _) in enumerate(pieces):
            if idx == pi:
                continue
            dist, t = _point_segment_distance(p, a, b)
            if 0.05 < dist <= max_gap_m and 0.05 < t < 0.95:
                foot = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
                key = tuple(sorted([_key(p), _key(foot)]))
                if key not in seen:
                    seen.add(key)
                    gaps.append(Gap(p, foot, dist, "end-wall"))

    gaps.sort(key=lambda g: g.width)
    return gaps


def bridge_geometries(gaps) -> list:
    """Turn gaps into Shapely ``LineString`` bridges (metres)."""
    if not HAS_SHAPELY:
        return []
    out = []
    for gap in gaps or ():
        try:
            out.append(LineString([gap.a, gap.b]))
        except Exception:
            continue
    return out


# ---------------------------------------------------------------------------
# Merge / split
# ---------------------------------------------------------------------------
def merge_polygons(polys, max_gap_m: float = 0.30) -> tuple:
    """Merge polygons into one, bridging gaps up to ``max_gap_m``.

    Returns ``(polygon, reason)``.  On success ``reason`` is empty.  When the
    polygons cannot be joined into a single component the original inputs are
    left untouched and ``polygon`` is ``None`` with an explanatory reason.
    """
    if not HAS_SHAPELY:
        return None, "Shapely is not installed"
    prepared = [_as_polygon(p) for p in polys or ()]
    prepared = [p for p in prepared if p is not None]
    if len(prepared) < 2:
        return None, "select at least two valid rooms to merge"

    def _single(geom):
        parts = [g for g in _flatten(geom) if g.geom_type == "Polygon"]
        if len(parts) == 1:
            return parts[0]
        return None

    try:
        merged = unary_union(prepared)
    except Exception as exc:
        return None, f"union failed: {exc}"
    single = _single(merged)
    if single is not None:
        return single, ""

    if max_gap_m <= 0:
        return None, "rooms do not touch (gap bridging disabled)"
    # progressive buffering to close small gaps, then shrink back
    for factor in (0.5, 1.0, 1.5):
        pad = max_gap_m * factor
        try:
            grown = unary_union([p.buffer(pad, join_style=2) for p in prepared])
            shrunk = grown.buffer(-pad, join_style=2)
        except Exception:
            continue
        single = _single(shrunk)
        if single is not None and single.area > 0:
            return single, ""
    return None, f"rooms are farther apart than {max_gap_m:.2f} m"


def split_polygon(poly, axis: str = "x", value: float = None,
                  min_area_m2: float = 0.25) -> tuple:
    """Split a polygon by an axis-aligned line through it.

    Returns ``(parts, reason)`` where ``parts`` is a list of polygons (metres).
    Requires at least two resulting pieces each above ``min_area_m2``; otherwise
    returns ``(None, reason)`` and the caller keeps the original room.
    """
    if not HAS_SHAPELY:
        return None, "Shapely is not installed"
    target = _as_polygon(poly)
    if target is None:
        return None, "invalid room geometry"
    minx, miny, maxx, maxy = target.bounds
    if axis not in ("x", "y"):
        return None, "axis must be 'x' or 'y'"
    if value is None:
        value = (minx + maxx) * 0.5 if axis == "x" else (miny + maxy) * 0.5
    pad = max(maxx - minx, maxy - miny, 1.0) + 1.0
    if axis == "x":
        line = LineString([(value, miny - pad), (value, maxy + pad)])
    else:
        line = LineString([(minx - pad, value), (maxx + pad, value)])
    try:
        result = _shapely_split(target, line)
    except Exception as exc:
        return None, f"split failed: {exc}"
    parts = [g for g in _flatten(result) if g.geom_type == "Polygon"]
    parts = [g for g in parts if g.area >= min_area_m2]
    if len(parts) < 2:
        return None, f"split would create pieces smaller than {min_area_m2:.2f} m²"
    return parts, ""
