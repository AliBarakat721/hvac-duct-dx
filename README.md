# HVAC Duct DX

[![CI](https://github.com/AliBarakat721/hvac-duct-dx/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/AliBarakat721/hvac-duct-dx/actions/workflows/ci.yml)

HVAC Duct DX is a Python toolkit and desktop application for Carrier HAP report
import, DX equipment selection, catalog-based diffuser screening, and
geometry-aware diffuser layout evaluation.

Current application version: **1.1.0**. Reports and the GUI expose this version
so an engineering output can be traced to a software release.

## Scope and engineering status

The diffuser workflow is **preliminary engineering screening; ADPI not verified**. It
separates catalog selection, geometry-aware legacy T50-proxy/L screening, and
full design verification. Al-Andalosia throw terminal-velocity definitions
remain unresolved across available catalogue copies, so the legacy T50 output
is not a manufacturer-verified T50 value. Full occupied-zone ADPI,
jet-interaction mapping,
overhead-heating verification, VAV operating-point verification, complete duct
system pressure, and final room acoustic verification require additional
validated inputs and are not silently inferred.

Catalog pressure is catalog total-pressure loss; it is not complete branch or
external static pressure. The current rule registry also marks unresolved NC
basis and terminal-velocity definitions explicitly.

The application now includes preliminary sizing for independent rectangular
duct segments. It uses an equal-friction round equivalent, Darcy-Weisbach and
Colebrook-White friction, plus user-entered fitting loss coefficients. Results
are screening estimates, not a complete connected-system pressure calculation
or SMACNA compliance check. Branch balancing, fitting selection, construction
gauge/reinforcement, supports, leakage, clearances and fan/system effects still
require separate engineering design and review. See
[`docs/DUCT_DESIGN_ENGINE.md`](docs/DUCT_DESIGN_ENGINE.md) for equations,
assumptions and limitations.

Room Designer, Duct Design CAD, 2D/3D synchronization, project-level outdoor
units, and DXF compatibility are documented in
[`docs/INTEGRATION_ARCHITECTURE.md`](docs/INTEGRATION_ARCHITECTURE.md).

## What's included / architecture

- **Catalogs and selection:** a dynamic, provenance-aware catalog registry and
  transactional import workflow feed the Qt-free equipment selection engine.
  See [`docs/PHASE1D_DYNAMIC_CATALOG_REGISTRY.md`](docs/PHASE1D_DYNAMIC_CATALOG_REGISTRY.md)
  and [`docs/PHASE1A_EQUIPMENT_SELECTION.md`](docs/PHASE1A_EQUIPMENT_SELECTION.md).
- **Rooms and projects:** HAP room engineering and CAD-captured rooms retain
  explicit canonical project identities, mappings, provenance, dependencies,
  and persisted state. See
  [`docs/ROOM_ENGINEERING_INTERFACE_CONTRACT.md`](docs/ROOM_ENGINEERING_INTERFACE_CONTRACT.md),
  [`docs/P3.1_UNIFIED_ROOM_ENGINEERING.md`](docs/P3.1_UNIFIED_ROOM_ENGINEERING.md),
  and [`docs/P3.2_CAD_ROOM_SYNCHRONIZATION.md`](docs/P3.2_CAD_ROOM_SYNCHRONIZATION.md).
- **Duct design and CAD:** typed duct/network contracts connect the existing
  sizing and analysis tools to the CAD workspace. Unified project CAD export
  writes verified project geometry and marks unavailable evidence rather than
  inventing it. See [`docs/DUCT_DESIGN_ENGINE.md`](docs/DUCT_DESIGN_ENGINE.md),
  [`docs/INTEGRATION_ARCHITECTURE.md`](docs/INTEGRATION_ARCHITECTURE.md),
  [`docs/P4_EQUIPMENT_DUCT_INTEGRATION_REPORT.md`](docs/P4_EQUIPMENT_DUCT_INTEGRATION_REPORT.md),
  and [`docs/UNIFIED_PROJECT_CAD_EXPORT.md`](docs/UNIFIED_PROJECT_CAD_EXPORT.md).

## Installation

Python 3.11 and 3.12 are supported; Python 3.12 is recommended. A virtual
environment is the safest installation method:

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
```

On Ubuntu/Debian, Qt may require `libxcb-cursor0`, and Tesseract OCR requires
`tesseract-ocr`:

```bash
sudo apt-get install libxcb-cursor0 tesseract-ocr
```

Optional features are deliberately not part of the core install because they
pull large dependencies:

```bash
python -m pip install -e ".[ocr]"       # EasyOCR / torch
python -m pip install -e ".[room3d]"    # PyVista / VTK 3D room view
python -m pip install -e ".[dev]"       # pytest and Ruff
```

## Running

The desktop application uses the committed SQLite database by default:

```bash
python main.py
```

The database can be placed elsewhere for packaged deployments:

```bash
HVAC_DX_DATABASE=/path/to/hvac_equipment.sqlite python main.py
```

The command-line diffuser workflow supports rectangular rooms and batch CSV
input:

```bash
python diffuser_cli.py --cfm 995 --width 33.5 --length 21.6 --height 9.2 \
  --type square --application conference
python diffuser_cli.py --batch systems.csv
```

The database builder reads the committed QDMT workbook and optional Miraco and
rooftop sources, validates the temporary database, and replaces the output only
after a successful build:

```bash
python build_db.py --dry-run
python build_db.py
python build_db.py --validate-only --db hvac_equipment.sqlite
```

The default QDMT workbook is `data/Ceiling Concealed Ducted Split Systems.xlsx`.
Use `--qdmt-xlsx` when working with a separately licensed source workbook.

## Supported input and output

HAP input supports RTF and PDF extraction plus plain text parsing. The GUI can
also load saved `.ductdx` project files. Selection outputs include CSV, Excel,
Word, PDF, HTML, JSON, Markdown, and AutoCAD DXF schedules. Word and diffuser
reports retain the screening disclaimers and software version.

## Tests and quality checks

```bash
python -m compileall -q .
python -m pytest -q
ruff check .
```

GUI tests use Qt offscreen mode in CI. They are skipped in a minimal local
environment when PySide6 is unavailable.

## UI icons and cross-platform visual QA

The desktop workflow, Room Designer actions, and engineering export controls use
packaged theme-aware SVG icons. Automated Qt tests verify that the assets load,
that the main navigation and key actions have icons, and that unavailable actions
explain the prerequisite in their tooltips.

The automated offscreen suite does **not** replace visual inspection on Windows
and Fedora. The manual checklist covers 100%, 125%, and 150% display scaling,
disabled icon contrast, long warning text, and light/dark desktop themes:
[docs/UI_VISUAL_QA_CHECKLIST.md](docs/UI_VISUAL_QA_CHECKLIST.md).
A real desktop screenshot is intentionally not embedded yet; it should be captured
only after that cross-platform visual check, rather than presenting an offscreen or
mock image as the shipped application UI.

## Data and licensing

The source code is distributed under the repository's `LICENSE`. Input reports,
manufacturer catalogues, extracted reference text, and spreadsheets may have
separate copyright or redistribution restrictions. Only use data that you own
or are licensed to share. Customer HAP reports must be anonymized before being
used as fixtures. The repository's engineering basis is documented in
`docs/ASHRAE_ENGINEERING_BASIS.md`; it does not replace licensed standards,
manufacturer documentation, or an engineer's final design review.

## Known limitations

The current parser has one minimal golden fixture plus synthetic multi-zone
coverage. More legally shareable HAP layouts are needed before claiming broad
format coverage. VAV min/max flow, overhead heating, close-outlet NC
accumulation, and physically validated jet collision remain documented
post-v1 work. See `docs/HAP_ARCHITECTURE_GAP_ANALYSIS.md` and
`docs/ASHRAE_ENGINEERING_BASIS.md`.

Detailed 3D equipment geometry and a dedicated draggable project outdoor-unit
canvas remain future UI work. The **Unified Project CAD Export** action is
available from the File menu and Selection Cart. It uses a typed project
snapshot and export service, writes only verified project-coordinate geometry,
and requires confirmation before a partial export. P4 network topology alone
does not create a spatial duct route: a duct route is emitted only when matching,
verified CAD route geometry is available. Missing or stale geometry is reported
rather than invented. This is a project-coordinate DXF workflow, not fabrication
or construction approval. The lower-level
`symbols.project_export.export_project_dxf` API remains separate from the
desktop export workflow. Room DXF and Cart schedule exports also remain separate.

See `CONTRIBUTING.md` for development rules and data-handling requirements.
See [`docs/PACKAGING_AND_CI.md`](docs/PACKAGING_AND_CI.md) for isolated
distribution builds, clean wheel installation checks, and stacked pull-request
CI behavior.
