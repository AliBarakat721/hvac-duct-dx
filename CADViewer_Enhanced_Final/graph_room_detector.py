"""Layer 4: room detection via graph theory / planarized faces.

The previous implementation built a minimum cycle basis and then deleted any
cycle that enclosed another cycle (``inner == 0``).  That is wrong for real
plans: a 10x10 m room with a 1x1 m column produced two cycles, and the outer
100 m^2 room was discarded, leaving only the 1 m^2 column.

Rooms are now reconstructed as **planarized faces** with ``polygonize``: the
outer boundary is kept and the inner ring becomes a hole (``Room.holes``).
A minimum-cycle-basis fallback is retained for degenerate linework.
"""
from __future__ import annotations
import math
import networkx as nx
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import polygonize, unary_union
try:
    from .core import Room
except ImportError:  # pragma: no cover - direct-script compatibility
    from core import Room
try:
    from .geometry_engine import apply_validation, heuristic_confidence
except ImportError:  # pragma: no cover - direct-script compatibility
    from geometry_engine import apply_validation, heuristic_confidence
try:
    from .rooms import _bridge_gaps, _EXCLUDED_WORDS
except ImportError:  # pragma: no cover - direct-script compatibility
    from rooms import _bridge_gaps, _EXCLUDED_WORDS

MAX_EDGES = 6000   # minimum_cycle_basis is ~O(E^3); skip pathological drawings
CUTOUT_RATIO = 0.15   # a contained face this small is a column/shaft, not a room


class GraphRoomDetector:
    def __init__(self, drawing, min_area=1.0):
        self.drawing = drawing
        self.min_area = float(min_area)
        s = float(getattr(drawing, "unit_scale", 1.0) or 1.0)
        self.scale = s if s > 0 else 1.0
        self.last_reason = ""

    def _lines_m(self, layers=None):
        lines = []
        for p in self.drawing.polylines:
            lname = p.layer.lower()
            if getattr(p, "source", "") == "HATCH":
                continue
            if any(w in lname for w in _EXCLUDED_WORDS):
                continue
            if layers is not None and p.layer not in layers:
                continue
            pts = []
            for pt in p.points:
                try:
                    pts.append((float(pt[0]) * self.scale, float(pt[1]) * self.scale))
                except (TypeError, ValueError, IndexError):
                    pass
            if getattr(p, "closed", False) and len(pts) > 1 and pts[0] != pts[-1]:
                pts.append(pts[0])
            lines += [LineString([a, b]) for a, b in zip(pts, pts[1:]) if a != b]
        return lines

    @staticmethod
    def _compact(poly):
        per = poly.length
        return per > 0 and 4 * math.pi * poly.area / (per * per) >= 0.05

    @staticmethod
    def _is_cutout(face, container):
        """True when ``face`` is a column/shaft already represented as a hole."""
        if container.area <= face.area:
            return False
        if not container.contains(face.representative_point()):
            return False
        rp = face.representative_point()
        for ring in container.interiors:
            if Polygon(ring).buffer(1e-9).contains(rp):
                return True
        return face.area <= CUTOUT_RATIO * container.area

    def _faces(self, noded):
        """Planarized faces (metres), outer boundaries kept with their holes."""
        faces = []
        try:
            candidates = list(polygonize(noded))
        except Exception:
            candidates = []
        for face in candidates:
            if face.is_empty or face.geom_type != "Polygon":
                continue
            if face.area < self.min_area:
                continue
            if not self._compact(face):
                continue
            faces.append(face)
        # Largest first so a containing face is always seen before its cutouts.
        kept = []
        for face in sorted(faces, key=lambda p: -p.area):
            if any(self._is_cutout(face, g) for g in kept):
                continue
            kept.append(face)
        return kept

    def _cycle_fallback(self, G):
        """Minimum-cycle-basis fallback; contained cycles become holes."""
        polys = []
        for comp in nx.connected_components(G):
            sub = G.subgraph(comp)
            if sub.number_of_edges() < 3:
                continue
            try:
                cycles = nx.minimum_cycle_basis(sub, weight="weight")
            except Exception:
                continue
            for cyc in cycles:
                if len(cyc) < 3:
                    continue
                try:
                    order = [e[0] for e in nx.find_cycle(sub.subgraph(cyc))]
                    poly = Polygon(order)
                except Exception:
                    continue
                if not poly.is_valid:
                    poly = poly.buffer(0)
                if poly.is_empty or poly.geom_type != "Polygon":
                    continue
                if poly.area < self.min_area or not self._compact(poly):
                    continue
                polys.append(poly)
        kept = []
        for poly in sorted(polys, key=lambda p: -p.area):
            if any(self._is_cutout(poly, g) for g in kept):
                continue
            kept.append(poly)
        return kept

    def detect(self, layers=None, gap_m=1.2):
        """gap_m is in METRES (geometry is already converted to metres)."""
        lines = self._lines_m(layers)
        if not lines:
            self.last_reason = "no linework"
            return []

        noded = unary_union(lines)                       # splits at every crossing / T-junction
        bridges = _bridge_gaps(noded, gap_m) if gap_m > 0 else []
        if bridges:
            noded = unary_union(lines + list(bridges))

        faces = self._faces(noded)

        if not faces:
            # Degenerate linework: fall back to graph cycles (never the old
            # "delete outer ring" behaviour).
            G = nx.Graph()
            key = lambda c: (round(c[0], 3), round(c[1], 3))
            geoms = getattr(noded, "geoms", [noded])
            for g in geoms:
                if g.geom_type != "LineString":
                    continue
                c = list(g.coords)
                for a, b in zip(c, c[1:]):
                    ka, kb = key(a), key(b)
                    if ka != kb:
                        G.add_edge(ka, kb, weight=math.dist(ka, kb))
            while True:
                dead = [n for n, d in G.degree() if d < 2]
                if not dead:
                    break
                G.remove_nodes_from(dead)
            if G.number_of_edges() < 3:
                self.last_reason = "no closed loops"
                return []
            if G.number_of_edges() > MAX_EDGES:
                self.last_reason = f"graph too large ({G.number_of_edges()} edges)"
                return []
            faces = self._cycle_fallback(G)

        if not faces:
            self.last_reason = "no closed loops"
            return []

        texts = getattr(self.drawing, "texts", [])
        rooms = []
        for poly in faces:
            name = ""
            for t in texts:
                s = str(getattr(t, "text", "")).strip()
                if s and poly.contains(Point(float(t.x) * self.scale, float(t.y) * self.scale)):
                    name = s
                    break
            ring = lambda r: [(x / self.scale, y / self.scale) for x, y in list(r.coords)[:-1]]
            room = Room(points=ring(poly.exterior),
                        holes=[ring(i) for i in poly.interiors],
                        name=name, source="Graph MCB",
                        unit_scale=self.scale,
                        confidence=heuristic_confidence("Graph MCB", poly.area, poly.length))
            apply_validation(room, unit_scale=self.scale, min_area_m2=self.min_area,
                             max_area_m2=5000.0)
            rooms.append(room)
        self.last_reason = "ok"
        return rooms
