# Duct Design UI Workspace Redesign

**Status:** Gate 2 implementation draft  
**Base:** `main` at `fbc22294a602415faf8fc0266e96656bc100db62`  
**Branch:** `feature/duct-design-ui-workspace`

## Goals

- Separate independent segment sizing from manually authored connected-network calculations.
- Make the scope of each workflow explicit so a screening calculation is not mistaken for a project-connected engineering result.
- Preserve existing calculation engines, roughness catalog behavior, target-friction mode, project serialization, and report safeguards.
- Prepare a clear boundary for the later P4 project-network integration without creating a parallel source of truth.

## Workspace structure

### Connected Network (Manual)

This tab currently hosts the existing JSON-driven manual network workflow. Its controls are explicitly labeled **Manual**. The Selection Cart action is labeled as a preview because it creates a review snapshot from a cart record and does not construct the authoritative multi-branch P4 project network.

The JSON editor remains available for backward compatibility. The calculation and export actions continue to use the existing controller, orchestrator, result model, and report exporter.

### Independent Sizing

This tab contains the independent segment table, sizing criteria, air properties, roughness selection, calculation action, and sizing results. Its scope notice explicitly states that independent sections are not a connected project network and that aggregate `ΣK` does not establish fitting-specific applicability.

## Engineering behavior intentionally unchanged

- `run_design` and target-friction search algorithms.
- `EngineeringWorkflowController` and `EngineeringOrchestrator`.
- Existing JSON input schema and default template.
- Roughness catalog values, material/condition selection, and custom roughness behavior.
- Current-result export gate and stale-result clearing.
- Existing `to_project_data` / `restore_project_data` payload structure and fingerprint checks.

## Explicitly out of scope for this UI gate

- Binding the page to canonical P4 `p4_state["networks"]` records.
- Editing or creating project `DuctNetwork` objects through the UI.
- Replacing Selection Cart preview with a multi-room/multi-branch network.
- Changing calculations, fitting K provenance, ESP verification, persistence schema, or report semantics.
- Claiming end-to-end project-network readiness.

These belong to Gate 3 and Gate 4 and must reuse `run_integrated_duct_network`, the P4 relationship registry, dependency invalidation, and persisted network snapshots.

## Acceptance checks

1. Both workspaces are visible as separate tabs below the page title.
2. Existing independent-sizing tests remain valid.
3. Existing manual-network calculation and report export behavior remains unchanged.
4. Cart preview is clearly identified as non-authoritative.
5. Roughness catalog and custom roughness behavior are unchanged.
6. No project persistence keys or engineering calculation formulas are changed.
7. Full Qt test suite and local Fedora smoke test pass before this gate is called complete.
