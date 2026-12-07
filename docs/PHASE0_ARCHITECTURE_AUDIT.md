# Phase 0 — Architecture Audit (HVAC Duct DX)

**Repository:** `AliBarakat721/hvac-duct-dx` · commit `0188ed1` (merge PR #16) · 2026-12-05
**Work performed:** Read-only inspection and test execution. No repository code was modified.

---

## 1. Summary

1. The project has good, individually tested engineering engines (Duct network / fitting / fan / diffuser screening / CAD), but they are connected only through `main.py`, and Duct and CAD **do not import anything** from Equipment, Diffuser, or the cart.
2. The three catalogs (QDMT / Miraco / Rooftop) are defined as a static list in the UI (`App.CATALOGS`), and the selection logic itself (`_search_family`, 310 lines) is inside the UI class. This means Phase 1 needs a preliminary step: separating the selection engine from the UI.
3. The database does not match the workbook in the repo (different hash) — and comparisons in both directions produce contradictory results. This cannot be resolved without the original catalog file (PDF), which is not in the repo.
4. There are two separate room models: `cad_room_data` inside the cart (Room Designer) and `room_assignments` inside the CAD page.
5. Test baseline: **276 tests, 274 passed, 2 failed** (one genuine defect, the other environmental). `ruff` is clean.

---

## 2. Current Architecture Map

### 2.1 Layers

| Layer | Files | Size (lines) | Notes |
|---|---|---|---|
| UI | `main.py`, `ui_shell.py` | 4,994 / 2,440 | `class App` has 98 methods. Largest method: `_calculate_current_diffuser_sync` (588 lines) |
| HAP (used) | `hap_parser.py`, `extractors.py`, `manual_input.py` | 411 / – / 411 | Returns only 5 values: total, sensible, cfm, heating, esp |
| HAP (unused) | `hap/` (7 files) | 590 | Zones / Spaces / validation. Imported only by tests |
| Equipment data | `build_db.py`, `miraco_loader.py`, `rooftop_loader.py`, `update_718_catalog.py`, `report_builder.py` | – / – / – / – / 1,236 | One SQLite database with 3 table groups (prefixes) |
| Diffuser | `diffuser_calculator.py`, `catalog_data.py`, `diffuser_catalog_records.py`, `placement_engine.py` (+adapter), `room_designer.py`, `room_geometry.py`, `diffuser_report.py`, `diffuser_cli.py` | 2,811 / 492 / 389 / 1,561 / 1,965 | Catalog = static Python tables (Al-Andalosia) |
| Duct engine | `duct_design/{engine, orchestrator, reporting}.py`, `network/`, `fitting/`, `fan/` | network: 1,442 | `qt_page.py` (485) operates on JSON written by the user |
| CAD | `duct_design/cad/` | 1,142 | DXF only |
| Persistence | `project_persistence.py` | 553 | schema `duct-dx-project` v1–v6 |

### 2.2 Actual dependencies (from AST import analysis)

```
main                     -> airflow_utils, app_meta, diffuser_calculator, diffuser_report, exporters,
                            extractors, hap_parser, manual_input, placement_engine, project_persistence,
                            report_builder, room_designer, room_geometry, ui_shell
ui_shell                 -> airflow_utils, app_meta, diffuser_calculator, duct_design, exporters,
                            extractors, room_geometry
duct_design              -> exporters, room_geometry          <-- neither airflow_utils, diffuser_* nor cart
report_builder           -> airflow_utils, app_meta           <-- no duct_design
project_persistence      -> airflow_utils, placement_engine, room_geometry
hap                      -> extractors                        <-- not imported by any application code
diffuser_calculator      -> catalog_data, placement_engine, placement_engine_adapter, room_geometry
```

Notes:
- `ui_shell.py` is the only module that knows about `duct_design`, and `main.py` interacts with it only through `to_project_data()` / `restore_project_data()` (`main.py:855`, `908`, `930`).
- `duct_design/duct_design_page_fixed.py` (and the `DuctDesignPageFixed` class) is not used in the application; its comment says the repo has no duct engine (outdated and misleading).

### 2.3 Data sources

| Domain | Source | Runtime storage | Hash tracking |
|---|---|---|---|
| QDMT | `data/Ceiling Concealed Ducted Split Systems.xlsx` | `hvac_equipment.sqlite` (no prefix) | Recorded in `_metadata` — **does not match the current file** |
| Miraco | `data/Carrier_Miraco_HVAC_Selection_Database_v3.xlsx` | `miraco_*` tables | Recorded |
| Rooftop | 3 xlsx files (50TFF / 50TJ / 50TJS) | `rooftop_*` tables | **Not recorded** (`_metadata` contains only `rooftop_loaded=1`) |
| Override | `data/manual_unit_overrides.json` | Model `53QDMT30-708` (present in DB only) | – |
| Diffuser | `diffuser.pdf` (not in repo) → `extracted/catalog_diffuser.txt` | Python tables in `catalog_data.py` | – |
| Project | – | `.ductdx` file (JSON) | – |

Two identical copies (same SHA) of the database: `hvac_equipment.sqlite` and `hap/resources/hvac_equipment.sqlite`.

---

## 3. Current Integration Matrix

| Connection | Status | Evidence |
|---|---|---|
| HAP (legacy) → selection fields | Connected (5 values + floor area) | `main.py:26`, `main.py:3255` |
| Structured HAP (zones/spaces) → any component | **Not connected** | No import from the application |
| Selection → Cart | Connected | `main.py:2335` |
| Cart → Diffuser (CFM) | Connected for a unit serving one room | `airflow_utils.py:62-67` |
| Unit serving multiple rooms | **Not operable from the UI** — `room_airflow_allocations` is only read and nothing writes it; `equipment_served_systems` is always `[name]` | `airflow_utils.py:45-60`, `main.py:2360`, `2527` |
| Unit replacement | **Erases** `diffuser_selection`, `cad_room_data`, `vcd_*`, `return_cfm` without warning | `main.py:2335`, `2502` |
| Diffuser → Duct | **Not connected** | import graph |
| Selection / ESP → Duct | **Not connected** | import graph |
| Duct ← default values | Fixed (1000 + 1500 CFM) | `duct_design/qt_page.py:371-390` |
| CAD ← `equipment_allocations` | Read from a manually entered JSON mapping; no code writes it | `cad/qt_page.py:427-455` |
| Room | Two models: `cad_room_data` (cart) and `room_assignments` (CAD page) | `main.py:4691`, `cad/qt_page.py:418` |
| Persistence | Duct and CAD are saved ✓ — `equipment_allocations` ✗ — `catalog_id` ✗ (only label and prefix as unvalidated fields) | `main.py:855`, `project_persistence.py:258` |
| Reports | Diffuser in Word/Excel ✓ — Duct has a separate report — no unified report | `main.py:2920`, `3180` |

---

## 4. Hardcoding Inventory (Related to Phase 1 / 3 / 4)

- Catalog list is static: `App.CATALOGS` (`main.py:663-668`).
- Selection logic is inside the UI: `App._search_family` (`main.py:1541`) builds table names from the prefix using an f-string.
- `report_builder.load_model_data` tries `('', 'miraco_', 'rooftop_')` as a fallback (`report_builder.py:314`, `618`); it has an `is_miraco` branch (`:353`) and `ROOFTOP_KEY_FEATURES` (`:549`).
- Lines containing a company name, model, xlsx file, or `table_prefix` (line counts): `build_db.py` 150, `report_builder.py` 64, `miraco_loader.py` 40, `rooftop_loader.py` 26, `main.py` 24.
- The schema is not unified: additional tables `miraco_electrical_spec` and `rooftop_electrical_spec` have no equivalent in QDMT.
- Diffuser: one catalog (`SUPPLY_CATALOG = ANDALOSIA_SUPPLY_CCD`, `diffuser_calculator.py:733`). The `diffuser_catalog_records.py` file is a structured records layer and is a suitable starting point for the registry.
- Engineering calculations in the UI are few (logarithmic sound summation `main.py:2497`, and default room volume derived from area `main.py:3550`). The bigger problem is the large methods that mix the UI with engine calls.

---

## 5. Baseline Test Report

**Environment:** Python 3.13.18 (the project supports 3.11 and 3.12), PySide6 in offscreen mode. The GitHub CI result could not be read in this session.

| Result | Count |
|---|---|
| Collected | 276 |
| Passed | 274 |
| Failed | 2 |
| `ruff check .` | Clean |

**Failures:**

| Test | Cause | Type |
|---|---|---|
| `tests/test_catalog_718.py::test_718_equipment_record_matches_catalog_page_10` | The workbook has `3/8”` and `910 / 730 / 645`, while the test (and database) has `3/8` and `910` | Genuine data defect |
| `tests/test_release_contracts.py::test_built_distributions_include_all_packages_and_runtime_data` | The `build` package is not installed in the environment | Environment (not a repo defect) |

**Test distribution by domain:**

| Domain | Count |
|---|---|
| Catalog / DB / packaging | 15 |
| HAP | 9 |
| Airflow + Diffuser + ASHRAE screening | 87 |
| Duct engines (network, critical path, fitting, fan, phase7/8) | 114 |
| Duct UI / page_fixed | 10 |
| CAD | 18 |
| App smoke / runtime / threads | 23 |

**Coverage gaps (based on filenames and grep):**
- No test exercises `_add_to_selection` or `_combine_units` (unit replacement).
- No test covers HAP through to the cart, other than `test_g01_loads_and_search_does_not_raise`.
- No test covers Duct receiving equipment data (not currently possible).
- The scripts `tests/runtime_app_roundtrip.py` and `runtime_rt03_rt04_roundtrip.py` are not part of `pytest`, and I did not rerun them.

**Status of RT-01…RT-08 scenarios as documented in the repo** (`docs/RUNTIME_INTEGRATION_VERIFICATION_RECOVERY.md`): RT-02 and RT-06 PASS; the rest are NOT VERIFIED. This is reported from the documentation, not from a run I performed.

---

## 6. Plan Notes Following the Audit

1. **Phase 1a is required before Phase 1:** extract the selection query from `App._search_family` into an engine module that can be tested without Qt, with characterization tests proving current results do not change. Without this, there is no way to test the Registry except through the UI.
2. **Migration of old projects:** `.ductdx` files store `catalog` (label) and `table_prefix`. Both need to be mapped to the new `catalog_id`, or old projects will lose their catalog reference.
3. **718 conflict between the workbook and DB:**
   - `53QDMT30-718`: The workbook row from page 10 was updated via `update_718_catalog.py` to match the corrected values in the DB; the other model records below still need to be resolved against the source.
   - `53QDMT12/18/24-718`: The reverse — the workbook has the pipes, nominal airflow, and sound, while the DB has NULL.
   - The airflow points (which feed the Diffuser) match: 210 rows + 1 override.
   - Resolution requires the original catalog file (PDF) or a decision from you for each field.
4. **Unify the room model** (`cad_room_data` versus `room_assignments`) before connecting Duct to CAD, and include this in Room Matching (Phase 2 / 6).
5. **Rooftop** needs hash/provenance tracking like the others.
6. **Cleanup:** delete or rename `duct_design_page_fixed.py` and correct its comment; also correct the comment in `cad/qt_page.py:427` that says persistence stores `equipment_allocations`, which is incorrect.

---

## 7. Proposed Phase 1 Breakdown

| Step | Content | Acceptance criterion |
|---|---|---|
| 1a | Characterization tests + extract selection engine from the UI | Exactly the same results for the current catalogs |
| 1b | Import History table + hash check at startup (including Rooftop) + visible warning if DB does not match the source | Hash Mismatch test |
| 1c | Resolve 718 data (requires PDF) + regression tests for 30/12/18/24-718 | `test_catalog_718` passes, and rebuilding DB from source produces the same data |
| 1d | Catalog Registry + Standard Schema + Import Engine, with adapters for the three current catalogs (prefix → `catalog_id`) | Add a fourth test catalog without changing code |

The Diffuser catalog (item 4.4 in the plan) is deferred until Phase 1 is complete.

---

## 8. Decisions Required

1. Do you have the original QDMT catalog file (PDF), especially page 10, so we can resolve the 718 data?
2. Should we start with Phase 1a?
