# HVAC Duct DX Integration Audit — 2026-12-06

## Scope and repository state

This audit covers the repository at `origin/main` commit `8857e666aa05c06232472eaefe91762d8d5eb3a7`, plus the validation-policy changes in this work. The working tree was clean before implementation. The project is a PySide6 desktop application with pure-Python engineering engines and versioned JSON project persistence.

The audit deliberately preserves the existing architecture. Room geometry remains authoritative in persisted room data, duct calculations remain authoritative in immutable engineering result snapshots, and reports read validated persisted data or a supplied result snapshot rather than recalculating from arbitrary widgets.

## Source-of-truth and data-flow matrix

| Domain | Authoritative source | Transform / consumer | Persistence | Provenance / invalidation |
|---|---|---|---|---|
| HAP loads, airflow, ESP | Parsed HAP result or deliberate manual input | `hap_parser.py`, structured `hap/` parser, equipment requirements | `systems`, `selection_inputs`, cart snapshots | `validation_status`, warnings, critical errors, override reason |
| Room geometry | `Room` / `cad_room_data` payload | Room Designer, placement validation, diffuser selection | cart room payload | `layout_stale` and validation errors |
| Equipment selection | Confirmed cart or Phase 3 `ConfirmedSelection` | equipment selection engine, downstream contract | `cart`, `selections` | catalog and requirement provenance; revalidation status |
| Shared airflow | explicit equipment airflow plus `room_airflow_allocations` | `airflow_utils.resolve_diffuser_airflow`, duct integration | cart equipment fields | selected-equipment allocation; invalid if coverage or capacity fails |
| Diffuser result | selected diffuser snapshot | diffuser calculator/report | cart snapshot | result is stale/invalidated when inputs or room layout change |
| Duct network | typed input JSON and calculated result | network solver, critical-path and fan analysis | `engineering_data.duct_design` | input/result fingerprints; UI clears stale result on edits |
| CAD import and assignments | imported entities plus explicit mapping JSON | CAD mapping, network builder, room assignment | `engineering_data.cad` | entity signatures and manual/automatic assignment provenance |
| Unified report | validated project document | `project_reporting.project_report_table` | exported artifact only | source path is emitted; no engineering recalculation |

Stable IDs are used for confirmed selections, equipment, terminals, rooms, CAD handles, and network elements where the relevant workflow supports them. Display names remain labels, not the sole relationship key.

## Dependency and invalidation map

- HAP input changes invalidate the active equipment search results and any downstream cart/diffuser/duct/report state that was based on the previous system data.
- Equipment replacement preserves compatible room, CAD, diffuser, return, VCD, annotation, and unknown future fields. Equipment-derived values are replaced. Downstream calculations are revalidated through existing layout/result stale flags and the next explicit calculation.
- Shared equipment allocation changes invalidate diffuser and duct calculations for affected rooms; missing, duplicate, non-positive, or over-capacity allocations are rejected rather than equally distributed.
- Diffuser or return selection changes affect terminal inputs and invalidate connected duct results until recalculated.
- Room geometry changes mark saved diffuser layouts stale and revalidate placement on restore; invalid saved layouts do not remain presented as valid.
- Duct input edits clear the connected-network result and disable stale exports until recalculation.
- CAD mapping edits, changed entity signatures, missing manual entities, and reidentified entities produce diagnostics and block calculation until the mapping is explicitly resolved.
- Report export consumes the current validated snapshot and does not silently recalculate or mutate project state.

## HAP validation policy

The legacy parser now exposes `validation_status` with these values:

- `VALID`: no parser warnings or critical errors.
- `VALID_WITH_WARNINGS`: warnings exist, but no critical error was detected.
- `INVALID`: a critical parser error exists; downstream equipment selection is blocked.
- `MANUALLY_OVERRIDDEN`: the user explicitly confirmed applying data with critical errors. The original errors remain stored and the override reason is recorded.

Sensible load greater than total load is not silently changed to zero. If a valid SHR is present, the parser records a warning and explicitly derives a corrected sensible value from total load × SHR. Without a valid SHR, the parsed value is preserved for review, the import is `INVALID`, and equipment search is blocked. Zero, missing, and invalid values remain distinct where the legacy contract permits them; optional ESP remains unknown when absent rather than being treated as HAP-confirmed.

The structured parser retains source section, source line, normalized value, confidence, and validation issues. It remains a separate compatibility path from the legacy UI adapter.

## Airflow allocation and return-airflow behavior

A shared equipment unit requires one explicit positive allocation for every served room. Allocation may be below rated unit airflow and reports the unallocated remainder; it may not exceed available equipment airflow. Diffuser selection uses selected equipment airflow for a single-room unit and the explicit room allocation for shared equipment. Room load is retained for reconciliation and is never an implicit equipment-airflow substitute.

The project already carries explicit return-airflow fields and return diffuser selections. Any fallback that treats return airflow as equal to supply must be labelled as an assumption in the consuming result/report; absent return data must not be described as measured or HAP-confirmed. The current network integration explicitly distinguishes supply and return network types; equipment-to-diffuser integration remains supply-only by contract.

## Persistence and migration

Project documents use schema version 7. Migration is additive, records applied schema edges, preserves unknown runtime fields, validates optional engineering containers, and restores old projects without inventing confirmed selections or engineering geometry. Save is atomic and rejects malformed JSON, duplicate keys, unsupported newer schemas, invalid non-finite markers, duplicate cart systems, invalid allocations, and invalid room layouts.

The available automated persistence coverage includes airflow allocation round trips, CAD assignment preservation, project reopen, schema migration, stale diffuser-layout handling, duct result fingerprints, PDF/XLSX report output, and a two-process application round trip. A complete single fixture containing every requested HAP/equipment/multi-room/return/diffuser/duct/CAD payload is not currently present.

## Verification matrix

| Requirement | Automated test | Runtime test | Status |
|---|---|---|---|
| HAP A/B isolation and complete system switching | Multi-system parser and app tests; no exhaustive UI A/B field matrix | No full manual A/B session evidence | PARTIAL |
| HAP critical errors are preserved and gated | Legacy parser and app validation-gate regressions | No physical desktop session | PASS for implemented gate / PARTIAL overall |
| Multi-room allocation validation and persistence | `test_airflow_allocation_contract.py`, airflow resolution tests | No full GUI allocation session | PASS at model/persistence level / PARTIAL UI |
| Safe equipment replacement | Cart replacement and duct integration tests | No full interactive replacement session | PASS at model/UI-controller level |
| Equipment → diffuser → duct relationships | Duct integration and runtime network tests | Supply network runtime covered; complete equipment/diffuser fixture absent | PARTIAL |
| CAD import, mapping, assignments, DXF round trip | CAD mapping, assignment-preservation, runtime round-trip tests | Offscreen Qt runtime round trip covered for CAD subset | PASS for covered subset / PARTIAL full scope |
| Unified report snapshot consistency | Project reporting and duct report tests; runtime PDF/XLSX parity for network subset | Full all-domain report parity not run | PARTIAL |
| Return airflow provenance | Return-network engine tests and explicit network typing | Exact return save/reopen/report lifecycle not run | PARTIAL |
| Tab state and invalidation | UI stale-result and smoke coverage | No exhaustive manual tab-session evidence | PARTIAL |
| Save/reopen/migration | Persistence suite and two-process runtime round trip | Supply/fitting/fan/CAD subset verified | PASS for covered subset / PARTIAL full scope |
| Full engineering scenario with all domains | No single complete end-to-end fixture | Not run | NOT RUN |
| Runtime release readiness | 739 tests pass; six skipped; three deprecation warnings | Existing runtime register still records unverified scenarios | NOT READY |

## Validation commands and results

- `QT_QPA_PLATFORM=offscreen pytest -q`: **739 passed, 6 skipped, 3 warnings**.
- `ruff check .`: **passed**.
- `python -m compileall -q .`: **passed**.
- `git diff --check`: **passed** before final changes and must be rerun before commit.
- `python -m build --no-isolation`: blocked by the system interpreter's `wheel==0.42.0` while `pyproject.toml` requires `wheel>=0.43`; this is an environment/tooling limitation, not an application test failure.

## Remaining issues

### P1 — Complete-domain runtime acceptance is incomplete

The repository does not yet contain one reproducible runtime fixture proving the entire requested chain from HAP import through multi-room equipment allocation, supply/return terminals, duct design, CAD, save/reopen, and all reports. Existing evidence verifies substantial subsets, but production readiness must not be claimed for the unverified composite workflow.

Recommended next action: add a dedicated offscreen two-process fixture containing two rooms, explicit supply and return allocations, one equipment replacement, diffuser snapshots, CAD assignments, and unified report value comparisons.

### P2 — Return-airflow lifecycle coverage is narrower than supply coverage

Return network calculation is implemented and tested at the engine/UI level, but the exact return result has not been included in the separate-process save/reopen and PDF/XLSX parity harness.

Recommended next action: extend the runtime round-trip harness with a return network and assert direction, sink relationship, airflow, provenance, and report parity.

### P2 — Packaging check depends on system build backend versions

The package build command fails under `/usr/bin/python` because the system `wheel` is older than the declared build requirement. The editable development install and test environment are functional.

Recommended next action: run the build in an isolated environment using the declared build-system requirements, or update the CI job to install build dependencies before invoking `python -m build`.
