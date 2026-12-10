# P6 Spatial Duct Routing — current implementation and acceptance boundary

## Implemented in the P6 routing branch

- Deterministic orthogonal 2D centerline routing in metres.
- Per-segment obstacle inflation by half duct width plus configured clearance.
- Verified source and terminal anchors from the immutable project export snapshot.
- Exact P4 relationship matching for indoor unit, room, terminal, network, and node identities.
- Explicit diagnostics for stale, missing, conflicting, or ambiguous spatial evidence.
- P4 width conversion from inches to metres without mutation of P4 engineering data.
- Inter-duct width-envelope collision diagnostics within each network and between separate supply/return networks. Shared-node overlap is permitted only in a bounded fitting zone; supply/return overlap at the same uniquely resolved indoor-unit anchor is permitted only inside a local equipment connection zone. Other cross-network overlap blocks a complete result.
- Explicit conversion of caller-approved closed CAD polylines into routing obstacles, using verified target-unit-to-metre scales and explicit six-value affine registration transforms for multiple drawings. Curved/bulged or invalid obstacle boundaries are rejected rather than approximated; node anchors must already be in the same registered project frame.
- DXF-ready centerline and duct-width envelope generation with traceable source references.
- Iterative route-dependent section sizing: downstream terminal demand and generated centerline lengths feed the existing P4 sizing engine; selected widths are then re-routed and clearance-checked until widths converge or the iteration limit is reached. The result remains provisional until fitting, terminal, and fan pressure inputs are verified.
- A read-only Qt plan preview for centerlines, width envelopes, and the preliminary fitting schedule. The CAD page now runs the iterative route-size-reroute workflow and carries selected dimensions into DXF geometry and fitting-schedule output.
- Provenance-backed terminal pressure-loss fields and confirmed equipment available-ESP extraction for provisional critical-path margin comparison. Aggregate per-segment fitting K evidence can be supplied through snapshot metadata under `fitting_loss_selections` as network ID → segment ID → `(K, source, reference)`; every segment must have a finite non-negative K and non-empty provenance. A pressure budget is complete only when fitting evidence, terminal losses, fan ESP, and the connected-network pressure path are all complete; fan static adequacy is checked separately.
- CAD page integration: the live App snapshot provider rebuilds a detached P6 snapshot from canonical rooms, relationships, selected equipment/cart, P4 state, dependencies, current CAD drawing, and verified placements. The CAD page exposes Generate Routes, preview, DXF export, and fitting-schedule CSV export. Derived route packages are invalidated whenever canonical project/CAD mapping inputs change, preventing stale export. For the active CAD-built P4 network, the provider converts the user's explicit source/sink and terminal mapping coordinates from the selected target units into metre-based verified placements, and requires uniquely resolved indoor-unit and terminal relationships.
- Topology-derived preliminary fitting schedule entries for orthogonal elbows, tees, and rectangular size transitions.
- A DXF writer round-trip test is included for the generated centerline and width-envelope package; the preliminary fitting inventory is separately exportable as CSV.

## Spatial anchor and topology rules

`route_project_snapshot` uses only current, explicit source equipment and terminal placements. A source is linked through resolved `ROOM_INDOOR_UNIT` relationships. Supply terminals require diffuser identities; return terminals require return-grille identities. Both `ROOM_TERMINAL` and `TERMINAL_NETWORK` relationships must match the P4 network and node exactly.

Missing junction coordinates are generated as deterministic coordinate-median waypoints from their reachable terminal subtree. These are design waypoints, not surveyed or verified CAD placements. This is a heuristic for the fixed P4 topology; it is not a global Steiner-tree optimizer. Projects requiring exact trunk placement should provide explicit junction coordinates.

## CAD output and fitting schedule

Before producing CAD geometry, `build_routed_cad_package` validates each route against P4: exact segment inventory and network type, unique node/segment IDs, positive matching width, finite orthogonal non-degenerate centerline, stored length and bend-count consistency, and coincident endpoints for all segments sharing a P4 node. Any mismatch blocks package generation.\n\n`build_routed_cad_package` returns:
- supply/return centerline polylines;
- closed duct-width envelopes generated from the routed centerlines;
- a traceable preliminary fitting schedule for each orthogonal route bend, each three-port junction, and each dimension change.

The fitting schedule does not fabricate or select elbows, tees, reducers, transitions, turning vanes, dampers, or manufacturer products. Fitting radii, transition lengths, branch angles, access requirements, and detailed fitting geometry still require engineering selection/verification. Pressure calculations accept only explicit aggregate per-segment fitting K selections with source/reference provenance; those coefficients are not inferred from the schematic schedule. Four-or-more-port junctions are explicitly marked unsupported for automatic fitting selection.

`route_obstacles_from_snapshot` only treats entities on exact caller-approved layers as obstacles. It accepts closed straight-edged polylines with verified drawing scale. It does not infer wall/beam/fire/access meaning from arbitrary layer names. Multiple drawings require exact transform coverage, with transforms supplied directly or in snapshot metadata under `cad_drawing_transforms`. Transforms map scaled metre coordinates into one common project frame; node anchors must already use that frame. The caller must classify obstacle layers and provide complete architectural, structural, and MEP obstacle coverage.

The existing `write_project_cad_dxf` writer serializes the package in metres and preserves source traceability in XDATA. Width outlines are plan-view envelopes only; they do not encode duct height, elevation, insulation, access clearances, vertical risers, or fabrication seams.

## Explicitly not claimed as complete P6

- Automatic discovery/classification of every architectural, structural, fire, access, ceiling, and MEP obstacle.
- Globally optimal multi-branch/trunk or Steiner-tree optimization. The current coordinated router prioritizes wider ducts and routes later ducts around earlier occupied envelopes; it is deterministic priority routing, not a global optimum. If a later branch cannot fit, it reports failure rather than displacing earlier routes.
- Fitting fabrication geometry, detailed fitting dimensions, damper placement, verified fitting coefficient selection, and fitting pressure-loss integration.
- Full critical-path / fan-static acceptance after generated fitting coefficients and verified fan available-static boundary conditions are supplied. Provenance-backed terminal losses and confirmed available ESP are consumed for provisional path comparison, but generated fitting losses are still unverified and the pressure budget remains explicitly incomplete.
- Vertical routing, elevations, risers, ceiling-space coordination, and 3D model output.
- Graphical drag handles, multi-route approval workflow, and automatic rerouting remain unavailable; manual waypoint edits are accepted only after endpoint, orthogonality, obstacle, and duct-width validation.

These limitations must remain visible in UI and reports. A centerline or width envelope is not a fabrication-ready HVAC design.

## Verification plan

```bash
QT_QPA_PLATFORM=offscreen pytest -q tests/test_spatial_duct_router.py tests/test_project_spatial_routing_adapter.py tests/test_project_snapshot_spatial_routing.py tests/test_project_cad_routing_export.py tests/test_routed_cad_package.py tests/test_routed_network_engineering.py tests/test_routed_duct_qt_preview.py tests/test_p6_spatial_ui_integration.py tests/test_project_cad_mapping_placements.py tests/test_project_cad_obstacle_registration.py tests/test_routed_route_editing.py
ruff check duct_design/routing duct_design/cad/qt_page.py integration/project_cad_export.py integration/project_cad_mapping_placements.py integration/project_cad_routing_export.py main.py ui_shell.py tests/test_spatial_duct_router.py tests/test_project_spatial_routing_adapter.py tests/test_project_snapshot_spatial_routing.py tests/test_project_cad_routing_export.py tests/test_routed_cad_package.py tests/test_routed_network_engineering.py tests/test_routed_duct_qt_preview.py tests/test_p6_spatial_ui_integration.py tests/test_project_cad_mapping_placements.py tests/test_project_cad_obstacle_registration.py tests/test_routed_route_editing.py
```

Final CI verification is pending for the frozen implementation head. Added regressions cover route-dependent dimension reselection and re-route convergence, coordinated duct-envelope avoidance, duplicate P4 identities, explicit multi-drawing affine registration, reselected dimensions in CAD schedules, provenance-gated fitting/terminal/fan pressure acceptance, and the existing package-level geometry validation cases.
