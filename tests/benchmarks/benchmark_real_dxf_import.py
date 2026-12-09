#!/usr/bin/env python3
"""Opt-in baseline benchmark for the real CADViewer DXF fixture.

Run from the repository root:
    QT_QPA_PLATFORM=offscreen python tests/benchmarks/benchmark_real_dxf_import.py

The script deliberately records the current synchronous GUI-rendering stall.
It is a measurement harness, not a pass/fail test: compare results on the same
machine before and after the incremental-rendering implementation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import resource
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from CADViewer_Enhanced_Final.main import CadView, build_snap_data
from CADViewer_Enhanced_Final.readers.dxf_reader import DxfReader


def peak_rss_mib() -> float:
    """Return process peak RSS in MiB (Linux reports KiB; macOS reports bytes)."""
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        value /= 1024 * 1024
    else:
        value /= 1024
    return round(value, 2)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "dxf",
        nargs="?",
        default="tests/fixtures/dxf/SchoolProjectEngineersHouse.dxf",
        help="DXF path (defaults to the committed real-world fixture)",
    )
    args = parser.parse_args()
    path = Path(args.dxf).resolve()
    if not path.is_file():
        parser.error(f"DXF file does not exist: {path}")

    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    timings: dict[str, float] = {}
    rss: dict[str, float] = {}

    started = time.perf_counter()
    drawing = DxfReader().read(str(path))
    timings["parse_seconds"] = round(time.perf_counter() - started, 4)
    rss["after_parse_mib"] = peak_rss_mib()

    started = time.perf_counter()
    snap_segments, snap_index = build_snap_data(drawing)
    timings["snap_index_seconds"] = round(time.perf_counter() - started, 4)
    rss["after_snap_index_mib"] = peak_rss_mib()

    app = QApplication.instance() or QApplication([])
    view = CadView(lambda *_: None, lambda *_: None)
    view.resize(1280, 800)

    ticks = [time.perf_counter()]
    timer = QTimer()
    timer.setInterval(20)
    timer.timeout.connect(lambda: ticks.append(time.perf_counter()))
    timer.start()

    started = time.perf_counter()
    view.load(drawing, (snap_segments, snap_index))
    timings["gui_load_call_seconds"] = round(time.perf_counter() - started, 4)
    rss["after_gui_load_mib"] = peak_rss_mib()

    # Let queued timer events run after load so the first interval includes any
    # synchronous GUI stall caused by the load call.
    deadline = time.perf_counter() + 0.35
    while time.perf_counter() < deadline:
        app.processEvents()
        time.sleep(0.002)
    timer.stop()

    gaps = [b - a for a, b in zip(ticks, ticks[1:])]
    result = {
        "fixture": str(path),
        "file_size_bytes": path.stat().st_size,
        "sha256": digest,
        "polylines": len(drawing.polylines),
        "texts": len(drawing.texts),
        "layers": len(drawing.layers),
        "snap_segments": len(snap_index.segments) if snap_index else 0,
        "snap_vertices": len(snap_index.vertices) if snap_index else 0,
        "snap_intersections": len(snap_index.intersections) if snap_index else 0,
        "rendered_scene_items": len(view.scene().items()),
        "timings": timings,
        "peak_rss": rss,
        "gui_timer": {
            "interval_ms": 20,
            "ticks_observed": len(ticks),
            "max_gap_seconds": round(max(gaps, default=0.0), 4),
        },
    }
    print(json.dumps(result, indent=2, sort_keys=True))

    view.close()
    view.deleteLater()
    app.processEvents()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
