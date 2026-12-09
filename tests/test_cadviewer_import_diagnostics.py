"""Opt-in, behavior-preserving timing diagnostics for large CAD imports.

Run with:
  HVAC_CAD_IMPORT_DIAGNOSTICS=1 \
  HVAC_CAD_DIAGNOSTIC_DXF=/absolute/path/to/drawing.dxf \
  python -m pytest -s -q tests/test_cadviewer_import_diagnostics.py

For a unitless DXF, also set HVAC_CAD_DIAGNOSTIC_UNITS to mm, cm, inch, ft, or m.
The diagnostic reports timings; it deliberately does not enforce a performance
threshold or change the import/rendering algorithms.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import threading
import time

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("ezdxf")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QThread, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


pytestmark = pytest.mark.skipif(
    os.environ.get("HVAC_CAD_IMPORT_DIAGNOSTICS") != "1",
    reason="set HVAC_CAD_IMPORT_DIAGNOSTICS=1 to run the opt-in CAD timing diagnostic",
)


def _thread_snapshot(app):
    current = QThread.currentThread()
    return {
        "python_name": threading.current_thread().name,
        "python_ident": threading.get_ident(),
        "qt_is_gui_thread": current == app.thread(),
        "qt_thread_name": current.objectName(),
    }


def _write_synthetic_dxf(path: Path) -> Path:
    """Create a deterministic large DXF when no real drawing path is supplied."""
    import ezdxf

    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 6  # metres
    modelspace = doc.modelspace()
    for i in range(30000):
        x = (i % 200) * 150.0
        y = (i // 200) * 5.0
        modelspace.add_lwpolyline([(x, y), (x + 100.0, y)], close=False)
    for i in range(800):
        y = (i + 0.5) * (800.0 / 800)
        modelspace.add_lwpolyline([(0.0, y), (30000.0, y + 0.5)], close=False)
    doc.saveas(str(path))
    return path


def test_report_large_dxf_import_phase_timings(monkeypatch):
    """Measure parse, snap-index, GUI apply/render, and event-loop responsiveness."""
    # The explicit fixtures are avoided so this diagnostic remains runnable as
    # a single opt-in test file and can use a user-supplied production DXF.
    app = QApplication.instance() or QApplication([])
    from integration.cadviewer_adapter import CadViewerAdapter

    supplied = os.environ.get("HVAC_CAD_DIAGNOSTIC_DXF")
    if supplied:
        drawing_path = Path(supplied).expanduser().resolve()
        if not drawing_path.is_file():
            pytest.fail(f"HVAC_CAD_DIAGNOSTIC_DXF is not a file: {drawing_path}")
    else:
        temp_dir = tempfile.TemporaryDirectory(prefix="cad-import-diagnostic-")
        drawing_path = _write_synthetic_dxf(Path(temp_dir.name) / "large.dxf")

    adapter = CadViewerAdapter()
    lock = threading.Lock()
    events: list[dict] = []
    ticks: list[float] = []

    def mark(stage, edge, started=None, details=None):
        now = time.monotonic()
        item = {
            "stage": stage,
            "edge": edge,
            "time_monotonic": now,
            **_thread_snapshot(app),
        }
        if started is not None:
            item["duration_s"] = round(now - started, 6)
        if details:
            item["details"] = details
        with lock:
            events.append(item)
        return now

    def timed(stage, function, details_for_result=None):
        def wrapped(*args, **kwargs):
            started = mark(stage, "start")
            try:
                result = function(*args, **kwargs)
                details = details_for_result(result) if details_for_result else None
                mark(stage, "end", started, details)
                return result
            except BaseException as exc:
                mark(stage, "error", started, {"error": repr(exc)})
                raise
        return wrapped

    cad = adapter._cad_module
    original_open = cad.open_drawing
    original_snap = cad.build_snap_data
    original_worker_run = cad.Worker.run
    original_apply = adapter.viewer._apply_drawing
    original_load = adapter.viewer.view.load
    original_cluster = cad.main_cluster_rect
    original_refresh = adapter.viewer.refresh_rooms

    # Split the reader stage further: ezdxf file parsing versus conversion of
    # entities into the application's Drawing model.
    reader_instances = cad.open_drawing.__globals__.get("READERS", ())
    dxf_reader = next(
        (reader for reader in reader_instances if ".dxf" in reader.extensions),
        None,
    )
    if dxf_reader is not None:
        reader_class = type(dxf_reader)
        original_reader_read = reader_class.read
        original_reader_walk = reader_class._walk
        reader_globals = original_reader_read.__globals__
        ezdxf_module = reader_globals.get("ezdxf")
        monkeypatch.setattr(
            reader_class, "read",
            timed("DxfReader.read", original_reader_read),
        )
        monkeypatch.setattr(
            reader_class, "_walk",
            timed("DxfReader._walk", original_reader_walk),
        )
        if ezdxf_module is not None:
            monkeypatch.setattr(
                ezdxf_module, "readfile",
                timed("ezdxf.readfile", ezdxf_module.readfile),
            )

    def drawing_details(drawing):
        polylines = getattr(drawing, "polylines", ())
        return {
            "polyline_count": len(polylines),
            "vertex_count": sum(len(getattr(polyline, "points", ())) for polyline in polylines),
            "text_count": len(getattr(drawing, "texts", ())),
            "layer_count": len(getattr(drawing, "layers", {})),
        }

    def snap_details(result):
        segments, index = result
        return {
            "snap_segment_array_count": 0 if segments is None else int(len(segments[0])),
            "index_segment_count": 0 if index is None else len(index.segments),
            "intersection_count": 0 if index is None else len(index.intersections),
            "vertex_count": 0 if index is None else len(index.vertices),
            "midpoint_count": 0 if index is None else len(index.midpoints),
        }

    def load_details(_result):
        return {
            "scene_item_count": len(adapter.viewer.view.scene().items()),
            "layer_item_count": sum(
                len(items) for items in adapter.viewer.view.layer_items.values()
            ),
        }

    monkeypatch.setattr(cad, "open_drawing",
                        timed("open_drawing", original_open, drawing_details))
    monkeypatch.setattr(cad, "build_snap_data",
                        timed("build_snap_data", original_snap, snap_details))
    monkeypatch.setattr(cad.Worker, "run",
                        timed("worker_total", original_worker_run))
    monkeypatch.setattr(adapter.viewer, "_apply_drawing",
                        timed("_apply_drawing", original_apply))
    monkeypatch.setattr(adapter.viewer.view, "load",
                        timed("CadView.load", original_load, load_details))
    monkeypatch.setattr(cad, "main_cluster_rect",
                        timed("main_cluster_rect", original_cluster))
    monkeypatch.setattr(adapter.viewer, "refresh_rooms",
                        timed("refresh_rooms", original_refresh))

    timer = QTimer()
    timer.setInterval(50)
    timer.timeout.connect(lambda: ticks.append(time.monotonic()))
    timer.start()

    completed: list[str] = []
    errors: list[str] = []
    loop = QEventLoop()

    def on_done(units):
        mark("import_callback", "done", details={"resolved_units": units})
        completed.append(units)
        loop.quit()

    def on_error(message):
        mark("import_callback", "error", details={"message": str(message)})
        errors.append(str(message))
        loop.quit()

    explicit_units = os.environ.get("HVAC_CAD_DIAGNOSTIC_UNITS") or None
    timeout = QTimer()
    timeout.setSingleShot(True)
    timeout.timeout.connect(loop.quit)
    timeout.start(180000)
    poll_timer = QTimer()
    poll_timer.setInterval(25)
    poll_timer.timeout.connect(loop.quit)
    poll_timer.start()

    mark("diagnostic", "start", details={
        "drawing_path": str(drawing_path),
        "file_size_bytes": drawing_path.stat().st_size,
        "explicit_units": explicit_units,
    })
    adapter.import_dxf_async(str(drawing_path), explicit_units, on_done, on_error)
    while not completed and not errors and timeout.isActive():
        loop.exec()
        app.processEvents()

    timer.stop()
    timeout.stop()
    poll_timer.stop()
    mark("diagnostic", "end", details={
        "completed": bool(completed),
        "errors": errors,
        "timer_tick_count": len(ticks),
    })

    spans: dict[str, list[float]] = {}
    for event in events:
        if event["edge"] == "start":
            spans.setdefault(event["stage"], []).append(event["time_monotonic"])
        elif event["edge"] in ("end", "error"):
            starts = spans.get(event["stage"], [])
            if starts:
                started = starts.pop()
                spans.setdefault(f"{event['stage']}_intervals", []).append(
                    (started, event["time_monotonic"]))

    gaps = [
        (right - left, left, right)
        for left, right in zip(ticks, ticks[1:])
    ]
    phase_intervals = {
        key.removesuffix("_intervals"): value
        for key, value in spans.items() if key.endswith("_intervals")
    }
    gap_report = []
    for gap, left, right in sorted(gaps, reverse=True)[:10]:
        overlapping = [
            stage for stage, intervals in phase_intervals.items()
            if any(start < right and end > left for start, end in intervals)
        ]
        gap_report.append({
            "gap_s": round(gap, 6),
            "overlapping_phases": overlapping,
        })

    report = {
        "drawing_path": str(drawing_path),
        "file_size_bytes": drawing_path.stat().st_size,
        "timer_interval_ms": 50,
        "timer_tick_count": len(ticks),
        "max_timer_gap_s": round(max((gap for gap, _, _ in gaps), default=0.0), 6),
        "largest_timer_gaps": gap_report,
        "events": events,
    }
    print("\nCAD_IMPORT_DIAGNOSTIC=" + json.dumps(report, indent=2, sort_keys=True))

    worker = getattr(adapter.viewer, "_worker", None)
    if worker is not None and worker.isRunning():
        worker.wait(30000)
    adapter.close()

    assert completed, (
        f"DXF diagnostic import did not complete; errors={errors!r}, "
        f"timeout_active={timeout.isActive()}"
    )
