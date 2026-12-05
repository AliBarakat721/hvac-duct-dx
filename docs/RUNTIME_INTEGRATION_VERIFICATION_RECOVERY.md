# HVAC DUCT DX — Runtime Integration Verification

**Verification date:** 2026-12-05 09:29 UTC (+02:00 local session time)  
**Repository:** `/home/ubuntu/hvac-duct-dx-recovery`  
**Branch:** `integration/final-project-completion`  
**Base before local integration edits:** `6d2613659ba19ce0b0f41eb135917b484659ac91`  
**Remote write status:** unavailable; no remote push, PR creation, or merge was performed. This is a local, uncommitted integration state, not a final merge.

## Acceptance and evidence conventions

Evidence level describes what was executed. Scenario **Status** describes whether the complete acceptance scenario is satisfied, including the required app data flow and applicable persistence/report checks. A core UI calculation can therefore be RUNTIME VERIFIED while the full scenario remains NOT VERIFIED. “PASS” is reserved for the stated scenario's app workflow and its applicable result/persistence/report checks; an isolated test alone never receives PASS.

Numerical comparisons use the stated exact assertions or absolute tolerances in the executable tests. Reports read the `EngineeringCalculationResult` returned by the orchestrator; `duct_design/reporting.py::engineering_report_table` only copies result fields and does not invoke an engine.

## Environment

- OS/kernel: Linux `6.18.38` aarch64, GNU/Linux.
- Python: 3.12.3.
- PySide6: 6.12.1; all Qt UI automation used `QT_QPA_PLATFORM=offscreen` (no physical display).
- ezdxf: 1.4.5; openpyxl: 3.1.5.
- PDF generation: Qt `QPdfWriter` / `QTextDocument` in `exporters.py::export_pdf`; PDF text was checked with the installed `pdftotext` command. This runtime does not have ReportLab (not required by this exporter).
- Application equipment database: repository `hvac_equipment.sqlite`.
- Startup diagnostics: optional PyVista/VTK and Tesseract executable unavailable; unrelated to network/CAD/report workflows tested here.
- Test/tool environment: `/tmp/hvac-validation-venv`; Ruff installed there.

## Runtime call-chain map (source inspection plus execution)

- Connected duct workflow: `DuctDesignTab.calculate_network_button.clicked` → `DuctDesignTab.calculate_connected_network` in `duct_design/qt_page.py` → `EngineeringWorkflowController.calculate_from_json` → `workflow_from_json` / `EngineeringOrchestrator.calculate` in `duct_design/orchestrator.py` → `solve_network_airflow` and `calculate_duct_network` → typed fitting engine integration → `analyze_critical_path` → fan adapter/calculation. The immutable `EngineeringCalculationResult` includes parsed input fingerprint, network result, fitting results, critical-path result and optional fan result; the UI renders it in `engineering_output` and `engineering_status`.
- Save/open: `main.App.save_project` serializes `duct_design_page.to_project_data()` and `cad_page.to_project_data()` through schema-v6 `create_project_document` / `save_project`; `App.open_project` validates/restores state and calls both page restore methods. The duct page recalculates from saved input and checks the fingerprint; CAD restore reconstructs network data, recalculates and checks the fingerprint.
- Reports: either page calls `export_engineering_report` with its current result. `engineering_report_table` and the PDF/XLSX writers copy fields from that result; they do not recalculate. UI inputs clear the result and disable export when stale.
- CAD: `CadIntegrationPage.import_file` → `import_dxf`/entity extraction → explicit unit selection and editable mapping JSON → room polygon validation → `build_network_from_cad` → `EngineeringWorkflowController.calculate_network` → result UI/report and CAD project state.
- Equipment/diffuser: equipment-row action `App._add_to_selection` stores separately the selected unit airflow (`available_unit_cfm`/`equipment_airflow_cfm`) and room requirement (`room_required_airflow_cfm`); `App._on_diffuser_sys_changed` → `_calculate_current_diffuser` / `_calculate_current_diffuser_sync` → `airflow_utils.design_airflow_cfm` → `diffuser_calculator.select_layout_for_geometry`. `airflow_utils.resolve_diffuser_airflow` uses equipment airflow for a single-room unit; for equipment shared by multiple systems, it requires explicit room allocation. It does not substitute a room load when selected equipment airflow is absent.

## Scenario evidence records

### RT-01 — Equipment airflow to diffuser selection

- **Exact required input:** room requirement/design airflow 396 CFM; actual selected catalog equipment airflow 995 CFM. Expected: the selected equipment's verified operating-point airflow feeds diffuser selection, while room requirement remains distinct; verify selected equipment identity, diffuser count/each/total CFM, displayed and saved values, report, and invalidation/recalculation after equipment change.
- **Observed:** Static policy inspection confirms single-room diffuser selection uses selected equipment airflow, and a shared unit requires an explicit room allocation. A fixture-level test in `tests/test_airflow_resolution.py` verifies 995 CFM precedence. However, the current catalog inspection did not find an exact 995 CFM equipment operating point (found 992 CFM instead); no actual equipment row was selected through the application for the specified 396/995 fixture, and no diffuser selection was run from that actual catalog result. The 995 value must not be invented or represented as catalog data.
- **UI action / controller / engine:** application workflow described above; the required actual equipment selection/diffuser runtime action was not completed with the specified catalog item.
- **Persistence/report:** No RT-01-specific actual selected-equipment result was saved/reopened or exported; NOT VERIFIED.
- **Relevant files:** `main.py` (`_add_to_selection`, `_on_diffuser_sys_changed`, `_calculate_current_diffuser`, `_calculate_current_diffuser_sync`); `airflow_utils.py` (`resolve_diffuser_airflow`, `design_airflow_cfm`); `diffuser_calculator.py`; `project_persistence.py`.
- **Verification:** `QT_QPA_PLATFORM=offscreen /tmp/hvac-validation-venv/bin/pytest -q` includes unit tests, but that does not supply the missing catalog/UI data. Catalog search result: 992 CFM, not 995 CFM.
- **Evidence level:** UNIT VERIFIED for airflow selection policy; STATICALLY CONFIRMED call path; required application data flow NOT VERIFIED.
- **Status: NOT VERIFIED.** Needed to complete: identify an actual equipment operating point of 995 CFM or get an authorized reproducible catalog fixture with provenance, then use the app's equipment selection and diffuser UI and save/report that same result.

### RT-02 — Supply network propagation

- **Input:** actual app page default connected supply network; terminals A=1,000 CFM and B=1,500 CFM, shared upstream MAIN, network source=2,500 CFM. Expected branch flows 1,000/1,500 and upstream 2,500 CFM.
- **Observed through Qt UI action:** `DuctDesignTab.calculate_network_button` click; result `SUPPLY-1`, total 2,500 CFM; `BR-A=1,000`, `BR-B=1,500`, `MAIN=2,500` CFM. The page displays network airflow and terminal/critical-path information. Exact assertions are in `tests/test_runtime_integration_workflow.py::test_qt_network_button_runs_controller_engine_and_renders_branch_results`.
- **Persistence/report:** Same exact default network was saved through `App.save_project`, app closed, and a separate Python process reopened it through `App.open_project`; the restored and recalculated fingerprint was `7fbdd584f5e7574043a6001f3cddc1b5a95047a4f45003ea84c6756a3978cbd2` in the final combined RT-08 fixture (the network has the same terminals/topology plus the RT-08 fitting/fan inputs). Saved/reopened segment flows matched. Excel rows were read back and PDF text extracted; network and branch values were emitted by the same authoritative result. Evidence JSON: `tests/runtime_evidence_rt08.json`.
- **Command/result:** `QT_QPA_PLATFORM=offscreen /tmp/hvac-validation-venv/bin/python tests/runtime_app_roundtrip.py create /tmp/hvac-rt08-final-evidence` → exit 0; independent `... reopen /tmp/hvac-rt08-final-evidence` → exit 0. Automated UI regression: `QT_QPA_PLATFORM=offscreen /tmp/hvac-validation-venv/bin/pytest -q tests/test_runtime_integration_workflow.py` → 9 tests after final fan UI addition (see final run below; exact suite count is recorded by actual execution).
- **Evidence level:** RUNTIME VERIFIED; PERSISTENCE VERIFIED; REPORT VERIFIED. Numerical airflow assertions use exact equality/`pytest.approx` tolerance 1e-6 CFM in tests.
- **Status: PASS** for the supply propagation scenario.

### RT-03 — Independent return collection

- **Input:** return terminals RA=400 CFM and RB=600 CFM on independent return branches joining RET-MAIN to AHU; network type is explicitly RETURN and terminal nodes have return/grille roles.
- **Observed through Qt UI action:** JSON entered in the connected-network editor; actual Calculate button clicked. Result type `RETURN`, network `RET-RT03`, total 1,000 CFM; `RET-A=400`, `RET-B=600`, `RET-MAIN=1,000` CFM; UI output includes RETURN and total. Exact assertion: `test_qt_network_button_collects_independent_return_airflows`.
- **Persistence/report:** This exact return-only input was verified through the Qt page, but the executed separate-process project round trip was configured with a supply network, not this return network. A distinct return result's project/report parity was not run.
- **Command/result:** included in `QT_QPA_PLATFORM=offscreen /tmp/hvac-validation-venv/bin/pytest -q tests/test_runtime_integration_workflow.py`; standalone test result on the latest reported run: 9 passed (see final verification section).
- **Evidence level:** RUNTIME VERIFIED for UI flow; persistence/report for this exact RT-03 result NOT VERIFIED.
- **Status: NOT VERIFIED** for full acceptance. The return network is not a reversed-label supply network: its own RETURN model, terminal roles and sink/AHU boundary were exercised. Remaining: add this exact return result to a separate-process save/close/reopen and PDF/XLSX comparison.

### RT-04 — Fitting loss propagation

- **Input:** UI test `500 CFM`, `K=0.5`, `Vref=1,000 FPM`, `rho=1.2 kg/m³`, explicit user-supplied coefficient provenance, typed fitting attached to segment S1. Formula: `0.5 × 1.2 × (1000 × 0.00508)² / 2 = 7.74192 Pa` (FPM converted to m/s by 0.00508). Expected approximately 7.74 Pa.
- **Observed through actual Qt button:** fitting result `ELBOW-1`, segment `S1`, `7.7419199999999995 Pa`; the segment fitting-loss field receives that pressure in.w.g. once and total segment modelled loss equals straight friction plus that fitting pressure. Critical path receives those segment losses. UI-exported XLSX contains one typed-fitting row and that pressure once. A companion orchestrator assertion deliberately combines typed fitting and legacy `fitting_k` on the same segment and expects the explicit double-count rejection.
- **Report/persistence:** UI result/report tested for the 500 CFM fixture, and a different 2,500 CFM typed fitting is included in the actual process save/reopen/report round-trip (K=.5, 1,000 FPM, rho=1.2; 7.74192 Pa). The exact 500 CFM fixture was not itself persisted across processes, so strict full RT-04 state round-trip remains missing.
- **Commands:** `QT_QPA_PLATFORM=offscreen /tmp/hvac-validation-venv/bin/pytest -q tests/test_runtime_integration_workflow.py` (see final exact count); full test suite also exercises typed fitting integration.
- **Evidence level:** RUNTIME VERIFIED; REPORT VERIFIED for UI fixture and another fitting; PERSISTENCE VERIFIED for analogous typed-fitting data but not this exact fixture.
- **Status: NOT VERIFIED** for the complete exact-input scenario. Need save/reopen the exact 500 CFM fitting fixture, compare result and both PDF/XLSX values and confirm exactly-once inclusion across the cycle.

### RT-05 — Critical path runtime calculation

- **Input:** connected two-branch supply network, 1,000 and 1,500 CFM terminals, shared upstream MAIN, actual segment lengths/options and typed fitting on MAIN in the process round-trip fixture. Expected complete graph paths, correct shared segment and highest-loss terminal.
- **Observed:** real Qt Calculate action returns critical terminal B; final two-process fixture reports critical-path loss `0.07470685155491143 in.w.g.`. The UI displays terminal B; result model and report agree. The PDF contains the exact value and XLSX critical-path cell agrees with result model at absolute tolerance `1e-12`. Disconnected/invalid topology and missing-data scenarios are covered in engine/unit tests, not all exercised as desktop-app runtime paths.
- **Persistence/report:** PERSISTENCE VERIFIED and REPORT VERIFIED for this same result in separate process; matching fingerprint and critical pressure verified.
- **Command:** create/reopen commands given under RT-02; both exit 0. `tests/runtime_app_roundtrip.py` asserts exact fingerprint and path-loss matching.
- **Evidence level:** RUNTIME VERIFIED, PERSISTENCE VERIFIED, REPORT VERIFIED.
- **Status: NOT VERIFIED** under the stricter acceptance. The valid connected critical path is runtime/persistence/report verified, but the required valid runtime negative-control (a deliberately incomplete/invalid path through the actual app action with an explicit diagnostic) was not exercised.

### RT-06 — Fan pressure from actual critical-path loss

- **Input:** same two-branch connected supply network and fitting; fan inlet/outlet reference planes explicitly named, inlet velocity 500 FPM, outlet velocity 800 FPM, rho=1.2 kg/m³, boundaries and known components marked complete.
- **Observed through UI:** `DuctDesignTab` Calculate button; fan status is `COMPLETE_MODELLED` (calculated but modelled rather than authoritative equipment rating). Fan component pressure loss equals the actual critical-path loss; design airflow 2,500 CFM. Final process evidence: critical-path loss `0.07470685155491143 in.w.g.`, fan total pressure `0.09894999268873389 in.w.g.`, status `COMPLETE_MODELLED`. A separate missing-boundary test confirms missing velocities produce INCOMPLETE and not implicit zero pressure.
- **Persistence/report:** fan result and fingerprint survived actual save/close/process termination/reopen/recalculation; XLSX fan value matched at absolute tolerance `1e-12`; PDF text included the same result. Reports use result model, not a separate fan calculation.
- **Command:** `QT_QPA_PLATFORM=offscreen /tmp/hvac-validation-venv/bin/python tests/runtime_app_roundtrip.py create /tmp/hvac-rt08-final-evidence` and independent `... reopen ...`; both exit 0. UI assertion in `test_qt_network_button_calculates_fan_pressure_from_critical_path`.
- **Evidence level:** RUNTIME VERIFIED, PERSISTENCE VERIFIED, REPORT VERIFIED. Fan result is explicitly modelled, not authoritative product selection.
- **Status: PASS** for the fan pressure dependency workflow, with modelled/ non-authoritative qualification.

### RT-07 — CAD geometry to engineering network

- **Input:** actual generated DXF file imported through `CadIntegrationPage` in a real `main.App` process. DXF declares inches and contains supply duct, diffuser circle, and a closed six-vertex L-shaped room. The user mapping explicitly identifies source coordinate, network ID, terminal=525 CFM, room ID `ROOM-MANUAL`, entity handles, layer categories, and room height; units explicitly selected as inches.
- **Observed:** `import_dxf` reads entities, room polyline is validated as a six-vertex polygon, explicit mapping builds `CAD-RT08`, engine calculates 525 CFM. Mapping is manually authored, DXF is re-imported, and the surviving layer/segment/terminal/room assignments and 525 CFM flow remain. `CadIntegrationPage` displays result and exports CAD-derived PDF/XLSX.
- **Persistence/report:** actual App project save stores CAD mapping/network/result/room assignment. Fresh app process reopens and recalculates the saved CAD network, matching fingerprint `4807e442a4306a79feed395ef3bc83fec016356d205aaf3d613be15d5f6d82a9`, network ID and 525 CFM, while retaining `ROOM-MANUAL` and six vertices. CAD PDF/XLSX were generated in both application processes. Their presence/size was recorded; detailed numeric PDF/XLSX extraction for CAD values was not asserted in the process harness, so CAD report numeric parity is lower evidence than supply report parity.
- **Commands:** exact RT-08 create/reopen process commands; both exit 0. Also `QT_QPA_PLATFORM=offscreen /tmp/hvac-validation-venv/bin/pytest -q tests/test_runtime_integration_workflow.py` includes CAD import/reimport and mapping assertions.
- **Evidence level:** RUNTIME VERIFIED and PERSISTENCE VERIFIED for CAD mapping/network/room geometry; REPORT VERIFIED for report generation; numeric CAD report parity NOT VERIFIED.
- **Status: NOT VERIFIED** under the stricter acceptance. The actual Qt flow verifies DXF→network, L-shaped room, manual mapping survival on unchanged re-import, and persistence; the new edge-case regressions exercise the merge function for modified/deleted/re-identified/conflicting assignments. They do not yet drive those cases through actual DXF UI re-import, and assignment provenance is preserved in mapping JSON rather than carried through the complete downstream engineering model/report contract. CAD numeric report parity is also not asserted.

### RT-08 — Complete project persistence round trip

- **Input persisted in actual App project:** connected two-branch supply network and input JSON; typed fitting ID RT08-ELBOW (K=.5, rho=1.2, Vref=1,000 FPM); explicit fan boundary planes and velocities; DXF source path; target units; mapping JSON and manual room assignment; six-vertex L-shaped CAD room; network results and fingerprint snapshots. Network airflow is 2,500 CFM; segments 1,000/1,500/2,500 CFM; critical terminal B; critical loss `0.07470685155491143 in.w.g.`; fitting pressure `7.74192 Pa`; fan pressure `0.09894999268873389 in.w.g.`.
- **Actual save/close/reopen:** first script invocation creates real `QApplication` and `main.App`, clicks UI Calculate, imports/maps CAD via actual page handlers, calls `App.save_project`, exports PDF/XLSX, calls `window.close`, and asserts shutdown accepted. It returns and the OS reports process exit code 0. A new independent Python process creates another `QApplication`/`App`, calls `App.open_project`, asserts duct and CAD fingerprints, flow, room handle, vertices, fitting and fan values, clicks Calculate again, exports reports, then closes with exit 0.
- **Report checks:** XLSX values for critical path, typed fitting, and fan total pressure equal the same result model at absolute tolerance `1e-12`; PDF extracted text contains the critical path value, fitting ID and fan total. Reopened XLSX/PDF are likewise checked. No report calculation is performed.
- **Artifact:** `tests/runtime_evidence_rt08.json`; executable harness `tests/runtime_app_roundtrip.py`. Temporary `.ductdx`, DXF, PDF and XLSX files under `/tmp/hvac-rt08-final-evidence*` were the actual runtime artifacts.
- **Command 1:** `cd /home/ubuntu/hvac-duct-dx-recovery && QT_QPA_PLATFORM=offscreen /tmp/hvac-validation-venv/bin/python tests/runtime_app_roundtrip.py create /tmp/hvac-rt08-final-evidence; rc=$?; echo CREATE_EXIT_CODE=$rc; exit $rc` → `CREATE_EXIT_CODE=0`.
- **Command 2:** `cd /home/ubuntu/hvac-duct-dx-recovery && QT_QPA_PLATFORM=offscreen /tmp/hvac-validation-venv/bin/python tests/runtime_app_roundtrip.py reopen /tmp/hvac-rt08-final-evidence; rc=$?; echo REOPEN_EXIT_CODE=$rc; exit $rc` → `REOPEN_EXIT_CODE=0`.
- **Important limitation:** This project does not include the required actual selected equipment and diffuser result, the exact RT-03 return network, or a full set of duct-segment/fitting data beyond the selected supply network fixture. Therefore it proves the implemented engineering/CAD round-trip, not every enumerated project payload from the RT-08 specification.
- **Evidence level:** RUNTIME VERIFIED, PERSISTENCE VERIFIED, REPORT VERIFIED for the recorded supply/fitting/fan/CAD subset; complete required project payload is NOT VERIFIED.
- **Status: NOT VERIFIED** for the entire RT-08 acceptance scenario. Complete equipment selection, diffuser allocation/result, return network, and any additional required rooms/diagnostics in the same project before upgrading.

## Reproducible commands and latest results

- Full repository suite: `QT_QPA_PLATFORM=offscreen /tmp/hvac-validation-venv/bin/pytest -q` → **238 passed, 3 warnings, 0 failed**, exit 0. Three warnings are PySide6 `QDragEnterEvent` constructor deprecations from `tests/test_app_smoke.py::test_drop_filters_and_window_accepts_drops`.
- Focused CAD/runtime regressions: `QT_QPA_PLATFORM=offscreen /tmp/hvac-validation-venv/bin/pytest -q tests/test_cad_assignment_preservation.py tests/test_runtime_integration_workflow.py` → **15 passed**, exit 0 before adding the fingerprint test; included in the full 238-pass run thereafter.
- Ruff: `/tmp/hvac-validation-venv/bin/ruff check .` → “All checks passed!”, exit 0.
- Syntax: `python3 -m compileall -q .` → exit 0.
- Package build attempt: `/tmp/hvac-validation-venv/bin/python -m build --no-isolation` → failed, exit 1, because the `setuptools.build_meta` backend is unavailable (`ModuleNotFoundError: No module named 'setuptools'`). No dependency was installed as part of validation. Clean-install testing was not run.
- Two-process application round trip after canonical fingerprint change: `QT_QPA_PLATFORM=offscreen /tmp/hvac-validation-venv/bin/python tests/runtime_app_roundtrip.py create /tmp/hvac-rt08-canonical` → exit 0; independent `... reopen /tmp/hvac-rt08-canonical` → exit 0. The input fingerprint is now `e70e534cb73965ab66ff2ffcdd8dd4d7cdb4ac565748b4f9412f2e0dd3eb6977`; reopened and recalculated values match. Machine-readable output was refreshed at `tests/runtime_evidence_rt08.json`.
- Startup: an actual offscreen `main.App()` instance started, clicked the default connected-network button, returned 2,500 CFM and fingerprint, then required the standard unsaved-change prompt when closed after dirtying. The subprocess harness later saved first and closed cleanly. Optional missing PyVista/VTK and Tesseract diagnostics were logged.

## Acceptance status summary

| Scenario | Evidence level achieved | Full scenario status |
|---|---|---|
| RT-01 Equipment airflow → diffuser | UNIT VERIFIED / STATICALLY CONFIRMED; no actual 396/995 catalog UI run | **NOT VERIFIED** |
| RT-02 Supply propagation | RUNTIME VERIFIED, PERSISTENCE VERIFIED, REPORT VERIFIED | **PASS** |
| RT-03 Return collection | RUNTIME VERIFIED in UI; exact result not save/reopen/report tested | **NOT VERIFIED** |
| RT-04 Fitting | UI calculation/report and exactly-once checked; exact 500-CFM fixture not round-tripped | **NOT VERIFIED** |
| RT-05 Critical path | Valid path RUNTIME/PERSISTENCE/REPORT VERIFIED; required app negative control not run | **NOT VERIFIED** |
| RT-06 Fan pressure | RUNTIME/PERSISTENCE/REPORT VERIFIED; COMPLETE_MODELLED, not authoritative equipment rating | **PASS** (modelled result only) |
| RT-07 CAD mapping | UI unchanged re-import verified; helper regressions for geometry/entity edge cases; numeric report parity not extracted | **NOT VERIFIED** (strict edge-case UI/model coverage incomplete) |
| RT-08 Full project round trip | Supply/fitting/fan/CAD subset RUNTIME/PERSISTENCE/REPORT VERIFIED | **NOT VERIFIED** (required equipment/diffuser and return data absent) |

**Production acceptance is not met.** RT-01, RT-03 complete lifecycle, RT-04 exact-fixture lifecycle, RT-05 negative control, RT-07 required CAD edge cases through the actual UI/model, and full RT-08 remain NOT VERIFIED. Do not declare production readiness or release. Packaging/build and clean-install checks were not run. No commit/push/merge/release/branch switch/remote mutation was performed.
