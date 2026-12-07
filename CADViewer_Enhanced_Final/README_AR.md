# CADViewer Enhanced — Drawing Viewer with Room Detection and Editing

A PySide6 desktop application for reading CAD drawings (DXF natively, and DWG through an
external converter), with automatic room detection, manual drawing, Magic Fill, full room
editing, undo/redo, and a single shared geometry engine used by all tools.

---

## 1. Requirements

| Item | Version |
|--------|---------|
| Python | **3.9 – 3.12** (tested: 3.11) |
| Operating system | Windows 10/11, Linux, macOS |
| Memory | 4 GB minimum, 8 GB for large drawings |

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

If PowerShell refuses to run the activation script:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

### 2.2 AI components (optional)

The third detection layer uses Ultralytics YOLOv8-seg and is entirely **optional**.
Without it, the program still runs and detects rooms using vector geometry, graph-based
methods, and raster processing.

```bash
pip install -r requirements-ai.txt
```

If `ultralytics` or `torch` is missing, the AI layer is quietly skipped and this is noted in
the detection report; the application does not crash.

### 2.3 Development and testing tools (optional)

```bash
pip install -r requirements-dev.txt
```

---

## 3. Running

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

The supported and verified launch command is `python main.py` from the project directory
(the directory containing `main.py`).

---

## 4. Supported formats

| Format | Support | Notes |
|--------|-------|---------|
| `.dxf` | Native | Read via `ezdxf`: LINE, LWPOLYLINE, POLYLINE, ARC, CIRCLE, HATCH, TEXT/MTEXT, INSERT. |
| `.dwg` | External | Requires a converter on `PATH`: ODA File Converter or `dwg2dxf` from LibreDWG. The program converts DWG to a temporary DXF and then reads it. Without a converter, a clear message appears instead of a crash. |

Units are read from the DXF `$INSUNITS` header when available and can be overridden from
the **Units** menu in the toolbar (mm, cm, inch, ft, m). All areas are displayed in square
meters and perimeters in meters.

---

## 5. Features

### 5.1 Room detection

- **Detect Rooms** (`Ctrl+R`) runs the combined engine: explicit boundaries (HATCH/
  closed polylines), then polygonization of the wall network with gradual door-opening
  bridging, then graph cycles, then optional raster/AI layers.
- Geometric deduplication of candidates: IoU ≥ 0.70 with containment ≥ 0.98 means they
  represent the same room, so the room is not duplicated.
- Each room has a stable ID, source, confidence score (only when calculable), validation
  status, and warnings.
- Detection runs in a background thread, so the interface does not freeze.
- **Preview window** displays candidates with area, perimeter, confidence, and status; accept
  only the candidates you want, while preserving existing manually created rooms.

### 5.2 Magic Fill

Click inside a closed area to extract its boundary from the actual wall geometry. **Magic gap (m)**
sets the maximum opening width that can be bridged (0 – 2 m, and it never exceeds 2 m
automatically). The candidate is drawn as a dashed boundary with a start-point marker before
acceptance. Invalid geometry is rejected with the reason given, and overlapping rooms require
explicit confirmation.

### 5.3 Draw Room

- Smart snapping to endpoints, edge midpoints, actual intersections, existing room vertices,
  and wall corners, with an adjustable tolerance distance.
- **Snap** (`F9`) and **Orthogonal** (`F8`) for drawing edges at 90° angles.
- Live area and perimeter during drawing, using the same geometry engine used for validation.
- Undo the last vertex, finish, cancel, and show the snap point and its type on the canvas.

### 5.4 Room editing

Right-click a room to access: rename, change color, reset color, edit polygon, merge, split,
isolate, and delete. Merge and split are **safe**: if the geometry operation cannot be
performed, the original room remains unchanged and the reason is provided. Deletion requires
confirmation.

- **Edit polygon** — drag vertices, double-click an edge to add a vertex, right-click a vertex
  to delete it, `Enter` to confirm, `Esc` to cancel.
- **Undo/redo** (`Ctrl+Z` / `Ctrl+Shift+Z`) covers creation, deletion, renaming, color changes,
  polygon editing, merge, split, and manual repair.
- Selection is synchronized between the canvas, table, and internal state.

### 5.5 Display

- **Labels** — room name, area, and perimeter on the drawing.
- **Focus Room** — dims everything except the selected room; when disabled, the exact original
  styles are restored.
- **Color by Area** — deterministic red → yellow → green gradient, with a legend showing the
  smallest and largest areas. Original room colors are not changed.
- **Validation Report** — counts of valid/warning/invalid rooms, and a list of overlaps,
  duplicates, open boundaries, self-intersections, zero-area shapes, and suspiciously sized rooms.
- **Find Gaps / Repair...** — lists small wall gaps in meters and previews a non-destructive
  repair using a selected tolerance. The original drawing is never modified.

---

## 6. Running tests

```bash
QT_QPA_PLATFORM=offscreen python -m pytest -q
```

On Windows PowerShell:

```powershell
$env:QT_QPA_PLATFORM="offscreen"; python -m pytest -q
```

`QT_QPA_PLATFORM=offscreen` is required on machines without a display because the tests run
real Qt widgets and simulate mouse and keyboard events. The tests are deterministic and use
synthetic in-memory drawings; they do not require a real CAD file, internet access, or AI models.

---

## 7. Project structure

```
CADViewer_Enhanced_Final/
├── main.py                  # Qt application, tools, undo/redo, and windows
├── core.py                  # Room and Drawing models
├── geometry_engine.py       # The single source for all geometry calculations
├── rooms.py                 # Detection pipeline, gap tools, and repair
├── ensemble_detector.py     # Combines results from multiple detection methods
├── graph_room_detector.py   # Detection through graph cycles
├── auto_room_detector.py    # Automatic layer selection
├── fallback_room_detector.py# Raster/heuristic fallback detection
├── room_detection/          # Optional AI detection package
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
The virtual environment was probably not activated. Activate it, then reinstall `requirements.txt`.

**DWG file produces an error**
Install ODA File Converter or LibreDWG and ensure `dwg2dxf` is on `PATH`, or export the
drawing to DXF from a CAD application.

**Areas are 1000 times larger**
The drawing units are incorrect. Change **Units** in the toolbar.

**Nothing is detected**
Make sure the wall layers are enabled in the Layers panel and that the walls form closed loops.
Use **Find Gaps / Repair...** to locate the opening, or increase **Magic gap (m)** slightly.

**AI detection skipped**
`ultralytics` is not installed. This is expected and harmless.

---

## 9. Known limitations

- DWG support depends entirely on an external converter.
- AI detection requires the optional `ultralytics`/`torch` package and a model file. It is the
  lowest-priority detection layer and does not independently supersede vector geometry.
- Detection operates on 2D drawing geometry; 3D solids are ignored.
- Very large drawings (> 100 thousand entities) may take seconds to detect, but the interface
  remains responsive because detection runs outside the UI thread.
