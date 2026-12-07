"""Correctness and complexity guards for :class:`geometry_engine.SnapIndex`.

The index used to intersect every pair of segments that shared a cell of a
64x64 uniform grid.  A segment spanning the drawing joined every cell, so the
cost grew with the *square* of the number of long segments even when none of
them crossed -- 800 parallel axis lines took ~45 s on the reported drawing and
froze the GUI.  It now uses an x-sweep, and these tests pin both the geometry
and the complexity down.
"""
import math
import random

import pytest

import geometry_engine as ge


# --------------------------------------------------------------------------
# reference implementation (deliberately naive)
# --------------------------------------------------------------------------
def brute_force_intersections(segments):
    """Every true crossing point, by testing all pairs."""
    found = {}
    for i in range(len(segments)):
        for j in range(i + 1, len(segments)):
            hit = ge.segment_intersection_point(*segments[i], *segments[j])
            if hit is not None:
                found[(round(hit[0], 9), round(hit[1], 9))] = hit
    return found


def indexed_intersections(index):
    return {(round(p[0], 9), round(p[1], 9)) for p in index.intersections}


def assert_matches_reference(segments, cell_size=2.0):
    index = ge.SnapIndex(segments, cell_size=cell_size)
    assert indexed_intersections(index) == set(brute_force_intersections(segments))
    return index


# --------------------------------------------------------------------------
# geometry
# --------------------------------------------------------------------------
def test_horizontal_vertical_crossing():
    index = assert_matches_reference([((0, 0), (10, 0)), ((5, -5), (5, 5))])
    assert (5.0, 0.0) in indexed_intersections(index)


def test_endpoint_touching_segments_intersect():
    """Two walls meeting at a corner produce that corner as an intersection."""
    index = assert_matches_reference([((0, 0), (10, 0)), ((10, 0), (10, 10))])
    assert (10.0, 0.0) in indexed_intersections(index)


def test_t_junction_is_found():
    index = assert_matches_reference([((0, 0), (10, 0)), ((5, 0), (5, 10))])
    assert (5.0, 0.0) in indexed_intersections(index)


def test_parallel_segments_never_intersect():
    index = assert_matches_reference([((0, 0), (10, 0)), ((0, 5), (10, 5))])
    assert index.intersections == []


def test_collinear_overlap_has_no_single_crossing():
    """Documented limitation: an overlap has no crossing point to snap to.

    Both ends of the overlap are already vertex candidates, so snapping is not
    degraded; the point of the test is that the behaviour is explicit.
    """
    index = assert_matches_reference([((0, 0), (10, 0)), ((5, 0), (15, 0))])
    assert index.intersections == []
    assert (0.0, 0.0) in {(round(v[0], 9), round(v[1], 9)) for v in index.vertices}


def test_identical_segments_are_ignored_as_a_pair():
    index = assert_matches_reference([((0, 0), (10, 0)), ((0, 0), (10, 0))])
    assert index.intersections == []


def test_segments_sharing_only_a_vertical_edge_do_not_cross():
    index = assert_matches_reference([((0, 0), (10, 0)), ((10, 5), (10, 15))])
    assert index.intersections == []


def test_diagonal_crossing():
    index = assert_matches_reference([((0, 0), (10, 10)), ((0, 10), (10, 0))])
    assert (5.0, 5.0) in indexed_intersections(index)


def test_degenerate_and_non_finite_segments_are_dropped():
    segments = [
        ((3, 3), (3, 3)),                                  # zero length
        ((0, 0), (float("nan"), 1)),                       # NaN
        ((0, 0), (float("inf"), 1)),                       # inf
        ((0, 0), (10, 10)),
    ]
    index = ge.SnapIndex(segments, cell_size=2.0)
    assert len(index.segments) == 1
    assert index.intersections == []


def test_empty_and_single_segment_inputs():
    assert ge.SnapIndex([], cell_size=1.0).intersections == []
    assert ge.SnapIndex([((0, 0), (1, 1))], cell_size=1.0).intersections == []


def test_intersections_are_deterministic_and_deduplicated():
    segments = [((0, 0), (10, 0)), ((5, -5), (5, 5)), ((0, 0), (0, 10)),
                ((2, 2), (8, 8))]
    first = ge.SnapIndex(segments, cell_size=2.0).intersections
    second = ge.SnapIndex(segments, cell_size=2.0).intersections
    assert first == second                       # stable order, stable values
    keys = [(round(p[0], 9), round(p[1], 9)) for p in first]
    assert len(keys) == len(set(keys))


@pytest.mark.parametrize("seed", [1, 2, 3, 4])
@pytest.mark.parametrize("count,cell", [(40, 2.0), (120, 1.0), (200, 5.0)])
def test_matches_bruteforce_on_random_drawings(seed, count, cell):
    rnd = random.Random(seed)
    segments = []
    for _ in range(count):
        roll = rnd.random()
        if roll < 0.3:                                    # axis aligned walls
            if rnd.random() < 0.5:
                y = rnd.uniform(0, 20)
                x0, x1 = sorted((rnd.uniform(0, 20), rnd.uniform(0, 20)))
                segments.append(((x0, y), (x1, y)))
            else:
                x = rnd.uniform(0, 20)
                y0, y1 = sorted((rnd.uniform(0, 20), rnd.uniform(0, 20)))
                segments.append(((x, y0), (x, y1)))
        elif roll < 0.4:                                  # lattice -> many hits
            segments.append(((rnd.randint(0, 10) * 2.0, rnd.randint(0, 10) * 2.0),
                             (rnd.randint(0, 10) * 2.0, rnd.randint(0, 10) * 2.0)))
        else:                                             # arbitrary diagonals
            segments.append(((rnd.uniform(0, 20), rnd.uniform(0, 20)),
                             (rnd.uniform(0, 20), rnd.uniform(0, 20))))
    assert_matches_reference(segments, cell_size=cell)


def test_query_returns_candidates_near_the_cursor():
    segments = [((0, 0), (10, 0)), ((5, -5), (5, 5)), ((0, 10), (10, 10)),
                ((0, 0), (0, 10)), ((2, 2), (8, 8))]
    index = ge.SnapIndex(segments, cell_size=2.0)
    verts, mids, hits = index.query(5.0, 0.0, 0.5)
    assert any(math.dist(h, (5.0, 0.0)) < 1e-9 for h in hits)
    assert verts and mids


# --------------------------------------------------------------------------
# complexity
# --------------------------------------------------------------------------
SPAN_X = 30000.0
SPAN_Y = 800.0
CELL = SPAN_X / 64.0          # what CadView.load() actually passes


def wide_short_drawing(n_long, n_short=30000):
    """A corridor-like sheet: 30k short stubs plus ``n_long`` full-width lines.

    Deterministic (no RNG) so the operation counts below are stable.
    """
    segments = []
    for i in range(n_short):
        x = (i % 200) * (SPAN_X / 200.0)
        y = (i // 200) * (SPAN_Y / 150.0)
        segments.append(((x, y), (x + 2.0, y)))
    for i in range(n_long):
        y = i * (SPAN_Y / max(n_long, 1))
        segments.append(((0.0, y), (SPAN_X, y + 0.5)))
    return segments


@pytest.mark.parametrize("n_long", [200, 400, 800, 1000])
def test_long_parallel_lines_do_not_blow_up(n_long):
    """The reported failure: full-width, non-crossing lines.

    The old grid algorithm compared every long line with every other one in
    each of the 64 x-columns, i.e. O(n_long^2) intersection tests for a drawing
    that contains no crossings at all.
    """
    segments = wide_short_drawing(n_long)
    index = ge.SnapIndex(segments, cell_size=CELL)
    # Every endpoint must be present, de-duplicated (shared corners collapse).
    keys = [(round(v[0], 9), round(v[1], 9)) for v in index.vertices]
    assert len(keys) == len(set(keys))
    assert len(keys) > 2 * len(segments) * 0.99
    # The only crossings come from the row of stubs that sits on the first long
    # line; adding more long lines must not add any.
    assert len(index.intersections) == len(ge.SnapIndex(
        wide_short_drawing(200), cell_size=CELL).intersections)


def test_extra_long_lines_add_no_intersections():
    """Doubling the long-line count must not change the intersection count."""
    small = ge.SnapIndex(wide_short_drawing(200), cell_size=CELL)
    large = ge.SnapIndex(wide_short_drawing(1000), cell_size=CELL)
    assert len(small.intersections) == len(large.intersections)


def test_intersection_tests_are_linear_not_quadratic(monkeypatch):
    """Count real pair tests instead of relying on wall-clock time."""
    calls = []
    original = ge.segment_intersection_point

    def counting(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(ge, "segment_intersection_point", counting)
    segments = wide_short_drawing(1000)
    ge.SnapIndex(segments, cell_size=CELL)

    n = len(segments)
    # All-pairs would be n*(n-1)/2 ~ 480 million for this input.  The sweep
    # only tests segments that overlap in both x and y, which here is a small
    # multiple of n.
    assert len(calls) < 20 * n, f"{len(calls)} pair tests for {n} segments"


def test_segment_grid_stays_linear_for_drawing_wide_lines():
    """A full-width line must not be registered in every cell of its box."""
    segments = [((0.0, float(i)), (SPAN_X, float(i) + 0.5)) for i in range(400)]
    index = ge.SnapIndex(segments, cell_size=CELL)
    entries = sum(len(v) for v in index._seg_grid.values())
    # Bounding-box insertion would be 400 * 64 = 25600 entries; the line
    # traversal keeps it proportional to the cells actually crossed.
    assert entries <= 400 * (index._MAX_BBOX_CELLS + 2)


def test_segment_grid_keeps_small_segments_in_their_box():
    """Short segments keep the exact bounding-box behaviour they had before."""
    segments = [((0.0, 0.0), (10.0, 10.0))]
    index = ge.SnapIndex(segments, cell_size=5.0)
    # 3x3 cells for a 10x10 box at cell 5
    assert len(index._seg_grid) == 9
    assert all(v == [0] for v in index._seg_grid.values())


def test_build_is_fast_enough_for_a_worker_thread():
    import time
    segments = wide_short_drawing(1000)
    start = time.perf_counter()
    ge.SnapIndex(segments, cell_size=CELL)
    elapsed = time.perf_counter() - start
    # 31k segments.  The old implementation took 14 s at 800 long lines and
    # ~45 s in the field report; this is a generous ceiling for slow CI.
    assert elapsed < 5.0, f"SnapIndex build took {elapsed:.2f}s"


def test_query_stays_cheap_after_the_sweep():
    import time
    index = ge.SnapIndex(wide_short_drawing(400), cell_size=CELL)
    start = time.perf_counter()
    for i in range(200):
        index.query(float(i) * 100.0, 400.0, 2.0)
        index.segments_near(float(i) * 100.0, 400.0, 2.0)
    elapsed = time.perf_counter() - start
    assert elapsed < 0.5, f"200 hover queries took {elapsed:.2f}s"
