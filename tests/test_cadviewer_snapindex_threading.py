"""Threading, responsiveness and room-lookup tests for the CADViewer freeze fix.

These tests cover the parts of the remediation that cannot be expressed as pure
geometry assertions:

* the snap index is built on the DXF worker thread, never on the GUI thread;
* the Qt event loop keeps running while a large drawing is imported;
* a failed import is reported through ``on_error`` instead of escaping the
  worker;
* closing the dialog while the worker still runs is refused (no dangling Qt
  object is touched from the worker);
* the room table is refreshed exactly once per successful import;
* hovering over 1,500 rooms is a spatial lookup, not a linear scan;
* the standalone ``CadView.load(drawing)`` path still builds its own index.

Everything runs with ``QT_QPA_PLATFORM=offscreen`` so it works headless in CI.
"""
from __future__ import annotations

import math
import os
import random
import threading
import time

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("ezdxf")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

SPAN_X = 30000.0
SPAN_Y = 800.0


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    return app


# --------------------------------------------------------------------------- #
# Qt helpers
# --------------------------------------------------------------------------- #
def pump(qapp, seconds: float) -> None:
    """Run a real nested Qt event loop for ``seconds``.

    This is deliberately *not* ``processEvents()``: a nested ``QEventLoop``
    delivers timers and queued signals exactly like the application loop, which
    is what we need in order to observe that the GUI thread stays alive.
    """
    loop = QEventLoop()
    QTimer.singleShot(int(seconds * 1000), loop.quit)
    loop.exec()
    qapp.processEvents()  # flush anything queued by the loop's last tick


def wait_until(qapp, predicate, timeout: float = 120.0, step: float = 0.02) -> bool:
    """Pump the event loop until ``predicate()`` is true or ``timeout`` elapses."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        pump(qapp, step)
    return bool(predicate())


# --------------------------------------------------------------------------- #
# Fixtures / synthetic drawing
# --------------------------------------------------------------------------- #
def write_dxf(path, n_short: int = 8000, n_long: int = 800, insunits: int = 6):
    """Write a wide-short sheet with many short stubs and many long diagonals.

    The wide-short aspect ratio is what used to trigger the quadratic blow-up:
    ``CadView.load`` sized the old grid from the larger extent, so every
    full-width line landed in the same one or two grid rows.
    """
    import ezdxf

    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = insunits  # 6 = metres, 0 = unitless
    msp = doc.modelspace()
    per_row = 200
    for i in range(n_short):
        x = (i % per_row) * 150.0
        y = (i // per_row) * 5.0
        msp.add_lwpolyline([(x, y), (x + 100.0, y)], close=False)
    for i in range(n_long):
        y = (i + 0.5) * (SPAN_Y / max(n_long, 1))
        msp.add_lwpolyline([(0.0, y), (SPAN_X, y + 0.5)], close=False)
    doc.saveas(str(path))
    return str(path)


@pytest.fixture(scope="module")
def big_dxf(tmp_path_factory):
    return write_dxf(tmp_path_factory.mktemp("dxf") / "wide_short.dxf")


@pytest.fixture(scope="module")
def huge_dxf(tmp_path_factory):
    """A production-sized sheet: ~31k segments, several seconds of work."""
    return write_dxf(tmp_path_factory.mktemp("dxf_huge") / "huge.dxf",
                     n_short=30000, n_long=800)


@pytest.fixture(scope="module")
def unitless_dxf(tmp_path_factory):
    """No ``$INSUNITS``: the adapter must be told the units explicitly."""
    return write_dxf(tmp_path_factory.mktemp("dxf_unitless") / "unitless.dxf",
                     n_short=2000, n_long=50, insunits=0)


@pytest.fixture
def adapter(qapp):
    from integration.cadviewer_adapter import CadViewerAdapter

    a = CadViewerAdapter()
    yield a
    worker = getattr(a.viewer, "_worker", None)
    if worker is not None:
        worker.requestInterruption()
        worker.wait(30000)
    a.viewer.deleteLater()
    qapp.processEvents()


# --------------------------------------------------------------------------- #
# 7. SnapIndex construction happens off the GUI thread
# --------------------------------------------------------------------------- #
def test_snap_index_is_built_on_the_worker_thread(qapp, adapter, big_dxf, monkeypatch):
    # ``main`` is loaded by the adapter under its own module alias, so patch the
    # class the adapter actually calls rather than the package-level copy.
    snap_cls = adapter._cad_module.SnapIndex

    gui_thread = threading.current_thread()
    seen_threads = []
    preparation_threads = []
    original_init = snap_cls.__init__
    original_prepare = adapter._cad_module.prepare_render_data

    def recording_init(self, *args, **kwargs):
        seen_threads.append(threading.current_thread())
        return original_init(self, *args, **kwargs)

    def recording_prepare(*args, **kwargs):
        preparation_threads.append(threading.current_thread())
        return original_prepare(*args, **kwargs)

    monkeypatch.setattr(snap_cls, "__init__", recording_init)
    monkeypatch.setattr(adapter._cad_module, "prepare_render_data", recording_prepare)

    done = []
    callback_threads = []

    def on_done(units):
        callback_threads.append(threading.current_thread())
        done.append(units)

    adapter.import_dxf_async(big_dxf, None, on_done)

    assert wait_until(qapp, lambda: bool(done)), "async import never completed"
    assert callback_threads == [gui_thread], (
        "worker completion callback must run on the Qt GUI thread; "
        f"got {[thread.name for thread in callback_threads]}"
    )
    assert seen_threads, "SnapIndex was never constructed"
    assert all(t is not gui_thread for t in seen_threads), (
        "SnapIndex was built on the GUI thread: "
        f"{[t.name for t in seen_threads]}"
    )
    assert preparation_threads, "render descriptors were never prepared"
    assert all(t is not gui_thread for t in preparation_threads), (
        "render descriptors were prepared on the GUI thread: "
        f"{[t.name for t in preparation_threads]}"
    )


# --------------------------------------------------------------------------- #
# 8. The GUI event loop keeps ticking during a large import
# --------------------------------------------------------------------------- #
def test_event_loop_keeps_running_during_a_large_import(qapp, adapter, huge_dxf):
    ticks: list[float] = []
    timer = QTimer()
    timer.setInterval(50)
    timer.timeout.connect(lambda: ticks.append(time.monotonic()))
    timer.start()

    done = []
    adapter.import_dxf_async(huge_dxf, None, lambda units: done.append(units))
    assert wait_until(qapp, lambda: bool(done)), "async import never completed"
    timer.stop()

    # Guard against a vacuous pass: the import must really have been long
    # enough for a stall to be visible in the first place.
    assert ticks and ticks[-1] - ticks[0] > 0.5, "the import finished too fast to measure"
    assert len(ticks) >= 5, f"the 50 ms timer only fired {len(ticks)} times"
    gaps = [b - a for a, b in zip(ticks, ticks[1:])]
    assert max(gaps) < 2.0, f"event loop stalled for {max(gaps):.2f}s"


# --------------------------------------------------------------------------- #
# 12a. Errors are reported, not raised out of the worker
# --------------------------------------------------------------------------- #
def test_import_reports_errors_without_raising(qapp, adapter, tmp_path):
    broken = tmp_path / "not_a_drawing.dxf"
    broken.write_text("this is not a DXF file\n", encoding="utf-8")

    errors: list[str] = []
    adapter.import_dxf_async(str(broken), None, lambda units: None, errors.append)

    assert wait_until(qapp, lambda: bool(errors)), "no error was reported"
    assert errors[0].strip()
    # The worker must have been released so a retry is possible.
    assert wait_until(qapp, lambda: getattr(adapter.viewer, "_worker", None) is None)


# --------------------------------------------------------------------------- #
# 12b. Closing while the worker runs is refused
# --------------------------------------------------------------------------- #
def test_close_is_refused_while_the_worker_runs(adapter):
    class FakeWorker:
        def __init__(self):
            self.interrupted = False

        def isRunning(self):
            return True

        def requestInterruption(self):
            self.interrupted = True

    fake = FakeWorker()
    adapter.viewer._worker = fake
    try:
        assert adapter.close() is False
        assert fake.interrupted is True
    finally:
        adapter.viewer._worker = None


# --------------------------------------------------------------------------- #
# 9. Room refresh happens exactly once per successful import
# --------------------------------------------------------------------------- #
def test_rooms_are_refreshed_once_per_import(qapp, adapter, big_dxf, monkeypatch):
    calls: list[int] = []
    original = adapter.viewer.refresh_rooms

    def counting_refresh():
        calls.append(1)
        return original()

    monkeypatch.setattr(adapter.viewer, "refresh_rooms", counting_refresh)

    done = []
    adapter.import_dxf_async(big_dxf, None, lambda units: done.append(units))
    assert wait_until(qapp, lambda: bool(done)), "async import never completed"
    pump(qapp, 0.1)

    assert len(calls) == 1, f"refresh_rooms ran {len(calls)} times for one import"
    worker = getattr(adapter.viewer, "_worker", None)
    assert worker is None or not worker.isRunning(), (
        "async import callback completed while its QThread was still running"
    )


def test_unit_apply_only_re_measures_when_the_scale_really_changes(
        qapp, adapter, big_dxf, monkeypatch):
    """``_apply_units`` must not rebuild the table when nothing changed.

    ``_apply_drawing`` already measured every room with the drawing's own unit,
    so re-applying that same unit is a no-op.  Only an explicit override that
    actually changes the metres-per-unit factor needs a second measurement.
    """
    calls: list[int] = []
    original = adapter.viewer.refresh_rooms

    def counting_refresh():
        calls.append(1)
        return original()

    monkeypatch.setattr(adapter.viewer, "refresh_rooms", counting_refresh)

    assert adapter.import_dxf(big_dxf) == "m"
    assert len(calls) == 1, "the import itself should refresh exactly once"

    # Same unit as the drawing -> no second refresh.
    adapter._apply_units(big_dxf, "m", "m")
    assert len(calls) == 1, "re-applying the current unit rebuilt the table"

    # Different unit -> the displayed areas change, so re-measure once.
    adapter._apply_units(big_dxf, "m", "mm")
    assert len(calls) == 2, "an explicit unit override did not re-measure"


# --------------------------------------------------------------------------- #
# 10. Hover lookup is spatial, not a linear scan
# --------------------------------------------------------------------------- #
def _rooms(count: int):
    """``count`` deterministic 10x10 squares on a 20-unit pitch."""
    from types import SimpleNamespace

    per_row = 40
    rooms = []
    for i in range(count):
        x = (i % per_row) * 20.0
        y = (i // per_row) * 20.0
        pts = [(x, y), (x + 10.0, y), (x + 10.0, y + 10.0), (x, y + 10.0)]
        rooms.append(SimpleNamespace(points=pts, holes=[], name=f"R{i}",
                                     color=None, uid=f"r{i}", status="valid"))
    return rooms


@pytest.fixture
def view(qapp):
    from CADViewer_Enhanced_Final import main as cad_main

    v = cad_main.CadView(lambda *a: None, lambda *a: None)
    v.resize(800, 600)
    yield v
    v.deleteLater()
    qapp.processEvents()


def _linear_room_at(view, x, y):
    """The pre-fix behaviour: scan every room and measure it on the fly."""
    from CADViewer_Enhanced_Final import main as cad_main

    roomtools = cad_main.roomtools
    best, best_area = -1, None
    for i, pts in enumerate(view.room_pts):
        if not roomtools.point_in_polygon(x, y, pts):
            continue
        area = roomtools.area_perimeter(pts)[0]
        if best_area is None or area < best_area:
            best, best_area = i, area
    return best


def test_hover_lookup_matches_the_linear_scan(view):
    rooms = _rooms(400)
    view.set_rooms(rooms, [r.name for r in rooms])

    rng = random.Random(20240517)
    xs = [p[0] for r in rooms for p in r.points]
    ys = [p[1] for r in rooms for p in r.points]
    for _ in range(400):
        x = rng.uniform(min(xs) - 5.0, max(xs) + 5.0)
        y = rng.uniform(min(ys) - 5.0, max(ys) + 5.0)
        assert view._room_at(x, y) == _linear_room_at(view, x, y)


def test_hover_is_fast_with_1500_rooms(view):
    rooms = _rooms(1500)
    view.set_rooms(rooms, [r.name for r in rooms])
    assert len(view.room_pts) == 1500

    rng = random.Random(7)
    points = [(rng.uniform(0.0, 800.0), rng.uniform(0.0, 800.0)) for _ in range(1000)]

    start = time.perf_counter()
    for x, y in points:
        view._room_at(x, y)
    elapsed = time.perf_counter() - start

    assert elapsed < 1.0, f"1,000 hover lookups took {elapsed:.3f}s"
    assert elapsed / len(points) < 0.001, (
        f"per-hover cost {elapsed / len(points) * 1e3:.3f} ms looks linear"
    )


# --------------------------------------------------------------------------- #
# 11. Standalone CADViewer compatibility
# --------------------------------------------------------------------------- #
def _drawing(n: int = 60):
    from types import SimpleNamespace

    pts = [(float(i), float(i % 7)) for i in range(n)]
    poly = SimpleNamespace(points=pts, closed=True, layer="WALLS", color=(255, 255, 255))
    return SimpleNamespace(polylines=[poly], layers={}, texts=[], unit_scale=1.0)


def test_standalone_load_builds_its_own_index(view):
    from CADViewer_Enhanced_Final import main as cad_main

    drawing = _drawing()
    view.load(drawing)  # no snap_data -> the standalone path

    assert view.snap_index is not None
    assert view.snap_segments is not None
    expected_segments, expected_index = cad_main.build_snap_data(drawing)
    assert len(view.snap_index.segments) == len(expected_index.segments)
    assert view.snap_index.intersections == expected_index.intersections
    assert view.snap_segments[0].shape == expected_segments[0].shape


def test_load_accepts_a_prebuilt_index(view):
    from CADViewer_Enhanced_Final import main as cad_main

    drawing = _drawing()
    prebuilt = cad_main.build_snap_data(drawing)
    view.load(drawing, prebuilt)

    assert view.snap_index is prebuilt[1]
    assert view.snap_segments is prebuilt[0]


def test_build_snap_data_returns_none_for_an_empty_drawing():
    from types import SimpleNamespace

    from CADViewer_Enhanced_Final import main as cad_main

    empty = SimpleNamespace(polylines=[], layers={}, texts=[], unit_scale=1.0)
    assert cad_main.build_snap_data(empty) == (None, None)
    # A single-point polyline has no segment either.
    point = SimpleNamespace(
        polylines=[SimpleNamespace(points=[(0.0, 0.0)], closed=False, layer="")],
        layers={}, texts=[], unit_scale=1.0)
    assert cad_main.build_snap_data(point) == (None, None)


def test_build_snap_data_is_geometrically_consistent():
    """The index built off-thread must equal one built anywhere else."""
    from CADViewer_Enhanced_Final import main as cad_main

    drawing = _drawing(120)
    a = cad_main.build_snap_data(drawing)
    b = cad_main.build_snap_data(drawing)
    assert a[1].segments == b[1].segments
    assert a[1].intersections == b[1].intersections
    assert a[1].vertices == b[1].vertices
    assert a[1].midpoints == b[1].midpoints
    assert math.isfinite(a[1].cell)
