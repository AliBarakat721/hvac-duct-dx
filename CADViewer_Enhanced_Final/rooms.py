"""Robust room detection from explicit CAD boundaries and wall linework.

All geometry (ring normalisation, area/perimeter, validation, IoU dedupe,
confidence) is delegated to :mod:`geometry_engine`, the single source of truth.
Coordinates are converted to metres before topology and area calculations; the
returned :class:`core.Room` objects store rings in drawing units together with
their ``unit_scale`` so measurements stay correct downstream.
"""
from collections import Counter

try:
    from .core import Room
    from .geometry_engine import (apply_validation, centroid, compactness,
                                  dedupe_polygons, heuristic_confidence, iou,
                                  normalize_ring, point_in_polygon,
                                  ring_area_perimeter)
except ImportError:  # pragma: no cover - direct-script compatibility
    from core import Room
    from geometry_engine import (apply_validation, centroid, compactness,
                                 dedupe_polygons, heuristic_confidence, iou,
                                 normalize_ring, point_in_polygon,
                                 ring_area_perimeter)


def _dedupe_points(points, tol=1e-10):
    """Backward-compatible alias for :func:`geometry_engine.normalize_ring`."""
    return normalize_ring(points, tol)


def area_perimeter(points):
    return ring_area_perimeter(points)


def _confidence_for(method, area, perimeter, anchored=False):
    """Map a human-readable detection method to a documented confidence score."""
    if not method:
        return None
    low = method.lower()
    if "magic" in low:
        key = "Magic Fill"
    elif "hatch" in low or "closed" in low:
        key = "HATCH/Closed boundary"
    elif "space" in low or "room outline" in low:
        key = "Space/room outlines"
    elif "wall" in low or "polygoniz" in low:
        key = "Polygonized walls"
    elif "graph" in low:
        key = "Graph MCB"
    elif "raster" in low:
        key = "Raster connected components"
    elif "ai" in low or "yolo" in low:
        key = "AI-YOLOv8-seg"
    else:
        return None
    return heuristic_confidence(key, area, perimeter, anchored=anchored)


def _finalize_rooms(rooms, method, scale, min_area=0.0, anchored=False):
    """Attach unit scale, validation status and confidence to detected rooms."""
    for room in rooms:
        room.unit_scale = scale
        if room.confidence is None:
            area, perimeter = area_perimeter(room.points)
            area_m2, perimeter_m = area * scale * scale, perimeter * scale
            room.confidence = _confidence_for(method, area_m2, perimeter_m, anchored)
        apply_validation(room, unit_scale=scale, min_area_m2=min_area,
                         max_area_m2=5000.0)
    return rooms


def drawing_diagnostics(drawing):
    counts, layers = Counter(), {}
    for item in drawing.polylines:
        counts[item.entity_type] += 1
        info = layers.setdefault(item.layer, {"entities": 0, "closed": 0, "hatch": 0, "vertices": 0})
        info["entities"] += 1
        info["closed"] += int(item.closed)
        info["hatch"] += int(item.source == "HATCH")
        info["vertices"] += len(item.points)
    return {"total_geometry": len(drawing.polylines), "texts": len(drawing.texts),
            "types": dict(counts), "layers": layers}


def _flatten(geometry):
    if geometry is None or geometry.is_empty:
        return []
    if geometry.geom_type in ("Polygon", "LineString"):
        return [geometry]
    return [part for child in geometry.geoms for part in _flatten(child)]


def _clean_polygon(poly):
    if poly is None or poly.is_empty:
        return []
    if not poly.is_valid:
        try:
            from shapely import make_valid
            poly = make_valid(poly)
        except (ImportError, AttributeError):
            poly = poly.buffer(0)
    return [g for g in _flatten(poly)
            if g.geom_type == "Polygon" and not g.is_empty and g.area > 1e-8 and g.is_valid]


def _make_polygon(points):
    from shapely.geometry import Polygon
    pts = _dedupe_points(points)
    if len(pts) < 3:
        return None
    try:
        poly = Polygon(pts)
        if poly.is_empty or poly.area <= 1e-8:
            return None
        return poly
    except (ValueError, TypeError):
        return None


def _evaluate_candidates(candidates, min_area, report, prefix=""):
    """Repair and filter candidate polygons; all measurements are in m/metres²."""
    accepted = []
    for candidate in candidates:
        parts = _clean_polygon(candidate)
        if not parts:
            report["rejected"][f"{prefix}invalid polygon"] += 1
            continue
        for poly in parts:
            area, perimeter = poly.area, poly.length
            if area < max(float(min_area), 0.0):
                report["rejected"][f"{prefix}below minimum area"] += 1
                continue
            if perimeter <= 1e-9 or area <= 1e-9:
                report["rejected"][f"{prefix}degenerate geometry"] += 1
                continue
            # Dimensionless Polsby-Popper compactness (1.0 for a circle).
            # This avoids the old area/perimeter threshold, which changed with
            # drawing scale and rejected valid small/elongated rooms.
            if compactness(area, perimeter) < 0.08:
                report["rejected"][f"{prefix}low compactness"] += 1
                continue
            if poly.minimum_clearance < 0.015 and area < max(float(min_area) * 2.0, 0.5):
                report["rejected"][f"{prefix}tiny fragment / low clearance"] += 1
                continue
            accepted.append(poly)
    return accepted


def _wall_candidates(lines, gap_m, snap_m):
    """Build enclosed spaces from linework. Returns polygons and method name."""
    from shapely import set_precision
    from shapely.geometry import box
    from shapely.ops import polygonize, unary_union

    if not lines:
        return [], "none"
    prepared = [set_precision(line, snap_m) for line in lines]
    merged = unary_union(prepared)
    if merged.is_empty:
        return [], "none"
    if gap_m > 0:
        minx, miny, maxx, maxy = merged.bounds
        diagonal = max(((maxx-minx)**2 + (maxy-miny)**2)**0.5, 1.0)
        walls = merged.buffer(gap_m / 2.0, join_style="mitre")
        margin = max(diagonal * 0.15, gap_m * 2.0, 0.5)
        study = box(minx-margin, miny-margin, maxx+margin, maxy+margin)
        free = study.difference(walls)
        candidates = [g for g in _flatten(free) if g.geom_type == "Polygon"
                      and not g.boundary.intersects(study.boundary)]
        return candidates, "Wall free-space"
    return list(polygonize(merged)), "Polygonized walls"


def detect_rooms(drawing, layers, gap=0.0, min_area=1.0, snap_tol=None):
    """Detect rooms from closed boundaries first, then fall back to wall linework.

    ``gap`` and ``snap_tol`` are drawing units; ``min_area`` is m².
    If every explicit boundary is rejected, wall polygonization is attempted
    even when closed polylines were present. Per-run diagnostics are exposed
    through ``detect_rooms.last_report``.
    """
    from shapely.geometry import LineString

    scale = float(drawing.unit_scale or 1.0)
    if scale <= 0:
        scale = 1.0
    selected = [p for p in drawing.polylines if p.layer in layers and len(p.points) >= 2]
    report = {"selected_entities": len(selected), "direct_candidates": 0,
              "wall_candidates": 0, "accepted_direct": 0, "accepted_wall": 0,
              "accepted": 0, "rejected": Counter(), "method": "none",
              "fallback_attempted": False}
    detect_rooms.last_report = report
    if not selected:
        report["rejected"]["no selected geometry"] += 1
        report["rejected"] = dict(report["rejected"])
        return []

    direct, lines = [], []
    for item in selected:
        pts = _dedupe_points([(float(x) * scale, float(y) * scale) for x, y in item.points])
        if item.closed or item.source == "HATCH":
            poly = _make_polygon(pts)
            if poly is None:
                report["rejected"]["invalid/insufficient closed boundary points"] += 1
            else:
                parts = _clean_polygon(poly)
                if not parts:
                    report["rejected"]["invalid polygon after repair"] += 1
                else:
                    direct.extend(parts)
        if len(pts) >= 2:
            try:
                line = LineString(pts)
                if line.is_valid and line.length > 1e-8:
                    lines.append(line)
            except (ValueError, TypeError):
                report["rejected"]["invalid line geometry"] += 1

    report["direct_candidates"] = len(direct)
    direct_accepted = _evaluate_candidates(direct, min_area, report, "direct: ")
    report["accepted_direct"] = len(direct_accepted)

    # Run wall analysis if there are no accepted explicit rooms. This is the
    # key fallback: the presence of closed but irrelevant outlines must not
    # suppress detection from the selected wall linework.
    accepted = list(direct_accepted)
    if not accepted:
        report["fallback_attempted"] = True
        if lines:
            merged_bounds = [line.bounds for line in lines]
            minx = min(b[0] for b in merged_bounds); miny = min(b[1] for b in merged_bounds)
            maxx = max(b[2] for b in merged_bounds); maxy = max(b[3] for b in merged_bounds)
            diagonal = max(((maxx-minx)**2 + (maxy-miny)**2)**0.5, 1.0)
            gap_m = max(0.0, float(gap) * scale)
            if snap_tol is None:
                snap_m = max(min(gap_m / 10.0, diagonal * 1e-4), diagonal * 1e-7, 1e-5)
            else:
                snap_m = max(float(snap_tol) * scale, 1e-7)
            wall, method = _wall_candidates(lines, gap_m, snap_m)
            report["wall_candidates"] = len(wall)
            report["method"] = method
            wall_accepted = _evaluate_candidates(wall, min_area, report, "wall: ")
            report["accepted_wall"] = len(wall_accepted)
            accepted = wall_accepted
    else:
        report["method"] = "HATCH/Closed boundary"

    unique, duplicates = dedupe_polygons(
        sorted(accepted, key=lambda p: p.area, reverse=True))
    report["rejected"]["duplicate/overlapping boundary"] += len(duplicates)

    out = [Room(points=[(float(x / scale), float(y / scale))
                        for x, y in list(poly.exterior.coords)[:-1]],
                source=report["method"], unit_scale=scale) for poly in unique]
    for text in drawing.texts:
        label = text.text.strip()
        if not label:
            continue
        x, y = text.x * scale, text.y * scale
        for room in out:
            if point_in_polygon(x, y, [(px*scale, py*scale) for px, py in room.points]):
                room.name = (room.name + " " + label).strip()
                break
    out.sort(key=lambda room: (-round(centroid(room.points)[1], 1), centroid(room.points)[0]))
    for index, room in enumerate(out, 1):
        if not room.name:
            room.name = f"Room {index}"
    _finalize_rooms(out, report["method"], scale, min_area)
    report["accepted"] = len(out)
    report["rejected"] = dict(report["rejected"])
    return out


detect_rooms.last_report = {}


# ---------------------------------------------------------------------------
# Magic Fill: extract one room by clicking inside it
# ---------------------------------------------------------------------------
_magic_cache = {}


def _bridge_gaps(merged, gap_m):
    """Close door-sized openings by adding straight segments between loose ends.

    Every dangling line end (degree 1) is joined to other dangling ends within
    ``gap_m``; if it has none nearby, to the nearest point on other linework.
    All neighbour searches are vectorised through spatial indexes (the first
    version compared every end with every other end and froze on big drawings).
    """
    import numpy as np
    import shapely
    from collections import Counter as _C
    from shapely.strtree import STRtree

    parts = [g for g in _flatten(merged) if g.geom_type == "LineString"]
    deg, ends_len = _C(), {}
    for g in parts:
        c = g.coords
        for end in (c[0], c[-1]):
            k = (round(end[0], 4), round(end[1], 4))
            deg[k] += 1
            ends_len[k] = g.length
    # Ends of very short pieces are clutter (hatch ticks, symbols), not wall ends;
    # bridging them would knit the whole drawing into a mesh.
    loose = [k for k, v in deg.items() if v == 1 and ends_len[k] >= 0.25]
    if not loose or not parts:
        return []
    pts = shapely.points(np.array(loose))
    bridges, matched = [], np.zeros(len(pts), dtype=bool)

    pair = STRtree(pts).query(pts, predicate="dwithin", distance=gap_m)
    # One-to-one matching: a loose end may be bridged at most once.  The old
    # code marked both ends for *every* pair in range, so a single end could
    # spawn several bridges -> phantom walls, false triangles and room splits
    # as the tolerance grew.  Greedy nearest-first keeps the shortest bridge
    # and leaves the remaining ends to the nearest-linework pass below.
    candidates = []
    for i, j in zip(pair[0], pair[1]):
        i, j = int(i), int(j)
        if i >= j:
            continue
        candidates.append((float(shapely.distance(pts[i], pts[j])), i, j))
    for _d, i, j in sorted(candidates, key=lambda t: t[0]):
        if matched[i] or matched[j]:
            continue
        matched[i] = matched[j] = True
        bridges.append(shapely.linestrings([loose[i], loose[j]]))

    rest = np.flatnonzero(~matched)
    if len(rest):
        arr = np.empty(len(parts), dtype=object)
        arr[:] = parts
        pair = STRtree(arr).query(pts[rest], predicate="dwithin", distance=gap_m)
        if pair.shape[1]:
            d = shapely.distance(pts[rest][pair[0]], arr[pair[1]])
            best = {}
            for k in np.flatnonzero(d > 1e-6):
                p = int(pair[0][k])
                if p not in best or d[k] < d[best[p]]:
                    best[p] = k
            # Never target another loose end here: every loose end is either
            # already matched or is itself a source below, so projecting onto
            # one would reuse an end and recreate the multi-bridge defect.
            loose_keys = {(round(x, 4), round(y, 4)) for x, y in loose}
            for p, k in best.items():
                seg = shapely.shortest_line(pts[rest][p], arr[pair[1][k]])
                if seg.length <= 1e-6:
                    continue
                target = (round(seg.coords[-1][0], 4), round(seg.coords[-1][1], 4))
                if target in loose_keys:
                    continue
                bridges.append(seg)
    return bridges


def _geometry_signature(drawing, layers):
    """Stable hash of the linework that feeds Magic Fill.

    The cache used to be keyed on ``len(drawing.polylines)`` only, so editing a
    vertex (same count, different geometry) returned a stale polygon.
    """
    import hashlib
    h = hashlib.sha1()
    for p in drawing.polylines:
        if layers is not None and p.layer not in layers:
            continue
        h.update(str(p.layer).encode("utf-8", "ignore"))
        h.update(b"\x00")
        h.update(b"1" if getattr(p, "closed", False) else b"0")
        h.update(str(getattr(p, "source", "")).encode("utf-8", "ignore"))
        for pt in p.points:
            try:
                h.update(f"{float(pt[0]):.6f},{float(pt[1]):.6f};".encode())
            except (TypeError, ValueError, IndexError):
                pass
        h.update(b"\x01")
    return h.hexdigest()


def _magic_line_allowed(p, layers):
    """Uniform layer policy shared with graph detection: walls only."""
    if layers is not None and p.layer not in layers:
        return False
    if getattr(p, "source", "") == "HATCH":
        return False
    lname = str(getattr(p, "layer", "")).lower()
    return not any(w in lname for w in _EXCLUDED_WORDS)


def _magic_polygons(drawing, layers, gap_m, scale):
    """Closed polygons (metres) formed by the selected linework, cached.

    The expensive part (noding + bridging + polygonize) runs once per
    (drawing geometry, layers, gap, unit); later clicks only do a point lookup.
    """
    from shapely import set_precision
    from shapely.geometry import LineString
    from shapely.ops import polygonize, unary_union

    key = (id(drawing), _geometry_signature(drawing, layers), scale,
           None if layers is None else frozenset(layers), round(gap_m, 6))
    if key in _magic_cache:
        return _magic_cache[key]
    if len(_magic_cache) > 8:
        _magic_cache.clear()

    lines = []
    for p in drawing.polylines:
        if not _magic_line_allowed(p, layers):
            continue
        pts = _dedupe_points([(float(x) * scale, float(y) * scale) for x, y in p.points])
        # A polyline flagged ``closed`` may omit the repeated first point; add
        # it so the ring actually closes (this was the "Magic Fill returned
        # None" defect for a closed 4-vertex square).
        if getattr(p, "closed", False) and len(pts) >= 2 and pts[0] != pts[-1]:
            pts.append(pts[0])
        if len(pts) >= 2:
            try:
                ln = LineString(pts)
                if ln.is_valid and ln.length > 1e-8:
                    lines.append(ln)
            except (ValueError, TypeError):
                pass
    result = []
    if lines:
        # Sub-millimetre snap only, to weld touching endpoints.
        merged = unary_union([set_precision(ln, 1e-4) for ln in lines])
        if gap_m > 0:
            merged = unary_union([merged] + _bridge_gaps(merged, gap_m))
        result = list(polygonize(merged))
    _magic_cache[key] = result
    return result


def room_at_point(drawing, x, y, gap=0.0, visible_layers=None, min_area=0.25):
    """Magic Fill: return the enclosed room containing the point (x, y).

    ``x``, ``y`` and ``gap`` are in drawing units. ``gap`` is the widest door
    opening to bridge; if no room is found with it, gap 0 is tried (strictly
    closed walls). Returns a ``Room`` (points in drawing units) or ``None``.
    """
    from shapely.geometry import Point

    scale = float(drawing.unit_scale or 1.0)
    if scale <= 0:
        scale = 1.0
    layers = None if visible_layers is None else set(visible_layers)
    pt = Point(x * scale, y * scale)

    gap_m = max(float(gap), 0.0) * scale
    for g in dict.fromkeys([gap_m, 0.0]):
        hits = [poly for poly in _magic_polygons(drawing, layers, g, scale)
                if poly.contains(pt) and poly.area >= min_area]
        if hits:
            poly = min(hits, key=lambda p: p.area)        # innermost room
            ring = lambda r: [(float(px / scale), float(py / scale)) for px, py in list(r.coords)[:-1]]
            room = Room(points=ring(poly.exterior), manual=True, source="Magic Fill",
                        holes=[ring(i) for i in poly.interiors], unit_scale=scale)
            _finalize_rooms([room], "Magic Fill", scale, min_area)
            return room
    return None


def prepare_magic(drawing, visible_layers=None, gap=0.0):
    """Pre-build (and cache) the topology so the first Magic Fill click is instant."""
    scale = float(drawing.unit_scale or 1.0)
    if scale <= 0:
        scale = 1.0
    layers = None if visible_layers is None else set(visible_layers)
    return len(_magic_polygons(drawing, layers, max(float(gap), 0.0) * scale, scale))


# ---------------------------------------------------------------------------
# Automatic detection: no layer selection by the user
# ---------------------------------------------------------------------------
# Layers that never contain room boundaries. Doors are excluded because swing
# arcs/leaves create false sectors; windows are kept on purpose because their
# lines usually close the wall opening (a window is wider than the door gap).
_EXCLUDED_WORDS = ("hvac", "duct", "ahu", "equip", "door", "text", "logo", "defpoints",
                   "outlet", "switch", "ventilation", "condens", "furn", "symbol",
                   "annotation", "dim", "grid", "hatch_fill", "title", "viewport", "tag")
_ROOM_WORDS = ("space", "spaces", "room", "rooms", "zone", "area",
               "a-area", "boundary", "floor", "plan")
_ROOM_LABEL_WORDS = ("classroom", "lab", "laboratory", "room", "toilet", "prayer",
                      "corridor", "office", "library", "store", "hall", "kitchen",
                      "lobby", "reception", "stairs", "stair", "bath")


def _polys_to_rooms(drawing, polys, source, scale):
    """Shapely polygons (metres) -> named, sorted Room objects (drawing units)."""
    def ring(r):
        return [(float(x / scale), float(y / scale)) for x, y in list(r.coords)[:-1]]

    out = [Room(points=ring(p.exterior), holes=[ring(i) for i in p.interiors],
                source=source, unit_scale=scale)
           for p in polys]
    for text in drawing.texts:
        label = text.text.strip()
        if not label:
            continue
        for room in out:
            if point_in_polygon(text.x, text.y, room.points):
                room.name = (room.name + " " + label).strip()
                break
    out.sort(key=lambda r: (-round(centroid(r.points)[1], 1), centroid(r.points)[0]))
    for i, room in enumerate(out, 1):
        if not room.name:
            room.name = f"Room {i}"
    _finalize_rooms(out, source, scale)
    return out


def _label_anchored_polygons(drawing, polys, scale, min_area):
    """Select room faces anchored by architectural text labels."""
    from shapely.geometry import Point

    labels = []
    for text in drawing.texts:
        value = " ".join(text.text.split()).strip()
        low = value.lower()
        if value and any(word in low for word in _ROOM_LABEL_WORDS):
            labels.append((value, Point(float(text.x) * scale, float(text.y) * scale)))
    if not labels or not polys:
        return []

    chosen = []
    floor_area = max(float(min_area) * 0.05, 0.10)
    for _label, point in labels:
        hits = [poly for poly in polys if poly.contains(point)
                and poly.area >= floor_area]
        if not hits:
            continue
        candidate = min(hits, key=lambda poly: poly.area)
        if not any(candidate.equals(other) for other in chosen):
            chosen.append(candidate)
    return chosen


def _grid_layers(drawing, names, scale, min_area, min_entities=20):
    """Layers that form a fine repeating grid: many faces, nearly all smaller than a room."""
    import statistics
    from shapely.geometry import LineString
    from shapely.ops import polygonize, unary_union

    by = {}
    for p in drawing.polylines:
        if p.layer in names:
            by.setdefault(p.layer, []).append(p)
    out = set()
    for name, items in by.items():
        if len(items) < min_entities:
            continue
        lines = []
        for p in items:
            pts = _dedupe_points([(float(x) * scale, float(y) * scale) for x, y in p.points])
            if len(pts) >= 2:
                try:
                    lines.append(LineString(pts))
                except (ValueError, TypeError):
                    pass
        faces = list(polygonize(unary_union(lines))) if lines else []
        if len(faces) < 50 or statistics.median(f.area for f in faces) >= max(min_area, 1.0):
            continue
        # A real tile grid is *uniform*: one face size dominates. A layer that merely holds
        # lots of mixed linework (e.g. layer 0 with walls) has no dominant size.
        sizes = Counter(round(f.area, 2) for f in faces)
        if sizes.most_common(1)[0][1] >= 0.4 * len(faces):
            out.add(name)
    return out


def layer_summary(drawing):
    """Per-layer text lines for diagnostics: entities, closed, HATCH, total length (m)."""
    scale = float(drawing.unit_scale or 1.0)
    info = {}
    for p in drawing.polylines:
        d = info.setdefault(p.layer, [0, 0, 0, 0.0])
        d[0] += 1
        d[1] += int(p.closed)
        d[2] += int(p.source == "HATCH")
        pts = p.points
        d[3] += sum(((pts[i+1][0]-pts[i][0])**2 + (pts[i+1][1]-pts[i][1])**2) ** 0.5
                    for i in range(len(pts) - 1)) * scale
    return [f"{n}: {v[0]} entities, {v[1]} closed, {v[2]} HATCH, {v[3]:.0f} m of lines"
            for n, v in sorted(info.items())]


def detect_rooms_auto(drawing, gap=None, min_area=1.0):
    """Detect rooms with no user input.

    1. If layers named like SPACE/ROOM hold closed boundaries or HATCHes that pass
       validation, those are the rooms.
    2. Otherwise build a wall network from every non-excluded layer, close door-sized
       openings (``gap`` in drawing units, default 0.9 m), polygonize, and keep faces
       that pass the area / compactness checks (this discards wall-thickness strips).
       If that finds nothing, retry with no gap bridging.

    Diagnostics are in ``detect_rooms_auto.last_report``.
    """
    scale = float(drawing.unit_scale or 1.0)
    if scale <= 0:
        scale = 1.0
    names = sorted({p.layer for p in drawing.polylines})
    usable = [n for n in names if not any(w in n.lower() for w in _EXCLUDED_WORDS)]
    report = {"layers_total": len(names), "layers_used": usable, "method": "none",
              "rejected": Counter(), "wall_candidates": 0, "accepted": 0,
              "attempts": [], "reason": ""}
    detect_rooms_auto.last_report = report
    if not usable:
        report["reason"] = "All geometry layers were excluded as non-room content."
        report["rejected"] = dict(report["rejected"])
        return []

    # Pass 1: explicit room/space outlines
    room_layers = {n for n in usable if any(w in n.lower() for w in _ROOM_WORDS)}
    report["room_layers"] = sorted(room_layers)
    if room_layers:
        sel = [p for p in drawing.polylines if p.layer in room_layers
               and (p.closed or p.source == "HATCH")]
        if sel:
            found = detect_rooms(drawing, room_layers, 0.0, min_area)
            sub = detect_rooms.last_report
            report["room_layer_note"] = (f"{len(sel)} closed/HATCH entities, "
                                         f"{sub.get('accepted_direct', 0)} accepted, "
                                         f"rejected {dict(sub.get('rejected', {}))}")
            if sub.get("accepted_direct"):
                report.update(method="Space/room outlines", accepted=len(found),
                              layers_used=sorted(room_layers),
                              rejected=dict(sub.get("rejected", {})))
                report["reason"] = "Closed room/space boundaries were accepted."
                return found

    # Pass 2: wall network over all architectural layers. Repetitive tile/grid
    # layers (ceiling grids) would chop every room into tiles, so they are
    # dropped first; if that leaves no rooms we retry with them included.
    grid = _grid_layers(drawing, usable, scale, min_area)
    report["grid_layers_skipped"] = sorted(grid)
    layer_sets = [set(usable) - grid] + ([set(usable)] if grid else [])
    # Try strict topology first, then progressively bridge common door widths.
    # The first successful pass wins, so a larger gap cannot merge rooms when a
    # smaller, more precise topology already produced valid faces.
    if gap is None:
        gap_values_m = [0.0, 0.60, 0.90, 1.20, 1.50]
    else:
        requested = max(float(gap), 0.0) * scale
        gap_values_m = [0.0, requested] if requested else [0.0]
    accepted = []
    best_accepted = []
    best_gap = None
    best_layers = None
    for layer_set in layer_sets:
        for g in dict.fromkeys(gap_values_m):
            polys = _magic_polygons(drawing, layer_set, g, scale)
            report["wall_candidates"] = len(polys)
            current = _evaluate_candidates(polys, min_area, report, "wall: ")
            if not current:
                anchored = _label_anchored_polygons(drawing, polys, scale, min_area)
                if anchored:
                    current = _evaluate_candidates(anchored, 0.0, report, "label: ")
                    if current:
                        report["label_anchored"] = len(current)
            report["attempts"].append({"layers": sorted(layer_set), "gap_m": g,
                                       "candidates": len(polys), "accepted": len(current)})
            # Prefer the topology that yields the most plausible room faces;
            # on ties prefer the smaller gap to avoid over-bridging partitions.
            if (len(current) > len(best_accepted)
                    or (len(current) == len(best_accepted) and current
                        and (best_gap is None or g < best_gap))):
                best_accepted, best_gap, best_layers = current, g, layer_set
    accepted = best_accepted
    if accepted:
        report["method"] = f"Wall network (door gap {best_gap:.2f} m)"
        report["layers_used"] = sorted(best_layers)
    unique, duplicates = dedupe_polygons(
        sorted(accepted, key=lambda p: p.area, reverse=True))
    report["rejected"]["duplicate/overlapping"] += len(duplicates)
    rooms_out = _polys_to_rooms(drawing, unique, report["method"], scale)
    report["accepted"] = len(rooms_out)
    if rooms_out:
        report["reason"] = ("Room faces were anchored by architectural labels."
                             if report.get("label_anchored")
                             else "Room faces were polygonized from the architectural line network.")
    elif report["wall_candidates"] == 0:
        report["reason"] = ("No closed faces were formed. Check that wall endpoints touch, "
                             "the architectural layers are present, and door gaps are not too wide.")
    else:
        report["reason"] = ("Closed faces were found but rejected by area/shape filters. "
                             "Check drawing units or whether the lines are furniture, ducts, or grids.")
    report["rejected"] = dict(report["rejected"])
    return rooms_out


detect_rooms_auto.last_report = {}


# ---------------------------------------------------------------------------
# Detection diagnostics, gap suggestions and non-destructive repair preview
# ---------------------------------------------------------------------------
# A gap wider than this is almost certainly a real opening (corridor, entrance)
# and must never be closed automatically; the UI only *suggests* it.
MAX_AUTO_GAP_M = 2.0


def detection_report(rooms, unit_scale=None):
    """Inspectable summary of a detection result.

    Returns a dict with per-status counts and a flat list of issues:
    self-intersections, invalid/zero-area rings, suspicious sizes, duplicate
    or overlapping rooms.  Nothing is mutated.
    """
    try:
        from .geometry_engine import to_polygon, validate_room
    except ImportError:  # pragma: no cover - direct-script compatibility
        from geometry_engine import to_polygon, validate_room

    issues = []
    counts = Counter()
    polys = []
    for room in rooms or ():
        scale = unit_scale or getattr(room, "unit_scale", None) or 1.0
        result = validate_room(room.points, getattr(room, "holes", ()),
                               unit_scale=scale, min_area_m2=0.0, max_area_m2=5000.0)
        counts[result.status] += 1
        label = room.name or room.uid
        for err in result.errors:
            issues.append({"room": label, "severity": "error", "issue": err})
        for warn in result.warnings:
            issues.append({"room": label, "severity": "warning", "issue": warn})
        poly = to_polygon(room.points, getattr(room, "holes", ()), scale)
        if poly is not None:
            polys.append((label, poly))

    for i in range(len(polys)):
        for j in range(i + 1, len(polys)):
            score = iou(polys[i][1], polys[j][1])
            if score >= 0.70:
                issues.append({"room": f"{polys[i][0]} / {polys[j][0]}",
                               "severity": "warning",
                               "issue": f"overlapping or duplicate rooms (IoU {score:.2f})"})
    return {"total": len(rooms or ()), "counts": dict(counts),
            "issues": issues,
            "errors": sum(1 for i in issues if i["severity"] == "error"),
            "warnings": sum(1 for i in issues if i["severity"] == "warning")}


def suggest_gaps(drawing, layers=None, max_gap=None, min_piece_m=0.25):
    """Find small openings between wall pieces, reported in **drawing units**.

    ``max_gap`` is in drawing units; it is capped at :data:`MAX_AUTO_GAP_M`
    metres so large real openings are never proposed for automatic closing.
    Returns a list of dicts (a, b, width, width_m, kind, midpoint) sorted by
    width.  The drawing is not modified.
    """
    try:
        from .geometry_engine import find_gaps
    except ImportError:  # pragma: no cover - direct-script compatibility
        from geometry_engine import find_gaps

    scale = float(getattr(drawing, "unit_scale", 1.0) or 1.0)
    if scale <= 0:
        scale = 1.0
    limit_m = MAX_AUTO_GAP_M
    if max_gap is not None:
        limit_m = min(limit_m, max(float(max_gap), 0.0) * scale)
    selected = None if layers is None else set(layers)
    lines_m = []
    for item in getattr(drawing, "polylines", ()):
        if selected is not None and item.layer not in selected:
            continue
        pts = normalize_ring([(float(x) * scale, float(y) * scale) for x, y in item.points])
        for a, b in zip(pts, pts[1:]):
            if a != b:
                lines_m.append((a, b))
    gaps = find_gaps(lines_m, limit_m, min_piece_m=min_piece_m)
    out = []
    for gap in gaps:
        out.append({
            "a": (gap.a[0] / scale, gap.a[1] / scale),
            "b": (gap.b[0] / scale, gap.b[1] / scale),
            "width": gap.width / scale,
            "width_m": gap.width,
            "kind": gap.kind,
            "midpoint": (gap.midpoint[0] / scale, gap.midpoint[1] / scale),
        })
    return out


def repair_preview(drawing, layers=None, gap=0.0, min_area=1.0):
    """Non-destructively preview detection with a given gap-bridging tolerance.

    ``gap`` is in drawing units.  Returns ``{"rooms", "report", "gaps"}`` where
    rooms are new :class:`core.Room` objects and the drawing is untouched.  The
    caller decides whether to accept them.
    """
    scale = float(getattr(drawing, "unit_scale", 1.0) or 1.0)
    if scale <= 0:
        scale = 1.0
    if layers is None:
        names = sorted({p.layer for p in drawing.polylines
                        if not any(w in p.layer.lower() for w in _EXCLUDED_WORDS)})
        layers = set(names)
    rooms = detect_rooms(drawing, set(layers), gap=gap, min_area=min_area)
    report = dict(getattr(detect_rooms, "last_report", {}) or {})
    gaps = suggest_gaps(drawing, layers, max_gap=gap)
    return {"rooms": rooms, "report": report, "gaps": gaps,
            "validation": detection_report(rooms, scale)}
