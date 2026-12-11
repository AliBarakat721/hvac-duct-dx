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

## Evidence inventory — Library files inspected on 2026-12-11

The following source files are present in the project Library and have been inspected. Their presence removes the earlier assumption that all source material must be supplied again; it does **not** by itself establish licensing scope, source authenticity, applicability, or engineering verification.

### ASHRAE reference material

- `Fundamentals_selected.zip` contains the ASHRAE Handbook—Fundamentals, 2017 SI Edition selected PDFs: Chapter 8 (Sound and Vibration, 22 pages), Chapter 18 (Nonresidential Cooling and Heating Load Calculations, 66 pages), Chapter 20 (Space Air Diffusion, 10 pages), and Chapter 21 (Duct Design, 89 pages), plus a table of contents.
- `hvac_database_.zip` contains an SQLite database reporting version 4.0.0. Inspected table counts: Menu 323, Equation 2,549, Input 1,048, Output 1,721, TblFile 235, TblDataPoint 17,601, TblBlock 309, Drawing 478, Constants 16. A nested archive contains 714 drawing/table assets.
- Database table metadata and revision fields must be carried into each imported record. The current count of equations or datapoints is not evidence that every fitting has been independently validated or that every record is licensed for redistribution.

### Manufacturer equipment workbook

`hvac_catalog.xlsx` contains 5 sheets and 8 exact system model identifiers:
`53QDMT12-718`, `53QDMT18-718`, `53QDMT24-718`, `53QDMT30-718`, `53QDMT36-718`, `53QDMT42-718`, `53QDMT48-518`, and `53QDMT60-518`.

Inspected row counts excluding headers:
- Equipment_Models: 8
- Airflow: 210
- Sound_Level: 210
- Cooling_Performance: 2,976
- Heating_Performance: 1,674

The Cooling_Performance sheet has source_page values 15–29. The Heating_Performance sheet has 135 rows with a blank source_page. These 135 rows must be quarantined from source-verified import until their source pages are recovered. The workbook contains airflow/ESP operating points and performance tables, but the current inspection did not establish that it includes complete manufacturer fan curves or original manufacturer document identity/revision. Do not infer a fan curve from sparse tabular points or treat maximum ESP as proof of delivered airflow at a required operating point.

### Diffuser catalogue

The 24-page AL-ANDALOSIA PDF includes round ceiling diffuser and square/rectangular diffuser performance data, neck velocity, airflow, total pressure, throw and NC/sound information, plus circular ceiling diffuser SI data. Some definitions/notes appear inconsistent or ambiguous (including throw terminal-velocity wording); source tables must be transcribed with page/model/units and independently checked before verified use. Duplicate Library copies of the same 1,354,253-byte PDF were found; keep one canonical source hash in the import manifest.

### Real-project test inputs

- `Systems_Design_Report.RTF` is a 161-page Carrier HAP v4.90 report. It provides report-level golden values (for example G01: 693.1 ft², 995 CFM, 25.3 MBH total cooling coil load, 22.8 MBH sensible coil load, 122 CFM outdoor air). This is a report, not the native HAP project file.
- `1-Office Building Project 15 spaces.dwg` is present (4,943,711 bytes). Its units, coordinate scale, layer semantics, and room boundaries still require programmatic validation before it can be a CAD golden fixture.

### Remaining source evidence gaps

- No SMACNA standard file was identified in the inspected Library items/search results so far. Do not mark SMACNA construction tables as available until an exact document and edition are located.
- Original manufacturer catalog/document identity and revision for the 53QDMT workbook have not yet been established. Preserve the workbook as an imported secondary dataset with source-page gaps explicitly represented.
- The report and DWG are not yet a validated paired golden fixture: their room/system correspondence and geometry-to-load mapping have not been proven.
- No qualified engineer sign-off has been supplied or recorded.

### Immediate implementation implications

1. Build a reproducible source manifest and importer with source hashes, sheet/table/page, exact model, units, conditions, row-level provenance and quarantine reasons.
2. Import complete, traceable rows as source-transcribed data, but keep them `UNVERIFIED` until checked against the original manufacturer document. Quarantine the 135 heating rows with missing page references.
3. Use ASHRAE database evaluations through the existing adapter only with explicit fitting category, reference-velocity convention and geometry. Keep generated coefficients `PROVISIONAL` until applicability and source evidence are checked.
4. Keep the legacy ESP calculator clearly `PRELIMINARY`; its fixed generic friction/fitting/accessory constants are not a system pressure calculation. Unknown accessories must raise a validation error, never contribute zero silently. The equipment-selection path currently rejects values still marked as calculator estimates; preserve this guard.
5. Create HAP report golden tests and CAD fixture tests as separate stages; do not claim paired CAD/HAP acceptance until explicit room mappings and load/airflow conservation pass.


## Phase 1 implementation progress — 2026-12-11

The following software fail-safe changes have been committed on this PR branch. They are not a Phase 1 acceptance claim; full regression and independent calculation benchmarks remain pending.

- The legacy ESP dialog result is explicitly labelled as a preliminary estimate and carries `PRELIMINARY_ESTIMATE_NOT_FOR_VERIFIED_SELECTION`. Its existing equipment-selection rejection guard is retained.
- Invalid, negative, non-finite, boolean, or malformed ESP inputs are rejected. Unknown accessory keys raise an error instead of silently adding zero pressure loss.
- Report catalog lookups no longer substitute a different fan speed, a lower ESP point, a lower outdoor-temperature point, or a different heating outdoor condition. A missing required fan/design condition or an unavailable qualifying catalog point produces no performance lookup result.
- Report operating inputs are normalized as finite numbers before lookup; missing/invalid ESP remains unavailable rather than becoming a numeric default.

Regression coverage has been added for these guards, but it must be run on the final branch HEAD before any status is changed.

### Phase 1 items still open

- Independent benchmark ledger for duct friction, fitting losses, fan pressure and path aggregation.
- Audit all selection/report/legacy code paths for assumed outdoor/indoor conditions, defaulted ESP, generated catalog points, and stale state.
- Verify the full equipment-selection operating-point comparison and ensure maximum ESP is never treated as a delivered airflow point.
- Confirm fitting applicability status/provenance propagates through orchestration, persistence, GUI and reports.
- Review transitional-flow treatment and all unit conversions against independently derived reference cases.
- Perform complete Python 3.11/3.12 CI and targeted GUI/integration regression after the implementation batch is complete.

## Equipment-selection implementation progress — 2026-12-11

The following selection-path corrections are now committed for review. They are implementation progress only; they do not certify the manufacturer catalogue or close Phase 4.

- The existing manufacturer catalogues remain intact and continue to be discovered through the existing CatalogRegistry and RegistryCatalogSource. No replacement database or parallel manufacturer catalogue was introduced.
- Indoor dry-bulb, indoor wet-bulb, and outdoor dry-bulb are now explicit inputs to catalog performance lookup. The legacy selector and the Phase 3 engineering selector expose these conditions instead of silently fixing indoor conditions or silently choosing an outdoor condition.
- Cooling lookup selects only source-published points at or above the requested ESP and outdoor dry-bulb, at the specified indoor DB/WB. Airflow and cooling points must share the same ESP operating point within 0.005 in.wg; maximum ESP alone does not establish delivered airflow.
- A requested fan speed is no longer replaced by another published speed. When the user selects Any, the engine chooses a speed that has both airflow and cooling data, preferring High and recording a resolution note.
- Sound lookup requires a published point at or above the required ESP. A requested sound limit cannot pass when the sound point is missing.
- Phase 2 room engineering now carries an optional indoor wet-bulb source value and preserves source provenance for the design temperatures. System aggregation rejects rooms with conflicting application, electrical scope, or design conditions rather than copying the first room's conditions.
- Rooftop generated performance remains marked generated_unverified and excluded from verified selection. ASHRAE fitting data remains a separate engineering reference; it is not used to invent manufacturer unit performance.
- Regression fixtures were updated to state their design conditions explicitly. Tests were added for missing conditions, mixed system conditions, and fan-speed substitution prevention.

### Remaining Phase 4 acceptance work

- Run the full suite on the exact final HEAD under Python 3.11 and 3.12; resolve every failure without weakening engineering assertions.
- Verify the real legacy UI and Phase 3 UI paths visually and interactively, including changed design-condition inputs and stale-result invalidation.
- Verify that the selected airflow and cooling data represent a common manufacturer operating point for every accepted catalog family.
- Review heating-condition selection separately; no unverified heating condition may be substituted.
- Validate each accepted point against the original manufacturer source document, including document revision, page/table, model configuration, and licensing status.
- Add independent operating-point benchmarks and qualified engineer review before any verified-for-design claim.
- Catalog import no longer fabricates `High`, 27/19/43 °C, or 2/1 °C operating points from model-level ratings. A cooling operating point is written only when the source provides fan speed, ESP, indoor DB/WB, and outdoor DB; a heating point requires an exact source heating outdoor condition. Generic catalogs without these fields remain registered but cannot be treated as verified operating-point candidates.
