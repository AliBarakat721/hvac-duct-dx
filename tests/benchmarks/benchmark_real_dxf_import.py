#!/usr/bin/env python3
"""Benchmark the real CADViewer DXF import path.

Run from the repository root:
    QT_QPA_PLATFORM=offscreen python tests/benchmarks/benchmark_real_dxf_import.py PATH.dxf --mode async
    QT_QPA_PLATFORM=offscreen python tests/benchmarks/benchmark_real_dxf_import.py PATH.dxf --mode sync

The async mode exercises the same CadViewerAdapter.import_dxf_async() path as
the application, including parse, SnapIndex construction, render preparation,
and incremental scene population. Stage timings are captured without moving
work out of the path being measured.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import resource
import sys
import threading
import time
from pathlib import Path

# Make direct execution from any working directory resolve project packages.
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from integration.cadviewer_adapter import CadViewerAdapter


def peak_rss_mib() -> float:
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(value / (1024 * 1024 if sys.platform == "darwin" else 1024), 2)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("dxf", nargs="?", default="tests/fixtures/dxf/SchoolProjectEngineersHouse.dxf")
    parser.add_argument("--mode", choices=("sync", "async"), default="async")
    parser.add_argument("--units", choices=("mm", "cm", "inch", "ft", "m"))
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--max-gui-gap", type=float, default=2.0,
                         help="fail async mode if the event loop stalls longer than this")
    args = parser.parse_args()
    path = Path(args.dxf).resolve()
    if not path.is_file():
        parser.error(f"DXF file does not exist: {path}")
    if args.timeout < 1:
        parser.error("--timeout must be positive")

    app = QApplication.instance() or QApplication([])
    adapter = CadViewerAdapter()
    stages: dict[str, dict] = {}
    rss: dict[str, float] = {"before_import_mib": peak_rss_mib()}

    def instrument(name, original):
        def measured(*a, **kw):
            started = time.perf_counter()
            try:
                return original(*a, **kw)
            finally:
                stages[name] = {
                    "seconds": round(time.perf_counter() - started, 4),
                    "thread": threading.current_thread().name,
                }
        return measured

    cad = adapter._cad_module
    cad.open_drawing = instrument("parse", cad.open_drawing)
    cad.build_snap_data = instrument("snap_index", cad.build_snap_data)
    cad.prepare_render_data = instrument("render_preparation", cad.prepare_render_data)

    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    ticks = [time.perf_counter()]
    timer = QTimer()
    timer.setInterval(20)
    timer.timeout.connect(lambda: ticks.append(time.perf_counter()))
    timer.start()

    started = time.perf_counter()
    error = []

    if args.mode == "sync":
        try:
            resolved = adapter.import_dxf(path, args.units)
        except Exception as exc:
            error.append(str(exc))
            resolved = None
    else:
        loop = QEventLoop()
        deadline = QTimer()
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)

        def done(units):
            nonlocal resolved
            resolved = units
            loop.quit()

        def failed(message):
            error.append(message)
            loop.quit()

        resolved = None
        adapter.import_dxf_async(path, args.units, done, failed)
        deadline.start(args.timeout * 1000)
        loop.exec()
        deadline.stop()
        if resolved is None and not error:
            error.append(f"Import timed out after {args.timeout} seconds")

    total = time.perf_counter() - started
    # Drain queued Qt events after the final callback and include those in the
    # event-loop responsiveness measurement.
    end = time.perf_counter() + 0.12
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.002)
    timer.stop()

    if error:
        adapter.close()
        print(json.dumps({"error": error[0], "mode": args.mode, "stages": stages}, indent=2))
        return 1

    drawing = adapter.viewer.drawing
    snap_index = adapter.viewer.view.snap_index
    gaps = [b - a for a, b in zip(ticks, ticks[1:])]
    rss["after_import_mib"] = peak_rss_mib()
    result = {
        "mode": args.mode,
        "file": str(path),
        "file_size_bytes": path.stat().st_size,
        "sha256": digest,
        "resolved_units": resolved,
        "entities": {
            "polylines": len(drawing.polylines),
            "texts": len(drawing.texts),
            "layers": len(drawing.layers),
            "snap_segments": len(snap_index.segments) if snap_index else 0,
            "snap_vertices": len(snap_index.vertices) if snap_index else 0,
            "snap_intersections": len(snap_index.intersections) if snap_index else 0,
            "scene_items": len(adapter.viewer.view.scene().items()),
        },
        "total_import_seconds": round(total, 4),
        "stages": stages,
        "peak_rss_mib": rss,
        "gui_timer": {
            "interval_ms": 20,
            "ticks_observed": len(ticks),
            "max_gap_seconds": round(max(gaps, default=0.0), 4),
        },
    }
    print(json.dumps(result, indent=2, sort_keys=True))
    adapter.close()
    app.processEvents()
    if args.mode == "async" and result["gui_timer"]["max_gap_seconds"] > args.max_gui_gap:
        print(
            f"GUI event-loop gap {result['gui_timer']['max_gap_seconds']:.3f}s "
            f"exceeded {args.max_gui_gap:.3f}s",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
