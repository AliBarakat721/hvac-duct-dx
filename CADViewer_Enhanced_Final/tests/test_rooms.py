from core import Drawing, Polyline, Text
import rooms


def line(layer, pts, closed=False, source='geometry', entity='LINE'):
    return Polyline(layer, (255,255,255), pts, closed=closed, entity_type=entity, source=source)


def test_closed_boundary_and_numeric_label():
    d = Drawing(unit_scale=1.0)
    d.polylines = [line('A-ROOM', [(0,0),(4,0),(4,4),(0,4),(0,0)], True, 'HATCH')]
    d.texts = [Text('TEXT',(255,255,255),'12',2,2,0.2)]
    result = rooms.detect_rooms(d, {'A-ROOM'}, min_area=1)
    assert len(result) == 1
    assert abs(rooms.area_perimeter(result[0].points)[0] - 16) < 1e-6
    assert '12' in result[0].name


def test_polygonize_closed_line_network():
    d = Drawing(unit_scale=1.0)
    d.polylines = [line('WALL', [(0,0),(4,0)]), line('WALL',[(4,0),(4,4)]),
                   line('WALL',[(4,4),(0,4)]), line('WALL',[(0,4),(0,0)])]
    result = rooms.detect_rooms(d, {'WALL'}, min_area=1)
    assert len(result) == 1
    assert abs(rooms.area_perimeter(result[0].points)[0] - 16) < 1e-6


def test_gap_mode_extracts_enclosed_space():
    d = Drawing(unit_scale=1.0)
    d.polylines = [line('WALL', [(0,0),(4,0)]), line('WALL',[(4,0),(4,4)]),
                   line('WALL',[(4,4),(0,4)]), line('WALL',[(0,4),(0,0)])]
    result = rooms.detect_rooms(d, {'WALL'}, gap=0.2, min_area=1)
    assert len(result) == 1
    assert result[0].points


def test_double_wall_strip_rejected_by_area_and_compactness():
    d = Drawing(unit_scale=1.0)
    # Two parallel long lines and short end caps form a narrow wall strip.
    d.polylines = [line('WALL', [(0,0),(10,0)]), line('WALL',[(10,0),(10,0.2)]),
                   line('WALL',[(10,0.2),(0,0.2)]), line('WALL',[(0,0.2),(0,0)])]
    result = rooms.detect_rooms(d, {'WALL'}, min_area=1)
    assert result == []


def test_diagnostics_reports_hatch_and_closed_counts():
    d = Drawing()
    d.polylines = [line('ROOM',[(0,0),(1,0),(1,1),(0,1),(0,0)],True,'HATCH','HATCH')]
    report = rooms.drawing_diagnostics(d)
    assert report['layers']['ROOM']['hatch'] == 1
    assert report['layers']['ROOM']['closed'] == 1



def test_malformed_closed_boundary_is_skipped_without_crashing():
    d = Drawing(unit_scale=1.0)
    d.polylines = [line('ROOM', [(0, 0), (1, 1)], True),
                   line('ROOM', [(0, 0), (4, 0), (4, 4), (0, 4), (0, 0)], True)]
    result = rooms.detect_rooms(d, {'ROOM'}, min_area=1)
    assert len(result) == 1
    assert rooms.detect_rooms.last_report['rejected']['invalid/insufficient closed boundary points'] == 1


def test_inches_are_converted_to_metres_for_room_area():
    d = Drawing(unit_scale=0.0254)
    d.polylines = [line('ROOM', [(0, 0), (100, 0), (100, 100), (0, 100)], True)]
    result = rooms.detect_rooms(d, {'ROOM'}, min_area=6.0)
    assert len(result) == 1
    area_drawing_units = rooms.area_perimeter(result[0].points)[0]
    assert abs(area_drawing_units * d.unit_scale ** 2 - 6.4516) < 1e-4


def test_wall_fallback_runs_when_closed_candidates_are_rejected():
    d = Drawing(unit_scale=1.0)
    # A very narrow closed outline is not a room, but wall segments on the
    # same selected layer enclose a valid room.
    d.polylines = [
        line('ARCH', [(0, 0), (10, 0), (10, 0.2), (0, 0.2)], True),
        line('ARCH', [(20, 0), (24, 0)]),
        line('ARCH', [(24, 0), (24, 4)]),
        line('ARCH', [(24, 4), (20, 4)]),
        line('ARCH', [(20, 4), (20, 0)]),
    ]
    result = rooms.detect_rooms(d, {'ARCH'}, min_area=1)
    assert len(result) == 1
    assert result[0].source == 'Polygonized walls'
    report = rooms.detect_rooms.last_report
    assert report['fallback_attempted'] is True
    assert report['accepted_direct'] == 0
    assert report['accepted_wall'] == 1


def test_dimensionless_compactness_rejects_thin_strip():
    d = Drawing(unit_scale=1.0)
    d.polylines = [line('WALL', [(0, 0), (10, 0), (10, 0.2), (0, 0.2)], True)]
    assert rooms.detect_rooms(d, {'WALL'}, min_area=1) == []
    assert rooms.detect_rooms.last_report['rejected']['direct: low compactness'] == 1


def _two_rooms(unit_scale=1.0, door=0.9, k=1.0):
    # Two 4x4 rooms side by side sharing a wall at x=4; door gap in the shared wall
    # and in the outer wall of the right room (leak to outside is NOT present).
    W = [((0,0),(4,0)), ((4,0),(8,0)), ((8,0),(8,4)), ((8,4),(4,4)), ((4,4),(0,4)),
         ((0,4),(0,0)), ((4,0),(4,1)), ((4,1+door),(4,4))]
    d = Drawing(unit_scale=unit_scale)
    S = lambda p: (p[0] * k, p[1] * k)
    d.polylines = [line('WALL', [S(a), S(b)]) for a, b in W] + [line('FUR', [S((1,1)), S((2,2))])]
    return d


def test_magic_fill_closes_door_gap_and_picks_clicked_room():
    d = _two_rooms()
    r = rooms.room_at_point(d, 2, 2, gap=0.9, visible_layers={'WALL'})
    assert r is not None and r.manual
    assert abs(rooms.area_perimeter(r.points)[0] - 16) < 0.05
    r2 = rooms.room_at_point(d, 6, 2, gap=0.9, visible_layers={'WALL'})
    assert abs(rooms.area_perimeter(r2.points)[0] - 16) < 0.05


def test_magic_fill_outside_returns_none():
    d = _two_rooms()
    assert rooms.room_at_point(d, 20, 20, gap=0.9, visible_layers={'WALL'}) is None


def test_magic_fill_respects_units_and_hidden_layers():
    k = 1 / 0.0254                               # drawing in inches
    d = _two_rooms(unit_scale=0.0254, k=k)
    r = rooms.room_at_point(d, 2 * k, 2 * k, gap=0.9 * k, visible_layers={'WALL'})
    assert r is not None
    assert abs(rooms.area_perimeter(r.points)[0] * 0.0254 ** 2 - 16) < 0.05
    # Hiding the wall layer leaves nothing to enclose.
    assert rooms.room_at_point(d, 2 * k, 2 * k, gap=0.9 * k, visible_layers={'FUR'}) is None


def test_magic_fill_reports_column_as_hole():
    d = _two_rooms()
    d.polylines.append(line('WALL', [(1,1),(1.5,1),(1.5,1.5),(1,1.5),(1,1)], True))
    r = rooms.room_at_point(d, 3, 3, gap=0.9, visible_layers={'WALL'})
    assert len(r.holes) == 1
    assert abs(rooms.area_perimeter(r.holes[0])[0] - 0.25) < 1e-6
    rooms.prepare_magic(d, {'WALL'}, 0.9)   # warm-up API works and is cached


def _walls(layer, rects, k=1.0):
    out = []
    for (x0, y0, x1, y1) in rects:
        pts = [(x0,y0),(x1,y0),(x1,y1),(x0,y1)]
        for i in range(4):
            out.append(line(layer, [pts[i], pts[(i+1)%4]]))
    return out


def test_auto_wall_network_ignores_furniture_and_closes_door():
    d = _two_rooms()
    for p in d.polylines:
        p.layer = 'A-WALL'
    d.polylines.append(line('FURNITURE', [(1,1),(2,1),(2,2),(1,2),(1,1)], True))
    d.polylines.append(line('0', [(1,3),(1.5,3)]))
    result = rooms.detect_rooms_auto(d)
    areas = sorted(round(rooms.area_perimeter(r.points)[0]) for r in result)
    assert areas == [16, 16], areas
    assert all(r.name.startswith('Room') for r in result)


def test_auto_prefers_space_layer_outlines():
    d = Drawing(unit_scale=1.0)
    d.polylines = [line('SPACE', [(0,0),(5,0),(5,3),(0,3),(0,0)], True, 'HATCH')]
    d.polylines += [line('A-WALL', [(-1,-1),(9,-1)])]
    result = rooms.detect_rooms_auto(d)
    assert len(result) == 1 and abs(rooms.area_perimeter(result[0].points)[0] - 15) < 1e-6


def test_auto_double_line_walls_do_not_make_wall_ring_a_room():
    d = Drawing(unit_scale=1.0)
    d.polylines = _walls('0', [(0,0,6,4)]) + _walls('0', [(-0.2,-0.2,6.2,4.2)])
    result = rooms.detect_rooms_auto(d)
    assert len(result) == 1
    assert abs(rooms.area_perimeter(result[0].points)[0] - 24) < 1e-6


def test_auto_reports_why_empty_geometry_failed():
    d = Drawing(unit_scale=1.0)
    d.polylines = [line('A-WALL', [(0, 0), (4, 0)])]
    assert rooms.detect_rooms_auto(d) == []
    report = rooms.detect_rooms_auto.last_report
    assert report['wall_candidates'] == 0
    assert 'No closed faces' in report['reason']


def test_auto_tries_multiple_door_gap_widths():
    d = _two_rooms(door=1.2)
    for p in d.polylines:
        p.layer = 'A-WALL'
    result = rooms.detect_rooms_auto(d)
    assert len(result) == 2
    assert any(a['gap_m'] == 1.2 and a['accepted'] for a in
               rooms.detect_rooms_auto.last_report['attempts'])


def test_auto_uses_room_label_when_declared_inches_make_area_small():
    d = Drawing(unit_scale=0.0254)
    d.polylines = [line('ARCH', [(0, 0), (20, 0)]),
                   line('ARCH', [(20, 0), (20, 20)]),
                   line('ARCH', [(20, 20), (0, 20)]),
                   line('ARCH', [(0, 20), (0, 0)])]
    d.texts = [Text('TEXT', (255, 255, 255), 'CLASSROOM 1', 10, 10, 1)]
    result = rooms.detect_rooms_auto(d)
    assert len(result) == 1
    assert 'CLASSROOM 1' in result[0].name
    assert rooms.detect_rooms_auto.last_report.get('label_anchored') == 1
