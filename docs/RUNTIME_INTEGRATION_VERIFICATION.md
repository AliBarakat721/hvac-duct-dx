# Runtime Integration Verification (RT-01 to RT-08)

**Branch:** `integration/final-project-completion`  
**Status:** NOT VERIFIED — code integration only  
**Release gate:** Do not mark the application production-ready until every required runtime scenario below has been executed in the real application and evidence is attached.

This document is an evidence register, not a claim that the workflows have passed. Unit tests, static checks, successful Git merges, and code inspection do not substitute for the end-to-end runtime scenarios.

| ID | Required runtime scenario | Acceptance evidence required | Current status |
|---|---|---|---|
| RT-01 | Equipment airflow → diffuser selection, including 396 CFM room and 995 CFM equipment fixture; verify the documented allocation policy | UI screenshots/logs showing selected equipment airflow, allocation to rooms/terminals, diffuser calculation inputs and results | NOT RUN |
| RT-02 | Supply network shared upstream flow: 1000 + 1500 CFM terminal demands → 2500 CFM shared main | Saved fixture, UI result and solver trace proving conservation at every segment | NOT RUN |
| RT-03 | Return network: 400 + 600 CFM return grilles → 1000 CFM shared return segment and equipment sink | UI result and solver trace proving grille-to-sink direction and conservation | NOT RUN |
| RT-04 | Fitting dynamic loss: 500 CFM, K=0.5, 1000 FPM, density 1.2 kg/m³ → approximately 7.74 Pa | Runtime input/output record plus evidence that the fitting contribution is included exactly once in the segment/path total | NOT RUN |
| RT-05 | Actual UI critical-path workflow | Complete source-to-terminal paths, per-segment losses, selected highest-loss path, and validation behavior visible in the UI | NOT RUN |
| RT-06 | Fan pressure from the real connected network and critical path | Traceable pressure budget with component provenance and explicit incomplete/unknown state; missing inputs must not become a false zero/PASS | NOT RUN |
| RT-07 | DXF import → geometry extraction → room/terminal assignment → network mapping → solver → UI → persistence → report; include a nonrectangular room and manual assignments | One reproducible project fixture, screenshots/logs at each stage, and proof manual assignments survive automatic operations | NOT RUN |
| RT-08 | Full persistence round trip: save → close application → terminate process → launch a new process → reopen project → recalculate → export PDF and Excel | Original and reopened project artifacts, process-level evidence, comparison of models/results/assignments, and generated PDF/Excel outputs | NOT RUN |

## Evidence protocol

For each scenario, record:
- application version and exact integration commit SHA;
- operating system and Python version;
- fixture/project file and input values;
- ordered execution steps and screenshots or logs;
- expected versus actual values, including units and tolerances;
- result: PASS, FAIL, BLOCKED, or NOT RUN;
- defects, linked issue/PR, and retest evidence.

Do not change a status to PASS from unit-test coverage alone. If a scenario is not executable through the current UI, mark it BLOCKED and identify the missing integration rather than treating a lower-level unit test as acceptance.

## Known implementation boundaries

- Critical-path pressure analysis currently supports SUPPLY semantics; RETURN critical-path direction still needs an explicit implementation/verification.
- The fan package provides a preliminary traceable pressure budget, not authoritative manufacturer FESP selection.
- Fitting coefficients are supplied with provenance; no authoritative coefficient database is bundled.
- The CAD pipeline is DXF-based; native DWG parsing is not claimed.
- No evidence has yet been recorded here for full UI, persistence, or report round-trip acceptance.
