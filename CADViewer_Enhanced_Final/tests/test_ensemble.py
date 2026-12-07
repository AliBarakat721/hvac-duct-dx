from core import Drawing, Polyline, Text
from graph_room_detector import GraphRoomDetector
from ensemble_detector import EnsembleDetector


def _plan():
    d = Drawing(unit_scale=1.0)
    W = lambda pts: Polyline('A-WALL', (255, 255, 255), pts)
    # outer box 10x5, partition x=5 ends mid-wall on top/bottom (T-junctions),
    # 1 m door gap in the partition
    d.polylines = [W([(0, 0), (10, 0)]), W([(10, 0), (10, 5)]), W([(10, 5), (0, 5)]),
                   W([(0, 5), (0, 0)]), W([(5, 0), (5, 2)]), W([(5, 3.0), (5, 5)])]
    d.texts = [Text('A-TEXT', (255, 255, 255), 'Office', 2.5, 2.5, 0.2)]
    return d


def test_graph_closes_door_gap_and_splits_at_tjunctions():
    rooms = GraphRoomDetector(_plan(), 1.0).detect(gap_m=1.2)
    assert len(rooms) == 2


def test_graph_respects_unit_scale():
    d = _plan()
    d.unit_scale = 0.001
    for p in d.polylines:
        p.points = [(x * 1000, y * 1000) for x, y in p.points]
    for t in d.texts:
        t.x *= 1000; t.y *= 1000
    assert len(GraphRoomDetector(d, 1.0).detect(gap_m=1.2)) == 2


def test_ensemble_keeps_text_names_and_reports_sources():
    from rooms import detect_rooms_auto
    rooms = EnsembleDetector(_plan(), min_area=1.0).detect()
    assert len(rooms) == 2
    assert all(r.source.startswith("Ensemble:") for r in rooms)
    assert "Office" in {r.name for r in rooms}
    assert detect_rooms_auto.last_report["method"] == "Ensemble consensus"
