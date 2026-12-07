"""Public adapter to the application's canonical room-detection pipeline.

Avoids maintaining a second geometry algorithm with different unit and filtering
semantics. The canonical implementation is ``rooms.detect_rooms_auto``.

Unit contract
-------------
``rooms.detect_rooms_auto`` returns rooms whose rings are in *drawing units*.
This adapter converts every ring to **metres** and therefore must convert the
area by ``scale ** 2`` and the perimeter by ``scale``.  Reporting a raw
drawing-unit area next to metre coordinates was the P1 defect found in review
(a 4x4 m room drawn in millimetres came back as 16,000,000 m^2).
"""
try:
    from ..core import Drawing
except ImportError:  # pragma: no cover - direct-script compatibility
    from core import Drawing
try:
    from ..rooms import area_perimeter, detect_rooms_auto
except ImportError:  # pragma: no cover - direct-script compatibility
    from rooms import area_perimeter, detect_rooms_auto
from .config import DetectionConfig
from .models import RoomResult, EngineResult, Diagnostics


class RoomDetectionEngine:
    def __init__(self, drawing: Drawing, config: DetectionConfig = None):
        self.drawing = drawing
        self.config = config or DetectionConfig()
        self.diag = Diagnostics()

    def run(self):
        report_before = {}
        found = detect_rooms_auto(
            self.drawing,
            gap=self.config.wall_gap_tolerance_m / max(float(self.drawing.unit_scale or 1.0), 1e-12),
            min_area=self.config.min_area_m2,
        )
        report = getattr(detect_rooms_auto, "last_report", report_before)
        self.diag.total_entities = len(self.drawing.polylines)
        self.diag.layers_examined = sorted({p.layer for p in self.drawing.polylines})
        self.diag.layers_excluded = sorted(set(self.diag.layers_examined) - set(report.get("layers_used", [])))
        self.diag.units_detected = float(self.drawing.unit_scale or 1.0)
        self.diag.wall_candidates_found = int(report.get("wall_candidates", 0))
        self.diag.rooms_accepted = len(found)
        self.diag.rejections = dict(report.get("rejected", {}))
        results = []
        scale = float(self.drawing.unit_scale or 1.0)
        if scale <= 0:
            scale = 1.0
        for room in found:
            # Ring area/perimeter are in drawing units; convert to metres.
            area, perimeter = area_perimeter(room.points)
            for ring in room.holes:
                area -= area_perimeter(ring)[0]
            results.append(RoomResult(
                polygon=[(x * scale, y * scale) for x, y in room.points],
                holes=[[(x * scale, y * scale) for x, y in ring] for ring in room.holes],
                area_m2=area * scale * scale,
                perimeter_m=perimeter * scale,
                name=room.name,
                detection_method=room.source,
                # Never fabricate confidence: carry the detector's own score,
                # which is None when the method cannot justify one.
                confidence=room.confidence,
                status=room.status,
            ))
        return EngineResult(rooms=results, diagnostics=self.diag)
