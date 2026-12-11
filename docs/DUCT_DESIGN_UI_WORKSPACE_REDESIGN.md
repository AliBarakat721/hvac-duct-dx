# Duct Design UI Workspace Redesign

**Status:** Gate 2 implementation in progress; complete Supply/Return calculation core added, P4/UI integration and verification pending  
**Base:** `main` at `7354433b7e91cf9b651891fcacf1b4bb536bc4b5`  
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

It displays the stored network identity/type/system, nodes, segments, terminal records, canonical terminal mappings, mapped room IDs, explicit return-air records (including unmapped records as BLOCKED), input/result fingerprints, dependency status, critical-path evidence, ESP verification evidence, fitting-loss/catalog provenance, and stale CAD relationships requiring review.

The topology view is read-only, but the workspace includes **Confirm Selected CAD Mapping**, **Recalculate Selected Network**, and a guarded **Edit Selected Return Airflow** action for an explicitly mapped grille. CAD relationship confirmation uses the registry transition contract, records the user and reason, runs project-integrity diagnostics, and refuses confirmation when the source entity is missing from the current drawing revision. A separate removal action can retire a stale missing-source ROOM_TERMINAL link only after explicit user confirmation; it also removes its dependent terminal-to-network link when appropriate, and marks the affected network STALE so no prior result remains authoritative. When a changed CAD mapping makes immediate calculation fail, the application stages the new typed network and stale relationship registry as a BLOCKED review state while rolling back mutable calculation context; after mapping review, the user can recalculate the staged network. Saved-network recalculation reconstructs the current P4 allocations, diffuser results, return records and all networks, then calls the existing integrated network engine transactionally; failed recalculation restores the context and does not publish a partial P4 state. The validated service updates both the `ReturnAirTerminalRecord` and the corresponding typed `DuctTerminal`, updates a previously matching explicit source total from the terminal sum, increments the record revision, validates the network, and marks the saved result STALE. The editor requires every terminal in that RETURN network to have one explicit matching P4 return record. The system-level return airflow control is applied only when exactly one return record exists; it is never divided among multiple return grilles. For multi-grille networks, the Project Networks tab permits one mapped grille to be edited at a time, only when every network terminal has one explicit P4 return record. A missing P4 calculation snapshot or mapping is displayed as BLOCKED; stale results remain STALE.

### Canonical topology replacement

A changed CAD network that reuses an existing canonical network ID is no longer silently overwritten. The application asks for explicit replacement approval, preserves the existing network when declined, and rejects replacement across system ownership or between SUPPLY and RETURN types. Approved replacement is still subject to the full relationship and P4 engineering validation. If any terminal mapping no longer matches, no calculation result is accepted: the changed topology is staged with STALE/BLOCKED status and stale relationships for explicit review, while the previous calculation is never represented as current for the changed topology.

### Network topology presentation

The Project Networks tree now derives a directed path from each network source node to every terminal and renders the branch segments in order, alongside the raw nodes, segments, terminal records, and canonical room mappings. A disconnected or multiply connected terminal path is labeled BLOCKED/AMBIGUOUS instead of being presented as a valid branch. This is a topology view only; it does not synthesize missing branches or change the network model.

### Explicit return-grille mapping

Unmapped or partially mapped return-grille records are surfaced separately from calculated networks. The UI offers only RETURN networks owned by the same system and terminals whose canonical room ID exactly matches the grille record; already-used terminals are excluded. The application handler revalidates network type, ownership, room identity, airflow equality, duplicate use, and project relationships before publishing the mapping. Mapping invalidates the RETURN network and its downstream pressure result. No airflow balancing or terminal assignment is synthesized.

### Pressure and ESP disclosure

The current `DuctNetworkResult` contract explicitly reports `network_pressure_status = NOT_CALCULATED` and `network_total_pressure_inwg = None`. The UI must not infer a total network pressure from the presence of a critical-path record. It shows critical-path and ESP evidence only when those snapshots exist. Missing fan-boundary/terminal pressure evidence is not a zero loss and is not an ESP pass. Return-network critical-pressure analysis remains unverified unless the stored engine result explicitly supplies it.

### Fitting evidence

Where P4 snapshots contain fitting results, the view resolves the coefficient ID against the imported fitting catalog and exposes catalog validity, raw/parsed K, workbook/sheet/row/SHA-256, calculation status, pressure loss, reference-velocity basis/value, coefficient source/reference, source document/page, applicability status/reasons, uncertainty status, and close-coupling status. Catalog validity is kept separate from applicability; missing catalog or source data is not promoted to verified.

### Fitting input authoring

The Project Networks workspace includes **Edit Fitting Inputs** for a saved canonical network. The editor searches and evaluates the locally installed ASHRAE Duct Fitting Database, then requires explicit selection of the network segment, coefficient output, engineering fitting type, reference-velocity basis, and the geometry required by that basis, plus confirmation that the source-equation inputs and network geometry describe the same fitting configuration. Fitting air density is taken from the system Fan Boundary and is displayed read-only; users cannot enter a conflicting density through the connected editor. The engineering orchestrator independently rejects density mismatches in both single-network and complete-system calculations, including P4 recalculation paths. Changing the system Fan Boundary synchronizes the saved fitting density in every network snapshot and marks all dependent results STALE. Current P4 persistence validation requires explicit, matching density values and complete Supply + Return network coverage. Source inputs use the database's imperial units and show their source units. Optional viscosity, location, geometry descriptors, and uncertainty fields are captured when supplied. The current calculated segment airflow is carried into the input snapshot when available and is re-derived by the P4 orchestrator during every calculation.

Typed fittings are not allowed on a segment that still has non-zero legacy aggregate `fitting_k`; this prevents double counting. Saving the editor result invokes the existing transactional P4 recalculation path, which persists the typed `FittingInput` records, coefficient provenance, ASHRAE source version, evaluated source inputs/outputs, and their units in `provenance.calculation_inputs.fittings`. The ASHRAE bridge marks catalog coefficients `CATALOG_REFERENCE` and `PROVISIONAL`; selecting or evaluating a coefficient does not certify its applicability or engineering suitability. If the local ASHRAE database is unavailable, the editor reports the installation requirement rather than fabricating a coefficient.
The current authoring dialog adds ASHRAE database fittings; it does not yet provide a separate manual/manufacturer coefficient authoring form. Existing typed fitting records remain visible and removable.

## Recalculation reproducibility and transactional behavior

Each new P4 network result now persists the exact `DuctDesignOptions`, typed fitting inputs, and `FanBoundaryInput` under `result_snapshot.provenance.calculation_inputs`. Recalculation reconstructs the enum-backed fitting models and uses those saved inputs unless an explicit replacement is supplied. Older snapshots without this record fail closed instead of silently substituting default sizing criteria or dropping fitting losses.

The application context carries only CAD drawings whose current source fingerprint still matches the imported revision. CAD integration and saved-network recalculation pass those contexts into the existing relationship validator. Failed calculations restore the prior project dependency graph, relationship registry, and canonical room dependency snapshot; no partially updated P4 result is published.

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

## Gate 2 — Supply + Return implementation

The Gate 2 branch adds `EngineeringOrchestrator.calculate_system` as a system-level calculation entry point. It accepts one or more canonical SUPPLY and RETURN networks, sizes and analyzes each network using the existing engineering engines, then builds one `FanSystemType.COMPLETE` pressure budget from the governing critical path of every network. Component IDs are namespaced by network so identical local segment/terminal IDs cannot collide when networks are combined.

The complete-circuit calculation:
- requires at least one SUPPLY and one RETURN network;
- sums parallel network airflow separately for each side and checks both sides against the fan design airflow;
- accepts typed, side-specific filter/coil/damper/equipment pressure contributions with explicit loss, unit, airflow, source, and INTERNAL/EXTERNAL classification; these are included once in their side budget and airflow-mismatched components block the result;
- selects the governing critical pressure path per side through the existing fan engine;
- keeps terminal pressure requirements explicit; missing terminal pressure prevents a complete pressure budget;
- retains the existing non-authoritative FESP disclosure;
- exposes `verify_complete_system_esp` to compare complete-circuit external static pressure with an airflow-matched, provenance-verified equipment ESP operating point;
- preserves provisional/unverified fitting and legacy aggregate `ΣK` evidence as PRELIMINARY rather than promoting it to verified.

Fan boundary velocity handling now distinguishes missing values from invalid values. Missing inlet/outlet velocity is reported as incomplete evidence: component loss and eligible external-static screening may remain visible, but fan total pressure is not calculated. Negative or non-finite velocities remain blocking input errors. No default velocity is synthesized.

Focused regressions are added in `tests/test_gate2_supply_return_system.py` and `tests/test_fan_static_pressure.py`.

**P4 system integration added in this branch:** `recalculate_p4_system` reconstructs saved inputs for every network in one system, validates/enriches each network through the canonical P4 integration path, then calls `EngineeringOrchestrator.calculate_system` for the combined Supply + Return result. Network snapshots and a system-level snapshot (including the exact Fan Boundary, options, fittings, combined result, and ESP verification) are published together only after the complete operation succeeds. A failed network produces a staged fail-closed state that marks every network and the prior system result STALE; the UI publishes that stale state rather than leaving a mixed CURRENT/STALE system. Individual network recalculation also invalidates any prior combined system result. `system_results` is validated and preserved through project save/restore. The Project Networks recalculation action now recalculates the whole containing fan system. **Still not complete:** dedicated fan-boundary editing UI, full multi-room Return mapping/airflow verification, broader Save/Close/Reopen/Recalculate and real-project acceptance, and installed Fedora GUI smoke testing remain required before Gate 2 acceptance.

## Remaining work before this redesign can be considered complete

1. Define validated P4 network topology creation/replacement commands using the existing typed model and application service; topology replacement remains blocked when a same-ID network differs from its persisted revision.
2. Complete UI capture and relationship editing for unmapped return grilles; add explicit per-room return airflow records and terminal mapping for multi-room systems.
3. Verify Supply and Return pressure/ESP boundaries separately; do not claim Return pressure verification where unsupported.
4. Verify the fitting authoring workflow against the installed ASHRAE source database, including missing inputs, ambiguous outputs, unsupported tables, geometry validation, provisional applicability, and no-double-counting behavior.
5. Wire and verify dependency invalidation for equipment confirmation, HAP source changes, canonical room geometry, diffuser placement, return airflow, CAD mapping changes, and network topology; verify current/stale/blocked transitions, report gates, and project save/open round trips.
6. Run the full automated suite, Ruff, compile checks, DB/package validation, installed-wheel GUI smoke tests, and focused P4 integration/persistence tests after all implementation changes are written.
7. Perform the Fedora local smoke test and final UI review.

No end-to-end readiness or merge-readiness claim is made by this document.
