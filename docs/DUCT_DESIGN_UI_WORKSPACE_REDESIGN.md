# Duct Design UI Workspace Redesign

**Status:** Gate 2 refinement and Gate 3 integration in progress  
**Base:** `main` at `fbc22294a602415faf8fc0266e96656bc100db62`  
**Branch:** `feature/duct-design-ui-workspace`

## Workspace structure

The Duct Design page now separates three workflows:

1. **Project Networks** — read-only presentation of canonical P4 network records from `p4_state["networks"]`.
2. **Manual Network (Advanced)** — retained JSON/manual calculation workflow for explicit engineering review and backward compatibility. It is not the canonical project-network editor.
3. **Independent Sizing** — independent constant-flow segment sizing and target-friction screening.

## Canonical P4 project-network view

The Project Networks tab consumes a defensive copy of the persisted P4 state through `DuctDesignTab.set_project_network_state`. The main application synchronizes it:
- when the page is built;
- after a successful CAD-to-P4 network integration;
- after project open restores P4 state; and
- during project-open rollback.

It displays the stored network identity/type/system, nodes, segments, terminal records, canonical terminal mappings, mapped room IDs, input/result fingerprints, dependency status, critical-path evidence, ESP verification evidence, and stored fitting-loss provenance where present.

The view is intentionally **read-only** in this increment. It does not create a second `DuctNetwork` model and does not write back to `p4_state`. Network mutations must continue through the validated P4 application service and relationship registry. A missing P4 calculation snapshot is displayed as BLOCKED; stale results remain STALE.

### Pressure and ESP disclosure

The current `DuctNetworkResult` contract explicitly reports `network_pressure_status = NOT_CALCULATED` and `network_total_pressure_inwg = None`. The UI must not infer a total network pressure from the presence of a critical-path record. It shows critical-path and ESP evidence only when those snapshots exist. Missing fan-boundary/terminal pressure evidence is not a zero loss and is not an ESP pass. Return-network critical-pressure analysis remains unverified unless the stored engine result explicitly supplies it.

### Fitting evidence

Where P4 snapshots contain fitting results, the view exposes K, reference-velocity basis/value, coefficient source/reference, source document/page, applicability status/reasons, and close-coupling status. Missing source or applicability data is not promoted to verified.

## Roughness provenance

The Independent Sizing workspace retains custom roughness behavior and exact catalog material/condition selection. A provenance label now distinguishes:
- user-supplied custom roughness (no catalog source asserted);
- a catalog material with no selected condition; and
- a selected catalog record, including source, workbook, sheet/row, and source SHA-256.

The provenance label is informational and does not alter the calculation engine's roughness selection contract.

## Engineering behavior intentionally preserved

- `run_design` and target-friction search algorithms.
- `EngineeringWorkflowController` and `EngineeringOrchestrator`.
- Existing manual JSON input schema and report safeguards.
- Roughness catalog values and custom roughness behavior.
- Existing `to_project_data` / `restore_project_data` payload structure and fingerprint checks.
- P4 project state and relationship-registry ownership.

## Remaining work before this redesign can be considered complete

1. Define validated P4 network editing/creation commands using the existing typed model and application service; do not write directly from the widget.
2. Complete topology/terminal relationship editing with explicit room, terminal, and network mapping validation.
3. Verify Supply and Return pressure/ESP boundaries separately; do not claim Return pressure verification where unsupported.
4. Surface complete fitting coefficient provenance and applicability, including records that are provisional or unsupported.
5. Verify dependency invalidation, current/stale/blocked state transitions, report gates, and project save/open round trips.
6. Run the full automated suite, Ruff, compile checks, DB/package validation, installed-wheel GUI smoke tests, and focused P4 integration/persistence tests after all implementation changes are written.
7. Perform the Fedora local smoke test and final UI review.

No end-to-end readiness or merge-readiness claim is made by this document.
