"""Compatibility facade for the application's automatic room detector.

The production detector lives in :mod:`rooms` because it already handles CAD
units, explicit room outlines, grid-layer analysis, gap retries, geometry
validation, and text anchoring. This facade keeps the detector easy to invoke
without maintaining a second, divergent implementation.
"""
try:
    from .rooms import detect_rooms_auto
except ImportError:  # pragma: no cover - direct-script compatibility
    from rooms import detect_rooms_auto


class AutoRoomDetector:
    """Run automatic detection and expose its diagnostic report.

    ``min_area`` is in square metres. ``gap`` is in drawing units, matching
    ``rooms.detect_rooms_auto``. ``door_gap_m`` is accepted for compatibility
    with the proposed API and converted to drawing units using unit_scale.
    """
    def __init__(self, drawing, min_area=1.0, door_gap_m=None, gap=None):
        self.drawing = drawing
        self.min_area = float(min_area)
        self.gap = gap
        if self.gap is None and door_gap_m is not None:
            scale = float(getattr(drawing, "unit_scale", 1.0) or 1.0)
            if scale <= 0:
                scale = 1.0
            self.gap = float(door_gap_m) / scale

    def detect(self):
        rooms = detect_rooms_auto(self.drawing, gap=self.gap, min_area=self.min_area)
        self.last_report = getattr(detect_rooms_auto, "last_report", {})
        return rooms
