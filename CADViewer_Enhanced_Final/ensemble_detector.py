"""Layer 5: consensus voting between the independent detectors.

Two modes are now explicit:

* **Consensus** -- Vector or Graph produced at least one room.  A Raster/AI
  result must be corroborated by a second method (IoU >= ``IOU_SAME``); a lone
  raster blob is treated as furniture/noise.
* **Fallback** -- Vector and Graph both found nothing.  A single Raster/AI room
  is accepted after validity, area, confidence and overlap checks, so the
  ensemble can still recover a plan that only the raster path can read.

Every detector failure is recorded in ``last_report`` instead of being
silently swallowed by ``_safe``.
"""
from __future__ import annotations
from shapely.geometry import Polygon
try:
    from .geometry_engine import heuristic_confidence, iou
except ImportError:  # pragma: no cover - direct-script compatibility
    from geometry_engine import heuristic_confidence, iou
try:
    from .rooms import detect_rooms_auto
except ImportError:  # pragma: no cover - direct-script compatibility
    from rooms import detect_rooms_auto
try:
    from .graph_room_detector import GraphRoomDetector
except ImportError:  # pragma: no cover - direct-script compatibility
    from graph_room_detector import GraphRoomDetector
try:
    from .fallback_room_detector import FallbackRoomDetector
except ImportError:  # pragma: no cover - direct-script compatibility
    from fallback_room_detector import FallbackRoomDetector

PRIORITY = {"Vector": 4, "Graph": 3, "Raster": 2, "AI": 1}   # cleanest geometry wins
IOU_SAME = 0.70
FALLBACK_MIN_CONFIDENCE = 0.30
_SOURCE_CONF = {"Raster": "Raster connected components", "AI": "AI-YOLOv8-seg"}


class EnsembleDetector:
    def __init__(self, drawing, min_area=1.0, gap_m=1.2, use_ai=False):
        self.drawing = drawing
        self.min_area = float(min_area)
        self.gap_m = float(gap_m)
        self.use_ai = use_ai          # YOLO is slow and downloads weights: opt-in
        s = float(getattr(drawing, "unit_scale", 1.0) or 1.0)
        self.scale = s if s > 0 else 1.0
        self.last_report = {}
        self._errors = {}
        self._reasons = {}

    def _safe(self, name, fn):
        """Run one detector; record the failure reason instead of hiding it."""
        try:
            return fn() or []
        except Exception as exc:          # noqa: BLE001 - reported to the user
            self._errors[name] = f"{type(exc).__name__}: {exc}"
            return []

    def _fallback_acceptable(self, item):
        """Validity / area / confidence gate for a lone Raster or AI room."""
        poly = item["poly"]
        if poly.is_empty or poly.area < self.min_area:
            return False
        room = item["room"]
        conf = room.confidence
        if conf is None:
            conf = heuristic_confidence(_SOURCE_CONF.get(item["method"], ""),
                                        poly.area, poly.length)
            room.confidence = conf
        if conf is None or conf < FALLBACK_MIN_CONFIDENCE:
            return False
        return True

    def detect(self):
        found = {}
        self._errors, self._reasons = {}, {}

        found["Vector"] = self._safe("Vector", lambda: detect_rooms_auto(
            self.drawing, gap=self.gap_m / self.scale, min_area=self.min_area))
        vector_report = dict(getattr(detect_rooms_auto, "last_report", {}) or {})
        if not found["Vector"]:
            self._reasons["Vector"] = vector_report.get("reason") or (
                f"rejected={vector_report.get('rejected', {})}" if vector_report else "no rooms")

        graph = GraphRoomDetector(self.drawing, self.min_area)
        found["Graph"] = self._safe("Graph", lambda: graph.detect(gap_m=self.gap_m))
        self._reasons["Graph"] = graph.last_reason or ("ok" if found["Graph"] else "no rooms")

        fb = FallbackRoomDetector(self.drawing, min_area=self.min_area,
                                  door_gap_m=self.gap_m, use_ai=self.use_ai)
        segs = self._safe("Wall segments", fb._get_wall_segments)

        raster_report = {}
        if segs:
            def _raster():
                nonlocal raster_report
                rooms, raster_report = fb._raster_fallback(segs)
                return rooms
            found["Raster"] = self._safe("Raster", _raster)
        else:
            found["Raster"] = []
        self._reasons["Raster"] = raster_report.get(
            "raster_reason", "no wall segments" if not segs else "ok")

        ai_report = {}
        if segs and self.use_ai:
            def _ai():
                nonlocal ai_report
                rooms, ai_report = fb._ai_segmentation_fallback(segs)
                return rooms
            found["AI"] = self._safe("AI", _ai)
        else:
            found["AI"] = []
        self._reasons["AI"] = ai_report.get(
            "ai_reason", "disabled" if not self.use_ai else "no wall segments")

        items = []
        for method, rooms in found.items():
            for r in rooms:
                try:
                    poly = Polygon([(x * self.scale, y * self.scale) for x, y in r.points])
                    if not poly.is_valid:
                        poly = poly.buffer(0)
                    if poly.geom_type == "Polygon" and poly.area >= self.min_area:
                        items.append({"room": r, "method": method, "poly": poly})
                except (ValueError, TypeError):
                    continue

        groups = []
        for it in sorted(items, key=lambda i: -PRIORITY[i["method"]]):
            for g in groups:
                if iou(g[0]["poly"], it["poly"]) > IOU_SAME:
                    g.append(it)
                    break
            else:
                groups.append([it])

        consensus_mode = bool(found["Vector"] or found["Graph"])
        final = []
        for g in groups:
            methods = sorted({i["method"] for i in g}, key=lambda m: -PRIORITY[m])
            best = g[0]
            lone_fallback = len(methods) < 2 and best["method"] not in ("Vector", "Graph")
            if lone_fallback:
                if consensus_mode:
                    continue
                if not self._fallback_acceptable(best):
                    continue
            room = best["room"]
            if not room.name:
                room.name = next((i["room"].name for i in g if i["room"].name), "")
            room.source = "Ensemble: " + "+".join(methods)
            if room.unit_scale is None:
                room.unit_scale = self.scale
            confs = [i["room"].confidence for i in g
                     if i["room"].confidence is not None]
            if confs:
                room.confidence = round(min(1.0, max(confs) + 0.02 * (len(methods) - 1)), 3)
            final.append(room)

        final.sort(key=lambda r: (-max((p[1] for p in r.points), default=0),
                                  min((p[0] for p in r.points), default=0)))
        for i, r in enumerate(final, 1):
            if not r.name:
                r.name = f"Room {i}"

        self.last_report = {**vector_report,
                            "method": "Ensemble consensus",
                            "mode": "consensus" if consensus_mode else "fallback",
                            "ensemble_counts": {k: len(v) for k, v in found.items()},
                            "detector_errors": dict(self._errors),
                            "detector_reasons": dict(self._reasons),
                            "accepted": len(final)}
        detect_rooms_auto.last_report = self.last_report
        return final
