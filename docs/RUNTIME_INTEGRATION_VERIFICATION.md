# Runtime Integration Verification (RT-01 to RT-08)

**Repository:** `AliBarakat721/hvac-duct-dx`  
**Branch:** `feature/unified-hvac-project`  
**Base commit reviewed:** `2f9902f` (with P4 integration additions documented in [`P4_EQUIPMENT_DUCT_INTEGRATION_REPORT.md`](P4_EQUIPMENT_DUCT_INTEGRATION_REPORT.md))  
**Verification date:** 2026-12-08  
**Register status:** **PARTIAL — RT-01 source-role policy, RT-05 negative control, RT-07 CAD invalidation/report cases, and RT-08 fresh-App reload parity are covered; the separate offline wheel-build condition remains unverified**

This document is the current runtime evidence register. It supersedes the stale initial register that described every scenario as not yet executed. Historical investigation notes remain in [`RUNTIME_INTEGRATION_VERIFICATION_RECOVERY.md`](RUNTIME_INTEGRATION_VERIFICATION_RECOVERY.md); that file records prior recovery context and should not be read as the current branch or current commit identity.

The release gate remains: do not mark the application production-ready until every required runtime scenario below has been executed through the applicable application workflow and the remaining strict acceptance conditions are satisfied. Unit tests, static checks, successful Git pushes, and code inspection do not substitute for end-to-end runtime evidence.

## Current verification matrix

| ID | Required runtime scenario | Current evidence | Current status |
|---|---|---|---|
| RT-01 | Equipment airflow → diffuser selection, including the 396 CFM room and 995 CFM HAP demand; verify the documented allocation policy | `tests/test_p4_rt01_and_e2e.py` verifies the 992 CFM catalog point (`53QDMT60-518`) against the 995 CFM HAP demand in `tests/hap/fixtures/G01.RTF`, rejects insufficient catalog capacity, and selects a source-backed catalog point with airflow at least 995 CFM for that demand. The policy treats catalog airflow as equipment capacity and HAP airflow as room demand; it does not alter or conflate either value. The exact 992 CFM multi-room allocation case (`396 + 596 CFM`) remains covered separately. | **PASS for the documented source-role rule and tested selection/allocation cases; no exact 995 CFM catalog row is claimed** |
| RT-02 | Supply network shared upstream flow: 1000 + 1500 CFM terminal demands → 2500 CFM shared main | Current two-process RT-08 subset verifies the Qt calculation, branch flows of 1000/1500 CFM, shared main flow of 2500 CFM, persistence, recalculation, and PDF/XLSX values. | **PASS for the recorded supply scenario** |
| RT-03 | Return network: 400 + 600 CFM return grilles → 1000 CFM shared return segment and equipment sink | Exact current create/reopen harness verifies the RETURN UI calculation, `RET-A=400`, `RET-B=600`, `RET-MAIN=1000` CFM, matching fingerprints, and PDF/XLSX segment values. Evidence was generated with `tests/runtime_rt03_rt04_roundtrip.py` under `/tmp/hvac-rt03-current*`. | **PASS for exact return collection lifecycle** |
| RT-04 | Fitting dynamic loss: 500 CFM, K=0.5, 1000 FPM, density 1.2 kg/m³ → approximately 7.74 Pa | Exact current create/reopen harness verifies `7.74192 Pa`, `0.03108095017156725 in.w.g.`, segment/path propagation, exactly one typed fitting result, matching fingerprints, and PDF/XLSX values. Evidence was generated under `/tmp/hvac-rt04-current*`. | **PASS for exact fitting lifecycle** |
| RT-05 | Actual UI critical-path workflow, including validation behavior | `tests/test_p4_runtime_acceptance.py::test_rt05_invalid_critical_path_is_blocked_visibly_by_qt_action` runs the Qt calculate action on a valid network, then removes a required branch and reruns it. The invalid case clears the prior result, disables report export, and displays the validation reason without a false zero/PASS result. | **PASS for the tested connected-network negative control** |
| RT-06 | Fan pressure from the real connected network and critical path | Current RT-08 subset verifies the connected-network fan calculation, critical-path dependency, persistence, PDF/XLSX values, and `COMPLETE_MODELLED` status. This is a preliminary modelled pressure budget, not authoritative manufacturer FESP selection. | **PASS for modelled fan-pressure dependency** |
| RT-07 | DXF import → geometry extraction → room/terminal assignment → network mapping → solver → UI → persistence → report; include a nonrectangular room and manual assignments | Existing runtime evidence covers the L-shaped-room CAD path. `tests/test_p4_runtime_acceptance.py` additionally drives changed, deleted, and re-identified CAD sources through the Qt import path, verifies stale calculations are invalidated, and checks the persisted report state. | **PASS for the tested base path and changed/deleted/re-identified UI-to-report cases** |
| RT-08 | Full persistence round trip: save → close application → terminate process → launch a new process → reopen project → recalculate → export PDF and Excel | `tests/test_p4_rt01_and_e2e.py::test_p4_end_to_end_app_save_reopen_and_negative_controls` saves the composite HAP, canonical-room, equipment, allocation, supply/return network, and CAD workflow; reopens it in a fresh `App` with services restored from the persisted file; and verifies persisted report-row parity before/after reload. This is a restart-equivalent fresh-App test, not a claim that this particular test terminates the operating-system process. Existing two-process runtime harnesses continue to cover their documented subsets. | **PASS for the requested fresh-App restart-equivalent composite and report parity; OS-process termination is covered only by the separately documented harnesses** |

## Evidence protocol

For each scenario, record:

- application version and exact integration commit SHA;
- operating system and Python version;
- fixture/project file and input values;
- ordered execution steps and screenshots or logs;
- expected versus actual values, including units and tolerances;
- result: `PASS`, `FAIL`, `BLOCKED`, `PARTIAL`, or `NOT VERIFIED`;
- defects, linked issue/PR, and retest evidence.

A `PASS` applies only to the stated scope of that scenario. A subset result must remain `PARTIAL` when the scenario has additional required payloads or negative controls that were not exercised. Do not promote a status to `PASS` from unit-test coverage alone. If a scenario is not executable through the current UI, mark it `BLOCKED` and identify the missing integration.

## Reproducible current commands

In addition to commit `95ba174` runtime checks, the following P4 & full-suite checks were executed on `feature/unified-hvac-project`:

```text
QT_QPA_PLATFORM=offscreen pytest -q tests/test_p41_equipment_cart_integration.py tests/test_p42_multi_room_airflow_allocation.py tests/test_p43_diffuser_return_duct_integration.py tests/test_p44_invalidation_and_persistence.py tests/test_p4_rt01_and_e2e.py
→ 20 passed in 3.75s

QT_QPA_PLATFORM=offscreen pytest -q
→ 1254 passed, 6 skipped, 1 failed in 67.58s
  (1 failure: tests/test_release_contracts.py::test_built_distributions_include_all_packages_and_runtime_data due to offline PyPI name resolution error in sandbox)

ruff check .
→ All checks passed!

python -m compileall -q .
→ passed

git diff --check
→ passed

QT_QPA_PLATFORM=offscreen python tests/runtime_p4_e2e_roundtrip.py create /tmp/hvac-p4-e2e-run
QT_QPA_PLATFORM=offscreen python tests/runtime_p4_e2e_roundtrip.py reopen /tmp/hvac-p4-e2e-run
→ passed; 992 CFM catalog selection, 396+596 allocations, supply/return fingerprints, PDF (857351 B), XLSX (69415 B), reopen parity, and stale export blocking verified across two independent processes
```

Previous baseline commands executed against commit `95ba174`:

```text
QT_QPA_PLATFORM=offscreen pytest -q
→ 744 passed, 6 skipped, 3 warnings

ruff check .
→ passed

python -m compileall -q .
→ passed

QT_QPA_PLATFORM=offscreen python tests/runtime_rt03_rt04_roundtrip.py create return /tmp/hvac-rt03-current
QT_QPA_PLATFORM=offscreen python tests/runtime_rt03_rt04_roundtrip.py reopen return /tmp/hvac-rt03-current
→ passed; fingerprints, return flows, PDF, and XLSX matched

QT_QPA_PLATFORM=offscreen python tests/runtime_rt03_rt04_roundtrip.py create fitting /tmp/hvac-rt04-current
QT_QPA_PLATFORM=offscreen python tests/runtime_rt03_rt04_roundtrip.py reopen fitting /tmp/hvac-rt04-current
→ passed; 7.74192 Pa fitting loss, fingerprints, PDF, and XLSX matched

QT_QPA_PLATFORM=offscreen python tests/runtime_app_roundtrip.py create /tmp/hvac-rt08-current
QT_QPA_PLATFORM=offscreen python tests/runtime_app_roundtrip.py reopen /tmp/hvac-rt08-current
→ passed; supply/fitting/fan/CAD subset matched across processes
```

The two runtime harnesses are executable scripts rather than pytest tests. Their generated `/tmp` artifacts are ephemeral; the reproducible harnesses and assertions are versioned in `tests/runtime_rt03_rt04_roundtrip.py`, `tests/runtime_app_roundtrip.py`, and `tests/test_runtime_integration_workflow.py`.

## Known implementation boundaries

- Critical-path pressure analysis currently supports SUPPLY semantics; RETURN critical-path direction is not implemented as a general critical-path workflow.
- The fan package provides a preliminary traceable pressure budget, not authoritative manufacturer FESP selection.
- Fitting coefficients are supplied with provenance; no authoritative coefficient database is bundled.
- The CAD pipeline is DXF-based; native DWG parsing is not claimed.
- Diffuser calculations remain screening-level and do not claim complete ADPI, acoustic, or construction-compliance certification.
- Equipment-to-diffuser integration is supply-only by contract; return-airflow networks are independently typed and calculated.
- No single current fixture proves the complete HAP → equipment → two-room allocation → supply/return terminal → diffuser → duct → CAD → save/reopen → all-report workflow.

## Remaining release blockers

1. The separate offline wheel-build condition remains unverified by these runtime tests.
2. No exact 995 CFM catalog operating row is present. The documented RT-01 rule keeps the 992 CFM equipment capacity distinct from the 995 CFM HAP demand and requires a selected catalog capacity to meet or exceed demand; the tests do not claim those two source values are equal.
3. The RT-08 composite above is restart-equivalent through a fresh application instance. Do not describe that test itself as terminating/relaunching an OS process; use the separately documented runtime harnesses for their exact process-level subsets.

**Production acceptance is not met.** The completed RT-01/05/07/08 tests establish only the stated runtime cases; they do not discharge the separate offline wheel-build condition or constitute engineering, fabrication, or construction approval.
