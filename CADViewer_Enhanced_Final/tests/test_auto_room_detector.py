from core import Drawing, Polyline
from auto_room_detector import AutoRoomDetector
from room_detection.engine import RoomDetectionEngine


def test_facade_detects_closed_room_and_preserves_drawing_coordinates():
    drawing = Drawing(unit_scale=1.0)
    drawing.polylines = [Polyline('A-ROOM', (255, 255, 255),
        [(0, 0), (4, 0), (4, 4), (0, 4), (0, 0)], closed=True, source='HATCH')]
    rooms = AutoRoomDetector(drawing, min_area=1).detect()
    assert len(rooms) == 1
    assert rooms[0].points
    assert AutoRoomDetector(drawing).detect()


def test_public_engine_uses_canonical_detector():
    drawing = Drawing(unit_scale=1.0)
    drawing.polylines = [Polyline('A-ROOM', (255, 255, 255),
        [(0, 0), (4, 0), (4, 4), (0, 4), (0, 0)], closed=True, source='HATCH')]
    result = RoomDetectionEngine(drawing).run()
    assert len(result.rooms) == 1
    assert abs(result.rooms[0].area_m2 - 16.0) < 1e-6


def test_raster_fallback_extracts_enclosed_region_and_keeps_drawing_units():
    from fallback_room_detector import FallbackRoomDetector
    drawing = Drawing(unit_scale=1.0)
    drawing.polylines = [Polyline('WALL', (255, 255, 255),
        [(0, 0), (5, 0), (5, 4), (0, 4), (0, 0)], closed=True)]
    detector = FallbackRoomDetector(drawing, min_area=2.0)
    rooms, report = detector._raster_fallback(detector._get_wall_segments())
    assert len(rooms) == 1
    assert rooms[0].source == 'Raster connected components'
    assert report['raster_attempted'] is True
    assert abs(abs(__import__('rooms').area_perimeter(rooms[0].points)[0]) - 20.0) < 1.0
