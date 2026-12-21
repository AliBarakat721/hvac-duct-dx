# Fedora End-to-End Project Workflow Acceptance

**Target branch:** `engineering/roadmap-execution-20261221`  
**Purpose:** Define the real desktop workflow that must pass before the HAP/CAD-to-duct-design integration can be called complete.

This document is an acceptance contract, not evidence that the workflow has already passed. The current repository contains individual CAD, HAP, room-registry, equipment, diffuser, duct-network, and spatial-routing capabilities. They must be proven together against a real project before release.

## 1. Target user workflow

1. Create a new project and select its project/system context.
2. Import a real DXF drawing (native DWG parsing is not claimed). Confirm drawing units and scale.
3. Review CAD layers and explicitly classify room boundaries, walls/obstacles, and terminal/duct-relevant entities. Resolve unsupported or ambiguous geometry.
4. Extract CAD rooms and accept them into the canonical Project Room Registry. Preserve drawing/session/revision/handle provenance.
5. Import a real Carrier HAP report. Review extraction diagnostics and the room/system schedule.
6. Explicitly map each HAP room to the intended canonical CAD room. Resolve duplicate names and ambiguous matches manually; never match by room name alone.
7. Review room engineering inputs and approve only rooms whose required source fields and geometry are valid. Missing values remain missing.
8. Select the correct system and review equipment candidates. Confirm an equipment model only when its source-backed operating point meets the HAP demand and all required catalog/ESP evidence is acceptable.
9. Explicitly allocate equipment airflow to each served canonical room. HAP airflow is a demand/proposal, not an automatically accepted allocation. The user must review and confirm the allocation.
10. Select supply diffusers for each approved room using its confirmed allocation and valid room geometry/ceiling inputs. Review catalog evidence, airflow, pressure, throw/NC limitations, and warnings. Unapproved catalog records must remain unavailable for automatic selection.
11. Create or import the supply duct network and map each diffuser terminal to the correct canonical room, network, and node. Build return-air terminals/networks independently; do not assume return equals supply.
12. Run network validation, sizing, pressure analysis, and the applicable fitting/fan-budget workflow. Missing topology, fitting data, fan boundary inputs, or manufacturer evidence must block or downgrade the result.
13. Generate the automatic spatial duct route from the current project snapshot and approved obstacles. Iterate route-dependent duct sizing and clearance checks until converged.
14. Review the 2D route, duct dimensions, obstacles/clearances, fitting inventory, engineering warnings, and route status. Export a DXF only from the current accepted snapshot.
15. Save the project, close the application, reopen it, and verify that source mappings, room approvals, equipment selection, allocations, diffuser selections, networks, fingerprints, and current route inputs restore consistently. Recalculate where derived route state is intentionally invalidated.

## 2. Required test evidence

Record the following for each run:

- Fedora release, Python version, application commit SHA, and installation method.
- CAD filename, format, declared units, scale, and drawing revision/hash.
- HAP filename, report type/version if known, and source hash.
- Number of CAD rooms, HAP rooms, confirmed mappings, and unresolved mappings.
- Selected system, equipment model/catalog revision, required HAP airflow, equipment operating airflow, and provenance/approval status.
- Per-room airflow allocation and its source/approval.
- Per-room diffuser model, quantity, airflow, pressure/NC/throw evidence status, and warnings.
- Supply and return network IDs, terminal counts, validation state, and calculated flows.
- Route completion status, iteration count, unresolved obstacles, clearance findings, and sizing results.
- Save/reopen outcome and whether each persisted item is current, stale, blocked, or missing.
- DXF output path and a visual review screenshot.

Use `PASS`, `FAIL`, `BLOCKED`, `PARTIAL`, or `NOT VERIFIED`. A test passes only for the exact scope exercised. Screenshots alone do not replace calculation values and logs.

## 3. Negative controls that must be tested

- A HAP room with no unambiguous CAD match cannot be silently linked.
- Duplicate room names/source identities must be flagged for review.
- Missing HAP airflow or capacity cannot be replaced by a system total or guessed value.
- An equipment operating point below the required HAP demand must be rejected.
- An unapproved or unverified diffuser operating point cannot be selected automatically.
- A diffuser with missing required ceiling height/geometry inputs must not receive fabricated placement inputs.
- A terminal with no canonical room/network/node mapping must block network integration.
- Supply and return networks must remain independent; a missing return side must not be treated as zero-loss or copied from supply.
- Invalid/disconnected topology, unresolved fitting evidence, or incomplete fan boundary data must not be reported as a complete pressure budget.
- A changed CAD/HAP source, room geometry, allocation, equipment selection, or diffuser selection must invalidate dependent calculations and prevent stale export.
- An obstacle intersecting a proposed duct route must be detected; route failure must not be presented as a successful design.
- A project reopened with stale/missing route-derived state must require regeneration/revalidation before export.

## 4. Engineering status and export boundary

Automatic routing is a preliminary plan-view design aid. A converged route is not, by itself, a construction/fabrication approval. The application must continue to label preliminary outputs and expose unresolved engineering checks. This workflow does not claim native DWG parsing, complete ADPI/acoustic certification, SMACNA construction compliance, authoritative manufacturer FESP, or fabrication-ready fittings unless separately verified and approved.

Do not manufacture catalog values, airflow, pressure losses, fitting coefficients, dimensions, clearances, or room mappings to make the demonstration pass. Preserve `BLOCKED` / `REVIEW_REQUIRED` states when evidence is absent.

## 5. Completion gate

The end-to-end workflow is not complete until:

- the entire sequence above is executable through the desktop UI using one real CAD drawing and one real HAP report;
- the same canonical room identities are used throughout room mapping, equipment allocation, diffuser placement, and duct terminals;
- automatic routing consumes the current validated project/network snapshot and approved obstacles;
- route sizing and clearance checks converge or fail visibly;
- negative controls pass;
- save/close/reopen/recalculate behavior is demonstrated;
- the test record and exact commit SHA are attached to the pull request; and
- all CI jobs pass on the supported Python versions.

A synthetic fixture suite is necessary for regression coverage, but it does not replace the real Fedora CAD + HAP acceptance run.
