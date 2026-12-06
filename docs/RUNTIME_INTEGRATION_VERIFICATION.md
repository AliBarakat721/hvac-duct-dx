# Runtime Integration Verification (RT-01 to RT-08)

**Repository:** `AliBarakat721/hvac-duct-dx`
**Branch:** `main`
**Commit reviewed:** `95ba1749039f5f4ccfd55fff4f60f67c750aecdd`
**Verification date:** 2026-12-06
**Register status:** **PARTIAL — subset runtime evidence is current; full release acceptance is not met**

This document is the current runtime evidence register. It supersedes the stale initial register that described every scenario as not yet executed. Historical investigation notes remain in [`RUNTIME_INTEGRATION_VERIFICATION_RECOVERY.md`](RUNTIME_INTEGRATION_VERIFICATION_RECOVERY.md); that file records prior recovery context and should not be read as the current branch or current commit identity.

The release gate remains: do not mark the application production-ready until every required runtime scenario below has been executed through the applicable application workflow and the remaining strict acceptance conditions are satisfied. Unit tests, static checks, successful Git pushes, and code inspection do not substitute for end-to-end runtime evidence.

## Current verification matrix

| ID | Required runtime scenario | Current evidence | Current status |
|---|---|---|---|
| RT-01 | Equipment airflow → diffuser selection, including the 396 CFM room and 995 CFM equipment fixture; verify the documented allocation policy | Airflow precedence is unit-tested and statically traced, but no actual catalog/UI run exists for a provenance-controlled 396/995 fixture. The available catalog inspection found 992 CFM rather than 995 CFM. | **NOT VERIFIED** |
| RT-02 | Supply network shared upstream flow: 1000 + 1500 CFM terminal demands → 2500 CFM shared main | Current two-process RT-08 subset verifies the Qt calculation, branch flows of 1000/1500 CFM, shared main flow of 2500 CFM, persistence, recalculation, and PDF/XLSX values. | **PASS for the recorded supply scenario** |
| RT-03 | Return network: 400 + 600 CFM return grilles → 1000 CFM shared return segment and equipment sink | Exact current create/reopen harness verifies the RETURN UI calculation, `RET-A=400`, `RET-B=600`, `RET-MAIN=1000` CFM, matching fingerprints, and PDF/XLSX segment values. Evidence was generated with `tests/runtime_rt03_rt04_roundtrip.py` under `/tmp/hvac-rt03-current*`. | **PASS for exact return collection lifecycle** |
| RT-04 | Fitting dynamic loss: 500 CFM, K=0.5, 1000 FPM, density 1.2 kg/m³ → approximately 7.74 Pa | Exact current create/reopen harness verifies `7.74192 Pa`, `0.03108095017156725 in.w.g.`, segment/path propagation, exactly one typed fitting result, matching fingerprints, and PDF/XLSX values. Evidence was generated under `/tmp/hvac-rt04-current*`. | **PASS for exact fitting lifecycle** |
| RT-05 | Actual UI critical-path workflow, including validation behavior | Valid connected supply critical path is verified through Qt, persistence, and reports. The required invalid/negative-control UI action with an explicit diagnostic and no false zero/PASS result has not been run. | **PARTIAL — valid path verified; negative control missing** |
| RT-06 | Fan pressure from the real connected network and critical path | Current RT-08 subset verifies the connected-network fan calculation, critical-path dependency, persistence, PDF/XLSX values, and `COMPLETE_MODELLED` status. This is a preliminary modelled pressure budget, not authoritative manufacturer FESP selection. | **PASS for modelled fan-pressure dependency** |
| RT-07 | DXF import → geometry extraction → room/terminal assignment → network mapping → solver → UI → persistence → report; include a nonrectangular room and manual assignments | Current RT-08 subset verifies DXF import, six-vertex L-shaped room, manual terminal assignment, automatic segment assignment, persistence, recalculation, and CAD PDF/XLSX output. Changed/deleted/reidentified assignment cases have helper coverage but are not all driven through full UI re-import and downstream report parity. | **PARTIAL — base flow verified; strict edge cases incomplete** |
| RT-08 | Full persistence round trip: save → close application → terminate process → launch a new process → reopen project → recalculate → export PDF and Excel | Current two-process harness verifies the supply/fitting/fan/CAD subset and matching fingerprints/reports. It does not contain the required selected equipment/diffuser result, two-room allocation, exact RT-03 return network, and all requested domains in one composite project. | **PARTIAL — engineering/CAD subset verified; full composite missing** |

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

The following commands were executed against commit `95ba174`:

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

1. Add a provenance-controlled RT-01 catalog/UI fixture with exact 396 CFM room demand and 995 CFM selected equipment airflow.
2. Add the invalid/negative-control UI execution required by RT-05.
3. Drive CAD changed/deleted/reidentified assignment cases through full UI re-import, downstream calculation, persistence, and report assertions.
4. Add one composite RT-08 project containing HAP, selected equipment, two-room allocations, supply and return terminals, diffuser results, duct design, CAD, save/reopen, and PDF/XLSX comparisons.

**Production acceptance is not met.** The current evidence demonstrates substantial runtime coverage, including exact RT-03 and RT-04 process round trips, but the remaining composite and strict negative-control requirements must be completed before release readiness can be claimed.
