#!/usr/bin/env python3
"""Opt-in benchmark for real CAD import and GUI scene population.

Run from the repository root:
    QT_QPA_PLATFORM=offscreen python tests/benchmarks/benchmark_real_dxf_import.py
    QT_QPA_PLATFORM=offscreen python tests/benchmarks/benchmark_real_dxf_import.py --mode sync

Use --mode sync for the pre-fix synchronous path and --mode incremental for the
responsive renderer. Compare both modes on the same machine and fixture.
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

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from CADViewer_Enhanced_Final.main import (
    CadView,
    build_snap_data,
    prepare_render_data,
)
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
    parser.add_argument(
        "--mode",
        choices=("sync", "incremental"),
        default="incremental",
        help="synchronous compatibility path or incremental GUI rendering",
    )
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=64,
        help="number of scene items inserted per GUI event-loop turn",
    )
    args = parser.parse_args()
    if args.chunk_size < 1:
        parser.error("--chunk-size must be at least 1")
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
    snap_data = build_snap_data(drawing)
    timings["snap_index_seconds"] = round(time.perf_counter() - started, 4)
    rss["after_snap_index_mib"] = peak_rss_mib()

    prepared = None
    if args.mode == "incremental":
        started = time.perf_counter()
        prepared = prepare_render_data(drawing, snap_data)
        timings["render_preparation_seconds"] = round(time.perf_counter() - started, 4)
        rss["after_render_preparation_mib"] = peak_rss_mib()

    app = QApplication.instance() or QApplication([])
    view = CadView(lambda *_: None, lambda *_: None)
    view.resize(1280, 800)

    ticks = [time.perf_counter()]
    timer = QTimer()
    timer.setInterval(20)
    timer.timeout.connect(lambda: ticks.append(time.perf_counter()))
    timer.start()

    started = time.perf_counter()
    if args.mode == "sync":
        view.load(drawing, snap_data)
        schedule_seconds = time.perf_counter() - started
        completion_seconds = schedule_seconds
    else:
        loop = QEventLoop()
        view.load_incremental(
            drawing, prepared, chunk_size=args.chunk_size,
            on_finished=loop.quit,
        )
        schedule_seconds = time.perf_counter() - started
        if view._rendering:
            QTimer.singleShot(120000, loop.quit)
            loop.exec()
        if view._rendering:
            timer.stop()
            raise RuntimeError("incremental scene rendering did not finish within 120 seconds")
        completion_seconds = time.perf_counter() - started
    timings["gui_load_call_seconds"] = round(schedule_seconds, 4)
    timings["render_completion_seconds"] = round(completion_seconds, 4)
    rss["after_gui_render_mib"] = peak_rss_mib()

    # Allow a few timer intervals after the final batch so max-gap reporting
    # includes the complete GUI population phase, not only its first callback.
    deadline = time.perf_counter() + 0.12
    while time.perf_counter() < deadline:
        app.processEvents()
        time.sleep(0.002)
    timer.stop()

    gaps = [b - a for a, b in zip(ticks, ticks[1:])]
    result = {
        "render_mode": args.mode,
        "chunk_size": args.chunk_size if args.mode == "incremental" else None,
        "fixture": str(path),
        "file_size_bytes": path.stat().st_size,
        "sha256": digest,
        "polylines": len(drawing.polylines),
        "texts": len(drawing.texts),
        "layers": len(drawing.layers),
        "snap_segments": len(snap_data[1].segments) if snap_data[1] else 0,
        "snap_vertices": len(snap_data[1].vertices) if snap_data[1] else 0,
        "snap_intersections": len(snap_data[1].intersections) if snap_data[1] else 0,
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
