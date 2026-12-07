# Changelog

## 2.1.0 — Advanced Object Snap (OSNAP)

### Added
- **Four object-snap modes** for the Draw Room tool, resolved by the single
  canonical `geometry_engine.compute_snap()`:
  - **Endpoint** — start/end of every CAD segment (horizontal, vertical, diagonal).
  - **Intersection** — true intersections of two segments, including crossings
    that are not an endpoint of either wall; parallel/collinear lines and the
    infinite extensions of non-crossing segments never produce a false hit.
  - **Midpoint** — exact geometric midpoint of a segment.
  - **Nearest** — perpendicular projection of the cursor, clamped to the
    segment (no snapping onto the extension). Opt-in, like AutoCAD.
- **Live yellow snap marker** (plus a black halo for light backgrounds and a
  snap-type label) drawn with `ItemIgnoresTransformations`, so it keeps a
  constant device-pixel size at every zoom level. It is evaluated on every
  mouse move — including before the first click — and hidden when no candidate
  is within tolerance. The marker is anchored to the exact coordinate that is
  used when the vertex is committed.
- **Configurable priority** — Endpoint > Intersection > Midpoint > Nearest by
  default, with a `View ▸ Object Snap ▸ Snap Priority` submenu that promotes
  any one mode. Per-mode toggles live in the same submenu.
- **`SnapIndex`** — a uniform-grid spatial index (separate segment and point
  grids) built once per drawing load. Cursor moves only touch nearby cells;
  intersections are precomputed per cell pair instead of an all-pairs scan, so
  drawings with thousands of segments stay responsive. The index is rebuilt
  whenever a drawing is loaded.

### Changed
- Snap tolerance is measured in **screen pixels** (`snap_tol_px = 12`) and
  converted to world units through the current view transform, so the snap
  distance feels identical at every zoom level.
- Object snap now takes precedence over Ortho / Shift locking; a weak
  "nearest" hit never defeats an explicit Ortho lock.
- The old scene-unit marker (`r = span * 0.004`) was replaced by the
  constant-size device-pixel marker.

### Tests
- 39 new tests in `tests/test_object_snap.py` covering every mode, the priority
  resolver, screen-pixel tolerance across zoom, marker appear/follow/hide,
  constant marker size, exact snapped coordinates when drawing, Ortho + Snap
  together, Draw Rectangle and click-through. Suite: **183 passed**.

## 2.0.1 — Independent-review remediation (P1 fixes)

### Fixed
- **Unit scaling in `RoomDetectionEngine`**: polygon coordinates were converted
  to metres but `area_m2` / `perimeter_m` were left in drawing units. A 4×4 m
  room drawn in millimetres reported 16,000,000 m² instead of 16 m². Area is
  now multiplied by `scale ** 2` and perimeter by `scale`; holes are subtracted.
- **Graph detector deleted outer rooms**: the `inner == 0` cycle filter dropped
  any room containing a smaller ring. A 10×10 m room with a 1×1 m column kept
  only the 1 m² column. Rooms are now rebuilt as planarized faces
  (`polygonize`) and inner rings become `Room.holes`; the outer face is kept.
- **Magic Fill ignored `closed=True` polylines**: a closed 4-vertex square with
  no repeated first point produced `None`. The ring is now closed explicitly
  without duplicating the point.
- **Gap bridging could reuse a loose end**: every pair within tolerance marked
  both ends, so one end spawned several bridges (phantom walls, false triangles,
  room splits as tolerance grew). Matching is now one-to-one, nearest-first,
  and the nearest-linework pass never targets another loose end.
- **Ensemble never used Raster/AI as a real fallback**: a lone Raster/AI result
  was discarded even when Vector and Graph found nothing. Detection now has an
  explicit **consensus** mode and **fallback** mode (validity, area, confidence
  and overlap gates). Detector exceptions and per-detector reasons are recorded
  in `last_report` instead of being silently swallowed.
- **Unit changes left rooms stale**: `change_units` updated
  `Drawing.unit_scale` but not existing `Room.unit_scale`, so the table and
  `Room.area_m2()` disagreed. Both are now updated together.
- **`closeEvent` capped the worker wait at 3000 ms**, risking destruction of a
  live `QThread`. It now requests interruption and waits without a timeout.
- **Magic Fill layer policy**: furniture/symbol/HATCH layers are excluded
  uniformly (same policy as graph detection), and the topology cache is keyed on
  a geometry content hash instead of `len(drawing.polylines)`.
- **Confidence is never fabricated**: `RoomResult.confidence` defaults to
  `None`, not `1.0`, and carries the detector's own score.

### Added
- `tests/test_review_regressions.py` (8 tests) reproducing every P1 scenario:
  mm-unit area/perimeter, room-with-column, closed-polyline Magic Fill,
  one-to-one bridging, Raster-only fallback, detector-error reporting, unit
  propagation and worker shutdown.

### Tests
- 144 tests pass headlessly (`QT_QPA_PLATFORM=offscreen python -m pytest -q`).

## 2.0.0 — Unified geometry engine and full room workflow

### Added
- `geometry_engine.py`: one shared geometry module (area/perimeter, centroid,
  point-in-polygon, validation, IoU, dedupe, snapping, orthogonal projection,
  gap finding, polygon merge/split) used by the UI and every detector.
- Unified `Room` model with stable `uid`, name, ordered polygon, holes, area,
  perimeter, colour, source, confidence, validation status and warnings,
  plus `clone()` and unit-aware `area_m2()` / `perimeter_m()`.
- Detection preview dialog with per-room keep/reject, confidence and status.
- Validation report (`View ▸ Validation Report`) listing overlaps, duplicates,
  open boundaries, self-intersections, zero-area and suspicious rooms.
- Gap detection and non-destructive repair preview
  (`Rooms ▸ Find Gaps / Repair...`) with a configurable tolerance in metres.
- Magic Fill preview with seed marker, dashed candidate boundary, validation
  and overlap confirmation.
- Draw Room: smart snapping (endpoint, midpoint, intersection, room vertex,
  wall corner), Snap toggle (`F9`), Orthogonal mode (`F8`), live area and
  perimeter, snap marker with type label.
- Room context menu: Rename, Change Color, Reset Color, Edit Polygon, Merge,
  Split, Isolate, Delete (with confirmation).
- Undo/redo (`Ctrl+Z` / `Ctrl+Shift+Z`) for creation, deletion, rename,
  colour, polygon edits, merge, split and manual repair.
- Colour-by-area legend dock with deterministic red→yellow→green scale.
- `tests/test_geometry_engine.py`, `tests/test_room_ops.py`,
  `tests/test_ui_enhanced.py` (77 new tests, 136 total).
- `README.md`, updated `README_AR.md`, `requirements-dev.txt`, `run.sh`,
  `run.bat`.

### Changed
- `rooms.py` now delegates all geometry primitives to `geometry_engine`.
- Duplicate suppression uses canonical IoU (0.70) + containment (0.98)
  instead of ad-hoc intersection maths.
- Ensemble fusion uses the shared `iou()` helper and boosts confidence when
  several independent methods agree.
- Merge/split are safe: on failure the original room is left untouched and
  the reason is shown.
- `requirements-ai.txt` fixed (literal `\n` escapes removed).

### Fixed
- Confidence values no longer exceed 1.0 for well-shaped rooms.
- Duplicate vertices are detected on the raw ring instead of being silently
  normalised away before validation.
- Temporary Magic Fill preview graphics are removed on accept, cancel, error
  and reload.
- Background worker is waited on when the window closes, removing the
  `QThread: Destroyed while thread is still running` warning.
