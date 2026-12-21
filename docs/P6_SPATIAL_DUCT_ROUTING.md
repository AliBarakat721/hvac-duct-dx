# P6 Spatial Duct Routing — current implementation and acceptance boundary

## Implemented in the P6 routing branch

- Deterministic orthogonal 2D centerline routing in metres.
- Per-segment obstacle inflation by half duct width plus configured clearance.
- Verified source and terminal anchors from the immutable project export snapshot.
- Exact P4 relationship matching for indoor unit, room, terminal, network, and node identities.
- Explicit diagnostics for stale, missing, conflicting, or ambiguous spatial evidence.
- P4 width conversion from inches to metres without mutation of P4 engineering data.
- Inter-duct width-envelope collision diagnostics within each network and between separate supply/return networks. Shared-node overlap is permitted only in a bounded fitting zone; supply/return overlap at the same uniquely resolved indoor-unit anchor is permitted only inside a local equipment connection zone. Other cross-network overlap blocks a complete result.
- Explicit conversion of caller-approved closed CAD polylines into routing obstacles, using the drawing's verified target-unit-to-metre scale. Curved/bulged or invalid obstacle boundaries are rejected rather than approximated.
- DXF-ready centerline and duct-width envelope generation with traceable source references.
- Iterative route-dependent section sizing: downstream terminal demand and generated centerline lengths feed the P4 sizing engine; selected widths are re-routed through the global trunk-first coordinator and clearance-checked until dimensions converge or the iteration limit is reached. The CAD page carries selected width/height dimensions into the DXF envelope and preliminary fitting schedule.
- A read-only Qt plan preview for centerlines, width envelopes, and the preliminary fitting schedule.
- Provenance-backed terminal pressure-loss fields are promoted from P4 terminal records into typed snapshot fields and consumed for provisional critical-path comparison. Terminal loss provenance requires non-empty `source` and `reference`. Confirmed equipment available ESP is accepted only when its value matches a `VERIFIED_CATALOG_OPERATING_POINT` record with non-empty source, catalog ID/version, and catalog SHA-256. Legacy aggregate per-segment K metadata may be validated for shape/provenance, but it is deliberately excluded from the P6 route-dependent pressure calculation. It cannot establish typed per-fitting `ReferenceVelocity` or prove fitting inventory completeness. P6 therefore keeps fitting losses unresolved and pressure-budget/fan-static acceptance false; use the canonical P4 typed fitting workflow for reviewed `FittingInput` records.
- CAD page integration: the live App snapshot provider rebuilds a detached P6 snapshot from canonical rooms, relationships, selected equipment/cart, P4 state, dependencies, current CAD drawing, and verified placements. The CAD page exposes Generate Routes, preview, DXF export, and fitting-schedule CSV export. Derived route packages are invalidated whenever canonical project/CAD mapping inputs change, preventing stale export. For the active CAD-built P4 network, the provider converts the user's explicit source/sink and terminal mapping coordinates from the selected target units into metre-based verified placements, and requires uniquely resolved indoor-unit and terminal relationships.
- Topology-derived preliminary fitting schedule entries for orthogonal elbows, tees, and rectangular size transitions.
- A DXF writer round-trip test is included for the generated centerline and width-envelope package; the preliminary fitting inventory is separately exportable as CSV.

## Spatial anchor and topology rules

`route_project_snapshot` uses only current, explicit source equipment and terminal placements. A source is linked through resolved `ROOM_INDOOR_UNIT` relationships. Supply terminals require diffuser identities; return terminals require return-grille identities. Both `ROOM_TERMINAL` and `TERMINAL_NETWORK` relationships must match the P4 network and node exactly.

Missing junction coordinates are generated as deterministic coordinate-median waypoints from their reachable terminal subtree. These are design waypoints, not surveyed or verified CAD placements. This is a heuristic for the fixed P4 topology; it is not a global Steiner-tree optimizer. Projects requiring exact trunk placement should provide explicit junction coordinates.

## CAD output and fitting schedule

Before producing CAD geometry, `build_routed_cad_package` validates each route against P4: exact segment inventory and network type, unique node/segment IDs, positive selected width, finite orthogonal non-degenerate centerline, stored length and bend-count consistency, and coincident endpoints for all segments sharing a P4 node. Reselected dimensions are accepted only through explicit width/height overrides produced by the converged engineering workflow. Any mismatch blocks package generation.

`build_routed_cad_package` returns:
- supply/return centerline polylines;
- closed duct-width envelopes generated from the routed centerlines;
- a traceable preliminary fitting schedule for each orthogonal route bend, each three-port junction, and each dimension change.

The fitting schedule does not fabricate or select elbows, tees, reducers, transitions, turning vanes, dampers, or manufacturer products. Fitting radii, transition lengths, branch angles, access requirements, and detailed fitting geometry still require engineering selection/verification. P6 route-dependent pressure assessment does not consume aggregate segment K as a substitute for typed fitting evidence. Reviewed typed `FittingInput` records can be handed to the canonical P4 fitting workflow, which applies per-fitting losses with explicit reference-velocity semantics; this handoff does not make the P6 route pressure budget complete. Four-or-more-port junctions are explicitly marked unsupported for automatic fitting selection.

`route_obstacles_from_snapshot` only treats entities on exact caller-approved layers as obstacles. It accepts closed straight-edged polylines with verified drawing scale. It does not infer wall/beam/fire/access meaning from arbitrary layer names. Multiple drawings require exact transform coverage, with transforms supplied directly or in snapshot metadata under `cad_drawing_transforms`. Transforms map scaled metre coordinates into one common project frame; node anchors must already use that frame. The caller must classify obstacle layers and provide complete architectural, structural, and MEP obstacle coverage.

The existing `write_project_cad_dxf` writer serializes the package in metres and preserves source traceability in XDATA. Width outlines are plan-view envelopes only; they do not encode duct height, elevation, insulation, access clearances, vertical risers, or fabrication seams.

## Explicitly not claimed as complete P6

- Automatic discovery/classification of every architectural, structural, fire, access, ceiling, and MEP obstacle.
- Deterministic trunk-first reservation-aware routing constrains each branch by all previously accepted duct envelopes. Previously routed P4 networks also reserve their envelopes for subsequent networks; only the segment incident to the same uniquely resolved indoor-unit anchor receives a bounded local connection opening. Routing order is stable for a fixed P4 snapshot. This is sequential reservation routing, not a global joint optimizer with backtracking across every Supply/Return network or system; unresolved cross-network conflicts remain diagnostics and block completion.
- Fitting fabrication geometry, detailed fitting dimensions, damper placement, fitting coefficient selection, and fitting pressure-loss integration.
- Full system-level supply/return critical-path and fan-static acceptance remain outside this P6 increment. P6 route-dependent pressure assessment is intentionally incomplete: terminal-loss and available-ESP provenance may be surfaced for provisional comparison, but aggregate K metadata is not applied and cannot satisfy the typed fitting evidence gate. The canonical P4 typed fitting workflow is separate and does not establish a complete system boundary inventory.
- Vertical routing, elevations, risers, ceiling-space coordination, and 3D model output.
- Graphical drag handles and multi-route approval workflow remain unavailable. The router finds paths around supplied obstacles and reserves previously accepted duct envelopes for subsequent networks, but it does not backtrack to alter already accepted networks when a later network cannot be routed. Manual waypoint edits are accepted only after endpoint, orthogonality, obstacle, and duct-width validation; they do not trigger automatic route edits elsewhere.
- Native project save preserves the explicitly selected obstacle-layer classification. Generated P6 route packages are derived state and are invalidated on restore; they must be regenerated from a fresh project snapshot. Manual waypoint edits are not yet persisted and must be reapplied after regeneration. A reopened project must not be treated as retaining a current P6 route package.

These limitations must remain visible in UI and reports. A centerline or width envelope is not a fabrication-ready HVAC design.

## Verification plan

```bash
QT_QPA_PLATFORM=offscreen pytest -q tests/test_spatial_duct_router.py tests/test_project_spatial_routing_adapter.py tests/test_project_snapshot_spatial_routing.py tests/test_project_cad_routing_export.py tests/test_routed_cad_package.py tests/test_routed_network_engineering.py tests/test_routed_duct_qt_preview.py tests/test_p6_spatial_ui_integration.py tests/test_project_cad_mapping_placements.py tests/test_project_cad_obstacle_registration.py tests/test_p52_project_cad_export.py tests/test_routed_route_editing.py
ruff check duct_design/routing duct_design/cad/qt_page.py integration/project_cad_export.py integration/project_cad_mapping_placements.py integration/project_cad_routing_export.py main.py ui_shell.py tests/test_spatial_duct_router.py tests/test_project_spatial_routing_adapter.py tests/test_project_snapshot_spatial_routing.py tests/test_project_cad_routing_export.py tests/test_routed_cad_package.py tests/test_routed_network_engineering.py tests/test_routed_duct_qt_preview.py tests/test_p6_spatial_ui_integration.py tests/test_project_cad_mapping_placements.py tests/test_routed_route_editing.py tests/test_ui_fixes.py
```

Run the full GitHub Actions matrix on the exact final PR head before any merge. The package-level validation regressions cover width mismatch, stale length metadata, disconnected shared-node endpoints, and non-orthogonal geometry.


## Additional capabilities retained from current main

- An ASHRAE fitting review dialog for the source-pinned CR3-1 no-turning-vane rectangular 90° elbow rule. It requires project air density, per-fitting measured centerline radius, and explicit confirmation that radius comes from the actual fitting detail; the resolver calculates RR from measured radius and routed inlet width.
- A resolver-aware preview showing topology status separately from ASHRAE status, source key, K, local pressure loss, and the reason a fitting remains unresolved. The fitting-schedule CSV carries the same resolution evidence.
- A network-scoped **Apply fitting losses to P4** action. It is enabled only when every fitting in the selected network has a resolved input; it recalculates through the canonical P4 application service. Applying results invalidates the route package so a fresh snapshot/routing cycle is required before further use.
- Bounded global branch-order backtracking within each P4 network: if a later branch cannot be routed, accepted branch reservations are released and alternative branch orders are explored deterministically. The default budget is 1,000 routing states; exhaustion and no-solution outcomes are explicit diagnostics, and partial route sets are not accepted.

The tee schedule deliberately does not infer run/branch orientation from airflow magnitude. Tee dimensions remain unresolved until physical port roles are explicit. The limited CR3-1 elbow workflow does not generalize to tees, transitions, reducers, dampers, or other fitting families.
