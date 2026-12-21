#!/usr/bin/env python3
"""Acceptance suite for the end-to-end CADViewer import path.

Unlike the unit tests, this module deliberately drives the production adapter,
worker thread, SnapIndex construction, render preparation, and incremental Qt
scene population.  It creates deterministic DXF profiles so the suite can run
without proprietary customer drawings, then also exercises the checked-in
real-world fixture when ``--profile ci`` or ``--profile full`` is selected.

Examples (from the repository root)::

    QT_QPA_PLATFORM=offscreen python tests/benchmarks/cadviewer_performance_acceptance.py
    QT_QPA_PLATFORM=offscreen python tests/benchmarks/cadviewer_performance_acceptance.py --profile full

The JSON report is intended to be retained as a CI artifact.  Thresholds are
explicit command-line options rather than hidden assertions so Fedora/manual
runs can use hardware-appropriate limits while preserving the same scenarios.
"""
from __future__ import annotations

import argparse
import gc
import json
import os
from pathlib import Path
import resource
import sys
import tempfile
import threading
import time
from dataclasses import dataclass

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import ezdxf
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from integration.cadviewer_adapter import CadViewerAdapter


@dataclass(frozen=True)
class Profile:
    name: str
    polylines: int
    points: int
    closed: bool = False
    dense: bool = False


def rss_mib() -> float:
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(value / (1024 * 1024 if sys.platform == "darwin" else 1024), 2)


def live_rss_mib() -> float:
    """Return current RSS, unlike ``ru_maxrss`` which is process-lifetime peak RSS."""
    if sys.platform == "linux":
        page_size = os.sysconf("SC_PAGE_SIZE")
        resident_pages = int(Path("/proc/self/statm").read_text().split()[1])
        return round(resident_pages * page_size / (1024 * 1024), 2)
    # macOS has no portable procfs equivalent; peak RSS is the safest fallback.
    return rss_mib()


def write_profile(path: Path, profile: Profile) -> None:
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 6  # metres; no unit override is needed in the acceptance path
    msp = doc.modelspace()
    doc.layers.add("PERF", color=7)
    if profile.dense:
        # A predictable crossing grid catches accidental all-pairs candidate search.
        for i in range(profile.polylines // 2):
            x = float(i) * 10.0
            msp.add_line((x, 0), (x, float(profile.polylines) * 10), dxfattribs={"layer": "PERF"})
        for i in range(profile.polylines - profile.polylines // 2):
            y = float(i) * 10.0
            msp.add_line((0, y), (float(profile.polylines) * 10, y), dxfattribs={"layer": "PERF"})
    else:
        for index in range(profile.polylines):
            x = float(index % 100) * 20.0
            y = float(index // 100) * 20.0
            points = [(x + step * 2.0, y + ((index + step) % 3)) for step in range(profile.points)]
            if profile.closed:
                # Long, closed boundaries exercise the reader's closing segment and
                # render path without relying on a fragile hand-authored fixture.
                points = [
                    (x + 0.0, y + 0.0),
                    (x + 30.0, y + 0.0),
                    (x + 34.0, y + 12.0),
                    (x + 22.0, y + 28.0),
                    (x + 0.0, y + 24.0),
                ]
            msp.add_lwpolyline(points, close=profile.closed, dxfattribs={"layer": "PERF"})
    doc.saveas(path)


def pump_until(app, predicate, timeout_seconds: float) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.002)
    app.processEvents()
    return predicate()


def import_async(app, path: Path, timeout: float, max_gui_gap: float) -> dict:
    adapter = CadViewerAdapter()
    gaps: list[float] = []
    ticks: list[float] = [time.perf_counter()]
    timer = QTimer()
    timer.setInterval(20)
    timer.timeout.connect(lambda: ticks.append(time.perf_counter()))
    timer.start()
    done: list[str] = []
    errors: list[str] = []
    started = time.perf_counter()
    adapter.import_dxf_async(str(path), "m", done.append, errors.append)
    finished = pump_until(app, lambda: bool(done or errors), timeout)
    # Completion is intentionally after incremental rendering.  Drain queued
    # batches so scene_items is an acceptance result, not an intermediate count.
    rendered = pump_until(app, lambda: adapter.viewer._worker is None and not adapter.viewer.view._rendering, timeout)
    timer.stop()
    gaps = [b - a for a, b in zip(ticks, ticks[1:])]
    if not finished or not rendered:
        adapter.close()
        raise AssertionError(f"import did not complete: {path.name}; errors={errors}")
    if errors:
        adapter.close()
        raise AssertionError(f"import failed for {path.name}: {errors[0]}")
    drawing = adapter.viewer.drawing
    index = adapter.viewer.view.snap_index
    result = {
        "file": path.name,
        "seconds": round(time.perf_counter() - started, 4),
        "rss_mib": rss_mib(),
        "max_gui_gap_seconds": round(max(gaps, default=0.0), 4),
        "entities": {
            "polylines": len(drawing.polylines),
            "snap_segments": len(index.segments) if index else 0,
            "snap_intersections": len(index.intersections) if index else 0,
            "scene_items": len(adapter.viewer.view.scene().items()),
        },
        "resolved_units": done[0],
    }
    if result["max_gui_gap_seconds"] > max_gui_gap:
        adapter.close()
        raise AssertionError(
            f"GUI stalled for {result['max_gui_gap_seconds']:.3f}s on {path.name}; "
            f"limit is {max_gui_gap:.3f}s"
        )
    adapter.close()
    app.processEvents()
    return result


def repeated_imports(app, path: Path, count: int, timeout: float) -> dict:
    results = []
    adapter = CadViewerAdapter()
    viewer = adapter.viewer
    before_close = live_rss_mib()
    try:
        for _ in range(count):
            done: list[str] = []
            errors: list[str] = []
            adapter.import_dxf_async(str(path), "m", done.append, errors.append)
            if not pump_until(app, lambda: bool(done or errors), timeout):
                raise AssertionError("repeated import timed out")
            if errors:
                raise AssertionError(errors[0])
            if not pump_until(app, lambda: viewer._worker is None and not viewer.view._rendering, timeout):
                raise AssertionError("repeated import left worker/rendering active")
            results.append({"resolved_units": done[0], "scene_items": len(viewer.view.scene().items())})
    finally:
        if not adapter.close():
            raise AssertionError("repeated-import adapter did not close after worker completion")
        app.processEvents()
        del adapter
        gc.collect()
        app.processEvents()
    after_close = live_rss_mib()
    return {
        "runs": results,
        "live_rss_before_mib": before_close,
        "live_rss_after_close_mib": after_close,
        "live_rss_growth_mib": round(after_close - before_close, 2),
    }


def cancellation_case(app, path: Path, timeout: float) -> dict:
    adapter = CadViewerAdapter()
    original = adapter._cad_module.open_drawing
    original_apply = adapter.viewer._apply_drawing
    started = threading.Event()
    close_requested = False
    stale_applies: list[str] = []

    def delayed_open(value):
        started.set()
        time.sleep(0.15)
        return original(value)

    def guarded_apply(path_value, *args, **kwargs):
        if close_requested:
            stale_applies.append(str(path_value))
        return original_apply(path_value, *args, **kwargs)

    adapter._cad_module.open_drawing = delayed_open
    adapter.viewer._apply_drawing = guarded_apply
    done: list[str] = []
    errors: list[str] = []
    try:
        adapter.import_dxf_async(str(path), "m", done.append, errors.append)
        if not pump_until(app, started.is_set, 1.0):
            raise AssertionError("cancellation case never started worker")
        # This is the adapter lifecycle used by the workspace while an import
        # is active.  close() defers destruction until QThread ends.
        close_requested = True
        if adapter.close():
            raise AssertionError("cancellation close unexpectedly completed before worker finished")
        closed = pump_until(app, lambda: adapter.viewer._worker is None, timeout)
        if not closed:
            raise AssertionError("viewer did not finish deferred close")
        if not adapter.close():
            raise AssertionError("adapter did not close after cancelled worker finished")
        app.processEvents()
        if stale_applies:
            raise AssertionError(
                "cancelled import applied a stale result after close was requested: "
                + ", ".join(stale_applies)
            )
        if errors:
            raise AssertionError(f"cancellation surfaced an error: {errors[0]}")
        return {"closed": True, "completion_callbacks": len(done), "stale_applies": 0}
    finally:
        adapter._cad_module.open_drawing = original
        adapter.viewer._apply_drawing = original_apply
        if adapter.viewer._worker is not None:
            adapter.viewer._worker.wait()
        adapter.close()
        app.processEvents()


def reopen_case(app, path: Path, timeout: float) -> dict:
    closed = CadViewerAdapter()
    if not closed.close():
        raise AssertionError("fresh adapter did not close synchronously")
    app.processEvents()

    reopened = CadViewerAdapter()
    done: list[str] = []
    errors: list[str] = []
    try:
        reopened.import_dxf_async(str(path), "m", done.append, errors.append)
        if not pump_until(app, lambda: bool(done or errors), timeout):
            raise AssertionError("reopened adapter import timed out")
        if errors:
            raise AssertionError(errors[0])
        if not pump_until(
            app,
            lambda: reopened.viewer._worker is None and not reopened.viewer.view._rendering,
            timeout,
        ):
            raise AssertionError("reopened adapter left worker/rendering active")
        return {
            "closed_previous_adapter": True,
            "resolved_units": done[0],
            "scene_items": len(reopened.viewer.view.scene().items()),
        }
    finally:
        reopened.close()
        app.processEvents()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=("ci", "full"), default="ci")
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument("--max-gui-gap", type=float, default=2.0)
    parser.add_argument("--max-rss-delta-mib", type=float, default=900.0)
    parser.add_argument("--max-live-rss-growth-mib", type=float, default=256.0)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if args.timeout <= 0 or args.repeats < 2:
        parser.error("--timeout must be positive and --repeats must be at least 2")

    app = QApplication.instance() or QApplication([])
    before = rss_mib()
    live_before = live_rss_mib()
    results: dict[str, object] = {
        "profile": args.profile,
        "rss_before_mib": before,
        "live_rss_before_mib": live_before,
        "cases": {},
    }
    profiles = [
        Profile("small", 12, 5),
        Profile("medium", 240, 8),
        Profile("dense_intersections", 80, 2, dense=True),
        Profile("complex_closed_polylines", 80, 12, closed=True),
    ]
    if args.profile == "full":
        profiles.append(Profile("large", 1800, 10))

    with tempfile.TemporaryDirectory(prefix="cadviewer-acceptance-") as tmp:
        root = Path(tmp)
        paths: dict[str, Path] = {}
        for profile in profiles:
            path = root / f"{profile.name}.dxf"
            write_profile(path, profile)
            paths[profile.name] = path
            result = import_async(app, path, args.timeout, args.max_gui_gap)
            if result["entities"]["polylines"] == 0 or result["entities"]["scene_items"] == 0:
                raise AssertionError(f"{profile.name} produced no renderable geometry")
            if profile.dense and result["entities"]["snap_intersections"] == 0:
                raise AssertionError("dense_intersections produced no intersections")
            results["cases"][profile.name] = result

        repeated = repeated_imports(
            app, paths["medium"], args.repeats, args.timeout
        )
        if repeated["live_rss_growth_mib"] > args.max_live_rss_growth_mib:
            raise AssertionError(
                "repeated-import live RSS growth "
                f"{repeated['live_rss_growth_mib']:.2f} MiB exceeds "
                f"{args.max_live_rss_growth_mib:.2f} MiB"
            )
        results["cases"]["repeated_imports"] = repeated
        results["cases"]["import_cancellation"] = cancellation_case(app, paths["large" if "large" in paths else "medium"], args.timeout)
        results["cases"]["adapter_reopen"] = reopen_case(app, paths["medium"], args.timeout)

        if args.profile in {"ci", "full"}:
            real = REPO_ROOT / "tests/fixtures/dxf/SchoolProjectEngineersHouse.dxf"
            results["cases"]["real_world_large"] = import_async(app, real, args.timeout, args.max_gui_gap)

    gc.collect()
    app.processEvents()
    results["rss_after_mib"] = rss_mib()
    results["live_rss_after_mib"] = live_rss_mib()
    results["rss_delta_mib"] = round(results["rss_after_mib"] - before, 2)
    results["live_rss_growth_mib"] = round(results["live_rss_after_mib"] - live_before, 2)
    if results["rss_delta_mib"] > args.max_rss_delta_mib:
        raise AssertionError(
            f"RSS delta {results['rss_delta_mib']:.2f} MiB exceeds "
            f"{args.max_rss_delta_mib:.2f} MiB"
        )
    if results["live_rss_growth_mib"] > args.max_live_rss_growth_mib:
        raise AssertionError(
            f"live RSS growth {results['live_rss_growth_mib']:.2f} MiB exceeds "
            f"{args.max_live_rss_growth_mib:.2f} MiB"
        )
    print(json.dumps(results, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
