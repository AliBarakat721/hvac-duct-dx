# CADViewer Enhanced

A PySide6 desktop viewer for CAD floor plans (DXF natively, DWG via an external
converter) with automatic room detection, manual drawing, Magic Fill, a full
room-editing workflow, undo/redo and a shared geometry engine.

> **2.1.0 — Advanced Object Snap.** Draw Room now snaps to endpoints, true wall
> intersections, midpoints and the nearest point on a wall, with a live
> constant-size yellow marker and a configurable priority. A spatial
> `SnapIndex` keeps it responsive on large plans. See `CHANGELOG.md`; the suite
> is now **183 tests** (39 new in `tests/test_object_snap.py`).
>
> **2.0.1 — independent-review remediation.** Unit scaling in the detection
> engine, planarized graph faces (outer rooms with column holes are preserved),
> closed-polyline Magic Fill, one-to-one gap bridging, a real Raster/AI fallback
> mode with per-detector error reporting, unit propagation to existing rooms and
> a proper worker shutdown have all been fixed. See `CHANGELOG.md`; the suite is
> now **144 tests** (8 new regression tests in `tests/test_review_regressions.py`).

---

## 1. Requirements

| Item | Version |
|------|---------|
| Python | **3.9 – 3.12** (developed and tested on 3.11) |
| OS | Windows 10/11, Linux, macOS |
| RAM | 4 GB minimum, 8 GB recommended for large plans |

Python 3.11 is the reference version. Python 3.12 works; 3.13 has not been
validated against every optional dependency.

---

## 2. Installation

### 2.1 Create a virtual environment

Linux / macOS:

```bash
cd CADViewer_Enhanced_Final
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Windows (PowerShell):

```powershell
cd CADViewer_Enhanced_Final
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

If PowerShell refuses to run the activation script, run once:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

### 2.2 Optional: AI-assisted detection

The third detection layer uses Ultralytics YOLOv8 segmentation. It is
**optional** — without it the application still detects rooms from vector
geometry, graph cycles and raster analysis.

```bash
pip install -r requirements-ai.txt
```

If `ultralytics` or `torch` is missing, AI detection is skipped gracefully and
the detection report says so; nothing crashes.

### 2.3 Optional: development / tests

```bash
pip install -r requirements-dev.txt
```

---

## 3. Running the application

Linux / macOS:

```bash
./run.sh
```

Windows:

```bat
run.bat
```

Or directly:

```bash
python main.py
```

The verified startup command is `python main.py` from the project root (the
directory that contains `main.py`).

---

## 4. Supported input formats

| Format | Support | Notes |
|--------|---------|-------|
| `.dxf` | Native | Read with `ezdxf`. All common entities: LINE, LWPOLYLINE, POLYLINE, ARC, CIRCLE, HATCH, TEXT/MTEXT, INSERT blocks. |
| `.dwg` | External | Requires a converter on `PATH`: ODA File Converter, or `dwg2dxf` from LibreDWG. The app converts DWG → DXF into a temp folder and then reads it. Without a converter you get a clear message, not a crash. |

Units: the drawing unit is read from the DXF `$INSUNITS` header when present and
can be overridden from the **Units** selector in the toolbar (mm, cm, inch, ft,
m). All reported areas are in square metres and perimeters in metres.

---

## 5. Main features

### 5.1 Room detection

* **Detect Rooms** (`Ctrl+R`) runs the ensemble detector: vector boundaries
  (HATCH / closed polylines), wall-network polygonization with progressive
  door-gap bridging, graph cycle detection and optional raster/AI layers.
* Candidates are merged by geometric similarity: IoU ≥ 0.70 plus containment
  ≥ 0.98 counts as the same room, so one room never appears twice.
* Every room carries a stable id, source, confidence (only when it can be
  justified), validation status and warnings.
* Detection runs on a background thread — the window never freezes.
* A **preview dialog** lists the candidates with area, perimeter, confidence
  and status. Accept the ones you want; existing manual rooms are preserved.

### 5.2 Magic Fill

Click inside an enclosed region and the boundary is extracted from the actual
wall geometry. The **Magic gap (m)** spin box controls how wide an opening may
be bridged (0 – 2 m, never larger automatically). The candidate is drawn as a
dashed outline with a seed marker before you accept it. Invalid geometry is
rejected with the reason, and overlapping rooms require explicit confirmation.

### 5.3 Draw Room

* Smart snapping to endpoints, midpoints, real intersections, existing room
  vertices and wall corners, with a configurable pixel tolerance.
* **Snap** toggle (`F9`) and **Orthogonal** mode (`F8`) for 90° segments.
* Live area and perimeter while drawing, using the same geometry engine that
  validates the finished room.
* Undo last vertex, finish, cancel; the active snap point and its type are
  shown on the canvas.

### 5.4 Room editing

Right-click a room for Rename, Change Color, Reset Color, Edit Polygon, Merge,
Split, Isolate and Delete. Merge and Split are *safe*: if the operation is not
geometrically possible the original room is left untouched and you get the
reason. Delete asks for confirmation.

* **Edit Polygon** — drag corners, double-click an edge to add a vertex,
  right-click a corner to remove it, `Enter` to confirm, `Esc` to cancel.
* **Undo / Redo** (`Ctrl+Z` / `Ctrl+Shift+Z`) covers creation, deletion, rename,
  colour changes, polygon edits, merge, split and manual repairs.
* Selection is synchronised between the canvas, the table and the internal
  state.

### 5.5 Display

* **Labels** toggle — room name, area and perimeter on the plan.
* **Focus Room** — dims everything except the selected room; turning it off
  restores the exact original styles.
* **Color by Area** — deterministic red → yellow → green scale with a legend
  dock showing the small/large bounds. Original room colours are preserved.
* **Validation Report** — counts of valid/warning/invalid rooms plus a list of
  overlaps, duplicates, open boundaries, self-intersections, zero-area and
  suspiciously sized rooms.
* **Find Gaps / Repair...** — lists small wall openings in metres and previews
  a non-destructive repair at a chosen tolerance. The drawing itself is never
  modified.

---

## 6. Running the tests

```bash
QT_QPA_PLATFORM=offscreen python -m pytest -q
```

On Windows PowerShell:

```powershell
$env:QT_QPA_PLATFORM="offscreen"; python -m pytest -q
```

`QT_QPA_PLATFORM=offscreen` is required on headless machines; the suite drives
real Qt widgets and simulated mouse/keyboard events.

The suite is deterministic: it uses synthetic in-memory drawings and never
needs a real CAD file, network access or AI models.

---

## 7. Project layout

```
CADViewer_Enhanced_Final/
├── main.py                  # Qt application, tools, undo/redo, dialogs
├── core.py                  # Room + Drawing models
├── geometry_engine.py       # single source of truth for all geometry
├── rooms.py                 # detection pipeline, gap/repair helpers
├── ensemble_detector.py     # multi-method candidate fusion
├── graph_room_detector.py   # graph-cycle detection
├── auto_room_detector.py    # automatic layer selection
├── fallback_room_detector.py# raster / heuristic fallback
├── room_detection/          # optional AI detection package
├── readers/                 # DXF / DWG readers
├── tests/                   # pytest suite
├── requirements.txt
├── requirements-ai.txt
├── requirements-dev.txt
├── run.sh
├── run.bat
├── README.md
├── README_AR.md
└── CHANGELOG.md
```

---

## 8. Troubleshooting

**`qt.qpa.plugin: Could not load the Qt platform plugin "xcb"`**
Install the X libraries: `sudo apt install libxcb-cursor0 libxkbcommon-x11-0`.

**`ModuleNotFoundError: No module named 'shapely'`**
You are probably not inside the virtual environment. Activate it and reinstall
`requirements.txt`.

**DWG file opens with an error**
Install ODA File Converter or LibreDWG and make sure `dwg2dxf` is on `PATH`, or
export the plan to DXF from your CAD application.

**Areas look 1000× too large**
The drawing unit is wrong. Change the **Units** selector in the toolbar.

**Detection finds nothing**
Check that the wall layers are enabled in the Layers dock and that the walls
form closed loops. Use **Find Gaps / Repair...** to see where the boundary is
open, or raise the **Magic gap (m)** tolerance slightly.

**AI detection is skipped**
`ultralytics` is not installed. This is expected and non-fatal.

---

## 9. Known limitations

* DWG support depends entirely on an external converter.
* AI detection requires the optional `ultralytics`/`torch` stack and a model
  file; it is the lowest-priority detection layer and never overrides vector
  geometry on its own.
* Room detection works on 2D plan geometry; 3D solids are ignored.
* Very large plans (> 100k entities) may take several seconds to detect; the UI
  stays responsive because detection runs off the GUI thread.
