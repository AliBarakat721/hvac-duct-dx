# HVAC Duct DX — Master Integration Roadmap
**Repository:** `AliBarakat721/hvac-duct-dx`  
**Planning branch:** `feature/unified-hvac-project`  
**Review date:** 2026-12-08  
**Purpose:** Preserve the verified P1/P2 work and define the remaining implementation, integration, verification, and release sequence.

---

## 1. Repository baseline reviewed

The GitHub repository was reviewed on 2026-12-08.

| Item | Verified state |
|---|---|
| Development branch | `feature/unified-hvac-project` |
| Development branch HEAD | `b7e5b44876e2dea6c48cfea89e413e20241ed880` |
| `main` HEAD | `5eaf42c3d288d66c3b3fd93603517b02ef59cf6e` |
| Compare result | Feature branch is 16 commits ahead, 0 behind `main` |
| Latest feature-branch commit | `docs(p2): record persistence checkpoint` |
| P2 status from current plan | Slices 1.3, 1.4, 2, 3, 4, 5, and 6 are implemented/published; formal Slice 6 acceptance still needs P2-specific process-restart evidence |
| Merge status | No merge of this feature branch into `main` is recorded in the reviewed state |

**Important:** The 16-commit comparison is a GitHub branch comparison, not a local working-tree inspection. GitHub connector review cannot prove that a separate Manus/local workspace is clean. Before any new implementation, the agent must inspect its actual local branch, status, staged/unstaged/untracked files, fetch origin, and compare exact SHAs. Never discard unknown work.

### Documentation naming conflict to resolve

The repository contains documents using the label “P2” for different scopes:

- `docs/P2_FINAL_ACCEPTANCE.md` records an earlier P2.4 acceptance baseline on `main` (`3f364664...`, dated 2026-12-07).
- `docs/P2_HVAC_CAD_INTEGRATION_PLAN.md` and `docs/P2_FINAL_ACCEPTANCE_REPORT.md` describe the current master-plan P2: Unified Project Model & Relationships. Their Slice 5/6 implementation-complete status is accurate, but the Slice 6 test evidence does not prove a separate-process restart.

Do not treat the older P2.4 acceptance document as evidence that the current Unified Project Model P2 is complete. `tests/test_p2_process_restart.py::test_p2_relationships_survive_separate_process_restart` now provides local process-restart evidence: separate Python processes create and restore the relationship graph from the saved project, compare relationship identities/statuses/endpoints and validation output, and verify a missing-room negative control is invalid. The test passes, but formal P2 acceptance remains open until this evidence is published. The earlier `tests/test_p2_slice6_acceptance.py::test_full_cad_relationship_save_open_restore_and_revalidate` remains an in-process test; `tests/runtime_app_roundtrip.py` covers connected-network/report persistence, not the P2 relationship graph.

---

## 2. Delivered work — P1 Persistent Entity Identity

**Published P1 commit:** `5eb9f7c871d02717809deb9cfdc49fda5a2dc64e`  
**Current plan's recorded P1 baseline:** same commit.

### Implemented

- Added `entity_identity.py` as the shared stable-identity helper for HVAC entities.
- Introduced canonical `indoor_unit_id` for Indoor Unit placements.
- Added opaque UUID generation for newly created entities.
- Added deterministic, idempotent identity recovery for legacy Indoor Unit placements that did not persist an ID.
- Accepted legacy `id` as a migration alias, then emitted the canonical `indoor_unit_id` field.
- Added collection of Indoor Unit IDs for cross-reference validation.
- Updated project component handling so Outdoor Unit placements use project-level `component_id` identity and can reference Indoor Units through `connected_indoor_unit_ids`.
- Integrated identity normalization/validation with project persistence.
- Updated Room Designer serialization to preserve stable Indoor Unit identity.
- Added `tests/test_p1_entity_identity.py`.

### P1 invariants to preserve

- IDs are identity; names, labels, list positions, and coordinates are not identity.
- Outdoor Units remain project-level components, not room-local Indoor Units.
- Legacy documents must be normalized deterministically without changing the meaning of existing placements.
- Duplicate or unknown cross-references must be rejected at the appropriate validation boundary.
- Do not generate a second identity system in later phases.

---

## 3. Delivered work — P2 Unified Project Model & Relationships

**Current feature-branch checkpoint:** `b7e5b44876e2dea6c48cfea89e413e20241ed880`

### Completed and published slices

#### Slice 1.3 — Relationship contract hardening
- Recursive immutable JSON metadata.
- Reject cyclic, unsupported, and non-finite values.
- Deterministic identity validation with explicit required identity fields.
- Segment-set identity independent of input ordering.
- Detached JSON-compatible serialization.

Reported commit: `ce5af30ab3afba153ec03e0ddefcc222d3a35449`.

#### Slice 1.4 — Relationship status history
- Immutable status-transition events.
- UTC-aware timestamps.
- Actor/reason provenance.
- Idempotent same-status transitions.
- Validated transition chains and backward-compatible empty history when absent.

Reported commit: `70e4a0021e9a145e055daa3d9192bcb2641fdf8f`.

#### Slice 2 — Referential Integrity Validator
- Added `integration/referential_integrity.py`.
- Read-only validation of canonical rooms, Indoor/Outdoor Units, CAD drawing/session scopes, terminals, networks, nodes, and segments.
- Detects missing, duplicate, ambiguous, stale, wrong-project/system, and ownership/type mismatches.
- Delegates duct topology validation to the existing network validator.
- Produces deterministic structured diagnostics and does not repair or mutate source state.

#### Slice 3 — CAD Relationship Adapters
- Added `integration/cad_relationship_adapters.py`.
- Requires explicit drawing/session/revision/fingerprint identity and explicit canonical room and terminal-placement identity.
- Produces room-terminal, terminal-network, and CAD-segment-network relationships.
- Reuses the existing CAD mapping/network builder.
- Atomic and idempotent import behavior.
- Preserves missing/changed source mappings as stale review records.
- Does not infer identity from proximity, labels, filenames, or geometry.

Implementation commit: `176a85cb05696075daadae8624f19c57d6bfa76e`.  
Slice 3 checkpoint commit: `41f6510d47151476c588562425dfbe540cf271e3`.

#### Slice 4 — Persistence Integration
- Persists optional `engineering_data.project_relationships`.
- Restores a validated `ProjectRelationshipRegistry`.
- Legacy documents without this payload restore an empty relationship registry.
- Malformed payloads fail at the existing project validation boundary before runtime restoration.
- At this slice, used the schema-v8/additive `engineering_data` architecture; schema 9 was later introduced for explicit ESP-state persistence and migration.
- Preserves the existing atomic save and load rollback boundaries.

Implementation commit: `420a0f4a44325acc0630fb1a021111513d4f2dc8`.  
Cleanup commit: `7900292f7c8de416dd7b86c7df8e7692dcdccf03`.  
Final documentation checkpoint: `b7e5b44876e2dea6c48cfea89e413e20241ed880`.

Reported verification for Slice 4: 173 tests passed; Ruff check/format, Python compilation, and `git diff --check` passed. These are Manus-reported execution results, not a test run performed during this GitHub review.

### P2 implementation delivered; remaining acceptance evidence

#### Slice 5 — Relationship Review & Diagnostics UI
- Implemented in the feature branch and documented in `docs/P2_HVAC_CAD_INTEGRATION_PLAN.md`; diagnostics are read-only and use the canonical validator. Manual visual UI review remains a documented limitation.

#### Slice 6 — P2 End-to-End Acceptance
- The in-process acceptance test verifies CAD relationship graph save/open restoration, identity/history/provenance, revalidation, and failure handling.
- Still required: a P2-specific test that saves the CAD relationship graph, terminates the application process, starts a new process, reopens the project, and revalidates the same identities and relationships.
- Do not substitute `tests/runtime_app_roundtrip.py` for this gate; it verifies connected-network/report persistence, not the P2 relationship graph.

**P2 exit condition:** all six slices are implemented, UI diagnostics are connected to the real project lifecycle, and a P2-specific process-restart acceptance test passes with a published report. The implementation is delivered, but formal P2 acceptance remains open until the process-restart evidence exists.

---

## 4. Remaining master plan after P2

The sequence below preserves the existing roadmap intent while accounting for what is already present in `main`.

## P3 — Room-by-Room Workflow Synchronization

### Existing foundation already present
The current `main` and feature branch contain the P3.1 Unified Room Engineering work. The reviewed files have identical Git blob SHAs on both branches for:
- `integration/project_room_service.py`
- `room_engineering/matching.py`
- `tests/test_project_room_lifecycle.py`
- `docs/P3.1_UNIFIED_ROOM_ENGINEERING.md`
- `docs/ROOM_ENGINEERING_INTERFACE_CONTRACT.md`

The P3.1 implementation includes:
- Persistent canonical `project_room_id` / `ProjectRoomService` registry under `engineering_data.unified_room_registry`.
- CAD/HAP/Designer source mapping and provenance slots.
- Geometry revisions and stale-state handling.
- Explicit HAP mapping confirmation/rejection.
- Validation and approval history with actor/reason.
- `require_ready_for_calculation()` domain gate.
- Project Room Registry UI dialog on Diffuser Selection.
- Canonical room ID and geometry revision carried into the Room Designer bridge and diffuser records.
- Registry-backed readiness checks in the documented primary equipment-requirement and diffuser paths.
- Legacy no-registry project compatibility.

P3.1 is **not declared fully accepted** in its own report. Do not rebuild it. Close its documented gaps as part of P3.

### P3.2 — Complete source synchronization and readiness enforcement
1. Implement/test explicit CAD ↔ canonical ProjectRoom mapping in the actual application workflow; preserve source drawing/session/handle provenance.
2. Implement/test HAP ↔ canonical ProjectRoom mapping using stable source identity and explicit confirmation. Do not infer a mapping from a display name alone.
3. Complete explicit canonical-room association for Room Designer layouts, diffuser placements, and return placements.
4. Audit every production entry point that can initiate room-dependent engineering: equipment requirements, diffuser selection/calculation, airflow allocation, Room Designer calculations, duct terminal creation, and reports.
5. Apply the readiness gate where the domain contract requires it. Preserve legacy no-registry behavior only for legacy projects; do not silently bypass readiness when a canonical registry exists.
6. Make geometry/input revision changes invalidate only the affected downstream data, with clear stale reasons and revalidation requirements.
7. Verify project/system ownership and duplicate-room handling in multi-system projects.
8. Add tests for renamed/reordered/duplicate room names, ambiguous HAP matches, changed geometry, rejected mappings, stale Designer/diffuser data, and cross-system references.

### P3 acceptance
- One canonical room identity is used across CAD, HAP, Room Designer, diffuser, and room-level equipment workflows.
- Every required production calculation path checks the current canonical room readiness.
- Explicit mapping and approval history survive save/reopen.
- Geometry edits stale dependent data deterministically.
- Legacy projects remain compatible without fabricated relationships.
- Real CAD and HAP sample data are exercised; synthetic fixtures alone are not sufficient for final runtime acceptance.

**Known P3 evidence gap:** the P3.1 report says real CAD and HAP files have not been jointly imported/matched in a real project, and not every lower-level/external calculation path has been proven gated.

---

## P4 — Equipment & Duct Integration

### Objective
Connect confirmed equipment selections, room allocations, air terminals, and existing duct networks through explicit stable identities and validated project relationships. Reuse existing engineering engines; do not create replacement solvers or duplicate cart/project state.

### Work packages
1. Audit the existing HAP → equipment requirement → equipment selection → selection cart flow and identify the authoritative data at each boundary.
2. Use P1 `indoor_unit_id`, Outdoor Unit `component_id`, canonical `project_room_id`, and P2 relationship records for all cross-domain links.
3. Validate multi-room equipment allocations explicitly. Missing, duplicate, non-positive, or over-capacity allocations must produce actionable errors; do not distribute airflow equally or infer it from room load.
4. Connect confirmed equipment airflow and room allocation to the existing diffuser selection input contract.
5. Preserve supply and return as independently typed airflow/network domains. Do not assume return airflow equals supply airflow when source data is absent.
6. Connect diffuser/return placement identities to existing `DuctTerminal` records and network/node relationships through explicit mappings.
7. Ensure equipment replacement, room geometry changes, diffuser/return edits, and CAD mapping changes invalidate affected downstream results.
8. Preserve result fingerprints, provenance, units, and stale-result blocking through recalculation and reporting.
9. Keep the existing `duct_design/network`, sizing, critical-path, fitting, and fan engines authoritative. P4 is integration, not a rewrite of their formulas.

### P4 acceptance
- A confirmed equipment selection is linked to the correct canonical room(s) and Indoor/Outdoor Unit IDs.
- Multi-room airflow allocation is explicit, validated, and persisted.
- Diffuser/return terminal references resolve to the intended existing network terminals.
- Supply and return values remain separate and correctly typed.
- Editing/replacing upstream data marks affected calculations stale and prevents stale exports.
- Save/reopen preserves the same identities, allocations, relationships, and result fingerprints.

### Existing runtime gap to close
RT-01 uses separate, provenance-controlled quantities: the verified equipment catalog operating point is the equipment's available capacity, while HAP airflow is the room demand. Do not overwrite either value or treat them as equivalent. Equipment selection must compare catalog capacity against the HAP demand and reject any operating point that does not satisfy it. In particular, the `53QDMT60-518` 992 CFM catalog point does not satisfy the 995 CFM demand in `tests/hap/fixtures/G01.RTF`; the distinct 396 + 596 = 992 CFM allocation scenario verifies the 992 CFM equipment case only. Do not change a test expectation or catalog value absent source evidence.

---

## P5 — Unified Project CAD Export

### Implemented production workflow

The production desktop workflow is implemented through
`integration.project_cad_export_service.ProjectCadExportService` and
`main.App.export_unified_project_cad()`. Users can invoke it from the File
menu or the Selection Cart. It is distinct from Room DXF and Cart schedule
exports, and it builds one project-coordinate DXF from a typed snapshot rather
than concatenating room files.

The workflow composes canonical project rooms, P2 relationships, confirmed
equipment selections, project components, P4 state, dependency fingerprints,
verified CAD drawing contexts, and explicitly verified room-layout placements.
It validates readiness before writing, reports unavailable objects and
findings, blocks structurally invalid exports, and requires confirmation before
a partial export.

### Verified scope and constraints

- Canonical room boundaries and holes are exported from the project room
  service, with metre coordinates and deterministic project layers.
- Equipment and terminal locations are emitted as point entities only when
  persisted placement evidence is explicitly verified against the current
  canonical room geometry revision. Verified rotation is metadata only; absent
  rotation is not defaulted.
- CAD entities require resolved relationship identity, current drawing/session
  revision and matching content fingerprint, supported geometry, and verified
  unit conversion.
- P4 network topology, segment lengths, and calculated airflow are engineering
  data, not spatial route geometry. A duct route is emitted only from a matching
  verified CAD spatial-route reference. No polyline is inferred from topology.
- Missing, stale, ambiguous, or unsupported objects are reported as unavailable;
  they are not silently fabricated. The UI blocks invalid exports and asks for
  explicit confirmation before a partial export.
- Existing Room DXF and Cart schedule exports remain separate.
- The export is a coordination/project-coordinate artifact, not a fabrication,
  construction, or engineering approval.

### Verification already present

The repository includes focused P5 suites for snapshot validation, geometry
generation, DXF writing, service integration, source evidence, UI entry points,
and save/reopen round-trip behavior. The UI tests exercise the actual
`main.App.export_unified_project_cad()` path, including blocked readiness,
partial-export confirmation/cancellation, overwrite protection, and successful
DXF creation from verified persisted sources. The P5 implementation document
records 99 passing tests for its focused suite at the time of that verification;
rerun the full current-main CI before release.

### Remaining acceptance

1. Run the full CI suite on the current integration head.
2. Perform manual DXF inspection in the target CAD application using a real
   multi-room project; verify units, coordinates, holes, XDATA provenance,
   omitted objects, and route geometry.
3. Run the workflow interactively on Fedora and Windows at 100%, 125%, and
   150% display scaling, including blocked and partial-readiness dialogs.
4. Keep P5.3 verified symbols/footprints deferred until verified placement,
   rotation, and footprint sources are available.


---

## P6 — End-to-End Engineering Validation & Release Acceptance

### Objective
Prove the complete application workflow using a reproducible multi-domain project, including process restart and report parity. Unit tests and isolated subsystem tests are necessary but are not sufficient.

### Composite acceptance scenario
Build one reproducible project containing:
- HAP source/report and explicit room mapping.
- At least two canonical rooms.
- Confirmed equipment selection and explicit per-room airflow allocation.
- Indoor Unit identity and project-level Outdoor Unit identity/relationships.
- Supply diffuser and return-grille placements.
- Supply and return duct networks with explicit topology.
- CAD drawing import, explicit room/terminal/segment mappings, and geometry signatures.
- P2 relationship registry and diagnostics.
- Room-level engineering and diffuser/duct results with provenance/fingerprints.
- Unified project report and project-level DXF export.

### Required execution
1. Create/import the project using the supported UI workflow.
2. Confirm room and equipment mappings explicitly.
3. Run validation and calculations in dependency order.
4. Save the project.
5. Close the application process completely.
6. Launch a new process and reopen the same project.
7. Re-run validation and required calculations.
8. Export PDF/XLSX reports and project DXF.
9. Compare identities, allocations, relationship statuses/history, geometry revisions, result fingerprints, engineering values, and report values before/after reopen.
10. Execute negative controls: invalid HAP mapping, missing/changed CAD entity, wrong-system room, stale geometry, malformed relationship payload, invalid network topology, and missing equipment allocation. Each must block the appropriate operation with a clear diagnostic and must not silently produce a zero or PASS result.

### Existing runtime verification register — required gaps
The current `docs/RUNTIME_INTEGRATION_VERIFICATION.md` identifies:
- **RT-01:** equipment airflow → diffuser selection uses catalog capacity and HAP demand as distinct source quantities; reject the 992 CFM operating point for the 995 CFM HAP demand and do not claim a matching 995 CFM catalog row without verified source data.
- **RT-02:** shared supply network scenario is PASS for its recorded scope.
- **RT-03:** return network save/reopen scenario is PASS for its recorded scope.
- **RT-04:** fitting dynamic-loss save/reopen scenario is PASS for its recorded scope.
- **RT-05:** critical-path UI negative-control diagnostic is missing; status PARTIAL.
- **RT-06:** modeled fan-pressure dependency is PASS for its recorded scope; it is not manufacturer-authoritative FESP selection.
- **RT-07:** CAD base flow is PARTIAL; changed/deleted/reidentified assignments still need full UI re-import → calculation → persistence → report assertions.
- **RT-08:** full composite save/reopen is PARTIAL; one project containing selected equipment, two-room allocation, return network, diffuser results, duct, CAD, and all report domains is still required.

P6 must update this register with new evidence and exact commit/environment/fixture details. Do not promote PARTIAL to PASS unless every stated part of that scenario has been exercised.

### P6 acceptance
- Composite scenario passes across a real process restart.
- All negative controls block unsafe downstream use.
- PDF/XLSX/report values and DXF output match the reopened validated project.
- Full test suite, Ruff, compilation, package build, and diff checks pass in the declared environment.
- Manual GUI smoke test is recorded on the supported desktop environment.
- Runtime evidence register is updated with PASS/PARTIAL/FAIL/BLOCKED and linked evidence.
- No unsupported engineering compliance claim is made (e.g., SMACNA, ADPI, commissioning, or manufacturer FESP where not actually verified).

---

## 5. Final integration, merge, and release gate

Only after P2, P3, P4, P5, and P6 are accepted:

1. Freeze feature work and publish a final implementation checkpoint.
2. Fetch `origin` and verify the feature branch is clean and exactly synchronized with its remote.
3. Review the complete feature-vs-main diff, including migrations, dependency changes, packaging, CI, documentation, and generated/database artifacts.
4. Run the full regression suite and runtime acceptance against the exact final feature SHA.
5. Prepare a single final integration PR from `feature/unified-hvac-project` into `main`.
6. Review the PR for accidental deletion, duplicate state, schema compatibility, test weakening, unrelated formatting, and undocumented behavior changes.
7. Merge only after explicit approval and green required checks.
8. Verify the resulting `main` SHA and run a post-merge smoke/regression check.
9. Tag/release only after the runtime evidence register supports the release claim.

No phase agent may merge into `main` as part of an implementation slice. The intended policy is one controlled final integration after the complete roadmap is accepted.

---

## 6. Global engineering rules for every future phase

- Preserve one source of truth per domain. Reuse `ProjectRoomService`, project components, CAD mapping, `DuctNetwork`, existing persistence, and existing selection workflows.
- Never create duplicate room registries, equipment carts, network solvers, or parallel persistence containers.
- Use canonical IDs for relationships; names and labels are display values only.
- Never infer engineering connectivity from proximity, visual touching, list position, filenames, or display-name equality.
- CAD handles are source-scoped references, not canonical project identities.
- Keep relationship validation read-only. Repairs and mapping changes require explicit user actions and provenance.
- Preserve project-load rollback and atomic save behavior.
- Keep legacy projects readable; do not fabricate missing relationships during migration.
- Preserve supply/return distinction and explicit units.
- Stale upstream inputs must invalidate affected downstream results and exports.
- Avoid broad edits to `main.py` and unrelated formatting. Prefer focused domain services/adapters and tests.
- Do not weaken/delete tests, add unjustified skips/xfails, or claim tests that were not actually run.
- Keep engineering limitations explicit; a software calculation result is not automatically construction, commissioning, ADPI, or manufacturer approval.

## 7. Git and Manus execution protocol

For every slice:
1. Inspect `git status --short --branch`, current branch, HEAD, tracking branch, untracked files, and full diff before editing.
2. Fetch origin and verify the expected branch/starting SHA.
3. Work only on `feature/unified-hvac-project`.
4. Implement one slice at a time with focused tests.
5. Run focused tests, relevant regression tests, then full tests when the slice requires it.
6. Run Ruff check/format, compilation, `git diff --check`, and package checks when relevant.
7. Commit the implementation separately from its documentation checkpoint when practical.
8. Push normally; fetch again; verify local HEAD equals `origin/feature/unified-hvac-project` and `git ls-remote` SHA.
9. Record exact SHAs, tests, commands, limitations, and next action in the checkpoint document.
10. On credit interruption, stop safely, preserve all changes, and publish a WIP checkpoint only after confirming it contains no secrets or broken partial state. Never reset, clean, force-push, or overwrite unknown changes.

---

## 8. Current next-action list

1. Add and run P2-specific two-process CAD relationship persistence/revalidation coverage; publish the evidence and update P2 acceptance status.
2. Continue P3.2 gap closure without rebuilding P3.1.
3. Proceed sequentially through P4, P5, and P6.
4. Perform one final feature-to-main integration review and merge only after acceptance.

**Current status:** P1 is published; P2 Slices 1.3, 1.4, 2, 3, 4, 5, and 6 implementation work is published on the feature branch. P2 formal acceptance remains open only for P2-specific process-restart evidence. P3–P5 have implementation work on the feature branch; P4–P6 acceptance is governed by their own roadmap criteria and is not implied by this P2 status.
