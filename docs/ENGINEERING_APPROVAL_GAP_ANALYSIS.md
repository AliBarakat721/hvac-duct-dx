# Engineering Approval Gap Analysis and Execution Register

**Repository:** AliBarakat721/hvac-duct-dx  
**Target:** controlled engineering release for HVAC duct design support  
**Status:** NOT APPROVED FOR CONSTRUCTION / NOT INDEPENDENTLY VERIFIED

This register controls the seven-phase Engineering Approval Roadmap. A phase is accepted only when production code, source evidence, independent benchmark evidence, user-facing status, and acceptance review are all present. Unknown values must remain unknown; estimates and provisional data must never be silently promoted to verified data.

## Executive disposition

The repository contains substantial infrastructure: rectangular duct sizing, typed network models, tree-flow aggregation, critical-path analysis, fitting-loss calculations, fan-pressure contracts, catalog provenance, HAP parsing, project persistence, CAD integration, and regression suites.

The product scope and engineering documents still limit claims:
- Standalone rectangular sizing is preliminary; it does not establish complete connected-system pressure or SMACNA construction compliance.
- Network topology is a rooted tree. General loops, multiple independent inlets, and nonlinear flow redistribution are not a general supported solver.
- Fixed-flow balancing calculates additional loss requirements; it does not solve damper settings or re-solve changed flows.
- Fitting coefficients require source-specific verification. Applicability must be checked against actual operating conditions and preserved in results.
- Diffuser T50/L screening is not ADPI or complete occupied-zone comfort verification.
- Manufacturer-published performance, generated estimates, missing ESP, and assumed ESP must remain distinct.
- CAD-to-engineering semantic extraction and real HAP/CAD end-to-end acceptance require real, legally usable project files.
- Fabrication and installation compliance requires applicable construction standards, project specifications, and qualified engineering review.

## Phase 1 — Calculation Reliability
**Status: OPEN — CRITICAL**
- [ ] Inventory every production equation, symbols, units, validation, assumptions, source edition/page/table, and output units.
- [ ] Add independently derived benchmark cases for air properties, Reynolds number, friction factor, equivalent diameter, straight loss, fitting loss, fan pressure, and path aggregation.
- [ ] Validate SI/IP conversions and dimensional consistency at every boundary.
- [ ] Explicitly approve transitional-flow treatment or mark it preliminary/unsupported; do not represent undocumented interpolation as a standard correlation.
- [ ] Enforce fitting applicability against actual Reynolds number, aspect ratio, geometry, flow direction, and reference-velocity basis.
- [ ] Preserve fitting validity, uncertainty, and provenance in persisted results and reports.
- [ ] Remove silent numeric substitutions from verified calculation paths.
Acceptance: a benchmark ledger under tests/engineering_benchmarks with source references, units, tolerances, expected values, and negative/boundary cases; a formula/source register; consistent GUI/report/CLI status.

Known first investigations: duct engine transitional interpolation from Re 2300–4000; fitting applicability validation and propagation of validity/provenance; lack of a complete independent benchmark ledger.

## Phase 2 — Engineering Database
**Status: OPEN — CRITICAL**
- [ ] Register each fitting coefficient, diffuser point, and equipment performance point with publisher, document/revision, page/table/figure, model/configuration, test condition, units, transcription method, and licensing status.
- [ ] Import only exact source-published manufacturer performance points into verified tables.
- [ ] Keep generated/interpolated estimates labelled and exclude them from verified selection unless a manufacturer-approved interpolation method is documented and validated.
- [ ] Validate Carrier, Miraco, rooftop, and other equipment tables against original source documents and exact model identity.
- [ ] Validate diffuser airflow, throw, spread, pressure, sound, velocity, and operating ranges against the exact model catalog.
- [ ] Store database version, source hash, import tool version, and per-row provenance.
- [ ] Add reproducible database builds and source-to-row audit reports.
Acceptance: no inferred values labelled manufacturer-published; every verified record traces to an accessible licensed source; repeatable database build; missing data blocks claims requiring it.

External dependency: proprietary ASHRAE/SMACNA/AMCA/NFPA documents and manufacturer performance tables must be supplied or obtained under valid licenses. The repository does not grant redistribution rights.

## Phase 3 — Complete Duct Network
**Status: OPEN — CRITICAL**
- [ ] Complete explicit Supply and Return calculations with consistent physical direction and boundary conditions.
- [ ] Compute every terminal path and true critical path without double-counting shared segments.
- [ ] Define fan planes and include only losses inside the declared system boundary.
- [ ] Either implement and validate general loops/multiple inlets or reject them clearly; do not claim a general network solver.
- [ ] Implement a convergent nonlinear flow redistribution solver before claiming automatic balancing or damper settings.
- [ ] Model junctions, transitions, elbows, tees, dampers, terminals, coils, filters, silencers, and other components with typed source-backed evidence.
- [ ] Validate mass conservation, pressure continuity, solver convergence, and failure behaviour.
- [ ] Add independent multi-branch Supply and Return benchmark cases.
Acceptance: independent single/multi-branch, unequal-resistance, parallel-network, return, invalid-topology, and non-convergence cases; complete fingerprints and stale-result invalidation.

## Phase 4 — Equipment & Fan Selection
**Status: OPEN — CRITICAL**
- [ ] Require a verified manufacturer operating point at required airflow, ESP, indoor condition, and outdoor condition.
- [ ] Reject operating points below required ESP; maximum ESP alone is not proof of delivered airflow at that pressure.
- [ ] Distinguish required system pressure, fan total pressure, fan static pressure, external static pressure, and catalog maximum ESP.
- [ ] Verify fan curves and operating point, including density correction and fan/system effects where applicable.
- [ ] Validate total and sensible capacity independently at design conditions.
- [ ] Validate sound, electrical data, MCA/MOCP, power, phase, and voltage from source documents.
- [ ] Never replace missing HAP ESP with a CFM preset in a verified selection path.
- [ ] Never use a guessed report fallback as a verified operating condition.
Acceptance: manufacturer curve/table provenance for every accepted candidate; negative tests for absent ESP/curve and out-of-range points; independent fan-system benchmarks.

## Phase 5 — CAD / HAP Integration
**Status: OPEN — HIGH**
- [ ] Validate DXF units, scale, transforms, layers, and geometry before engineering interpretation.
- [ ] Extract rooms, boundaries, terminals, ducts, fittings, equipment, and obstacles with confidence and provenance.
- [ ] Require explicit mapping where geometry or room identity is ambiguous.
- [ ] Match HAP and CAD rooms by stable identity/explicit mapping, never row order or count.
- [ ] Validate load and airflow conservation and prevent duplicate loads.
- [ ] Map network elements to originating CAD entities and preserve mappings through edits.
- [ ] Detect collisions/clearances only for imported and validated obstacle classes.
- [ ] Re-import exported DXF and verify units, layers, dimensions, and entity counts.
Acceptance: paired anonymized real HAP and CAD files, golden mappings/airflow balances, save/reopen/recalculate/export/re-import checks on supported operating systems, and explicit unrecognized-geometry reporting.

## Phase 6 — Construction & Documentation
**Status: OPEN — HIGH**
- [ ] Define duct pressure classes, material/gauge tables, reinforcement, joints, sealing, leakage, and deflection from applicable standards and project specifications.
- [ ] Define insulation, vapour barrier, condensation control, and exposure requirements.
- [ ] Define supports/hangers, spacing, loads, anchorage, vibration isolation, and seismic requirements where applicable.
- [ ] Include fire/smoke dampers, fire-rated penetrations, access doors, and maintenance clearances.
- [ ] Add fabrication geometry only where source geometry and construction method are validated.
- [ ] Generate coordinated schedules, calculation reports, drawings, and revision-controlled submittals.
- [ ] Distinguish preliminary drawings from fabrication/installation drawings.
Acceptance: exact standard editions/project specification references and independent construction-detail review by a qualified engineer.

## Phase 7 — Independent Engineering Acceptance
**Status: OPEN — RELEASE BLOCKER**
- [ ] Prepare reference projects spanning single/multi-zone, Supply/Return, and relevant equipment/network cases.
- [ ] Independently reproduce calculations with a qualified HVAC engineer or validated independent tool.
- [ ] Resolve critical/high findings or restrict scope so unsupported cases are blocked.
- [ ] Run full regression on supported Python versions and installed distributions.
- [ ] Perform interactive GUI acceptance on Fedora and Windows at supported display scaling.
- [ ] Perform real-file CAD/HAP acceptance and export re-import checks.
- [ ] Review reports, warnings, assumptions, provenance, and revision traceability.
- [ ] Obtain named engineer sign-off for defined scope and jurisdiction.
- [ ] Publish a controlled release with versioned calculation basis, database, limitations, and change log.
Acceptance: signed independent engineering review, reproducible validation dossier, no unresolved critical/high issues within declared scope, and accurate release limitations.

## Cross-cutting release blockers
Verified/approved output must be blocked by missing required input, untraceable/provisional/out-of-range fitting data, generated manufacturer data used as published, missing ESP/fan operating point, stale fingerprints, unsupported topology/geometry, unresolved critical diagnostics, or unverified construction/fire/code requirements represented as compliant.

Every output must state one status: VERIFIED, PRELIMINARY, UNVERIFIED, UNSUPPORTED, or INVALID. The status must propagate consistently through GUI, reports, exports, and persistence.

## Execution policy
- Work on a dedicated branch with small reviewable commits.
- Fix production code; never weaken tests or change expectations to hide defects.
- Add regression coverage with each correction.
- Run targeted tests, then full Python 3.11/3.12 CI.
- Review the exact tested HEAD before merge.
- Do not merge a partially implemented phase.
- CI success is software regression evidence, not engineering approval.
- Do not claim engineering approval; a qualified engineer must sign off the defined scope.

## Execution order
1. Phase 1: calculation and data fail-safe audit plus independent benchmarks.
2. Phase 2: source/provenance and catalog correction.
3. Phase 3: complete Supply/Return pressure and explicitly bounded network solver.
4. Phase 4: manufacturer operating-point and fan-curve gating.
5. Phase 5: real CAD/HAP geometry and mapping acceptance.
6. Phase 6: construction/code documentation.
7. Phase 7: independent acceptance and controlled release.

Parallel implementation is allowed only where interfaces and evidence contracts are stable. Final acceptance remains gated in this order.