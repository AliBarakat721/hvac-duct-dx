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
- Route-length-based P4 recalculation/validation and provisional critical-path analysis using generated centerline lengths and explicitly supplied original sizing options. Existing width/height are preserved; this operation does not reselect duct dimensions and is not final duct sizing.
- A read-only Qt plan preview for centerlines, width envelopes, and the preliminary fitting schedule.
- An ASHRAE fitting review dialog for the source-pinned CR3-1 no-turning-vane rectangular 90° elbow rule. It requires project air density, per-fitting measured centerline radius, and explicit confirmation that radius comes from the actual fitting detail; the resolver calculates RR from measured radius and routed inlet width.
- A resolver-aware preview showing topology status separately from ASHRAE status, source key, K, local pressure loss, and the reason a fitting remains unresolved. The fitting-schedule CSV carries the same resolution evidence.
- A network-scoped **Apply fitting losses to P4** action. It is enabled only when every fitting in the selected network has a resolved input; it recalculates through the canonical P4 application service. Applying results invalidates the route package so a fresh snapshot/routing cycle is required before further use.
- CAD page integration: the live App snapshot provider rebuilds a detached P6 snapshot from canonical rooms, relationships, selected equipment/cart, P4 state, dependencies, current CAD drawing, and verified placements. The CAD page exposes Generate Routes, preview, DXF export, and fitting-schedule CSV export. Derived route packages are invalidated whenever canonical project/CAD mapping inputs change, preventing stale export. For the active CAD-built P4 network, the provider converts the user's explicit source/sink and terminal mapping coordinates from the selected target units into metre-based verified placements, and requires uniquely resolved indoor-unit and terminal relationships.
- Topology-derived preliminary fitting schedule entries for orthogonal elbows, tees, and rectangular size transitions.
- Bounded global branch-order backtracking within each P4 network: if a later branch cannot be routed, accepted branch reservations are released and alternative branch orders are explored deterministically. The default budget is 1,000 routing states (each attempted branch route consumes one state); exhaustion and no-solution outcomes are explicit diagnostics, and partial route sets are not accepted.
- A DXF writer round-trip test is included for the generated centerline and width-envelope package; the preliminary fitting inventory is separately exportable as CSV.

## Spatial anchor and topology rules

`route_project_snapshot` uses only current, explicit source equipment and terminal placements. A source is linked through resolved `ROOM_INDOOR_UNIT` relationships. Supply terminals require diffuser identities; return terminals require return-grille identities. Both `ROOM_TERMINAL` and `TERMINAL_NETWORK` relationships must match the P4 network and node exactly.

Missing junction coordinates are generated as deterministic coordinate-median waypoints from their reachable terminal subtree. These are design waypoints, not surveyed or verified CAD placements. This is a heuristic for the fixed P4 topology; it is not a global Steiner-tree optimizer. Projects requiring exact trunk placement should provide explicit junction coordinates.

## CAD output and fitting schedule

Before producing CAD geometry, `build_routed_cad_package` validates each route against P4: exact segment inventory and network type, unique node/segment IDs, positive matching width, finite orthogonal non-degenerate centerline, stored length and bend-count consistency, and coincident endpoints for all segments sharing a P4 node. Any mismatch blocks package generation.\n\n`build_routed_cad_package` returns:
- supply/return centerline polylines;
- closed duct-width envelopes generated from the routed centerlines;
- a traceable preliminary fitting schedule for each orthogonal route bend, each three-port junction, and each dimension change.

The fitting schedule does not fabricate or select fittings or manufacturer products. The only reviewed automatic selection currently exposed in the application is ASHRAE CR3-1 for a rectangular 90° elbow without turning vanes; its physical radius is manually confirmed per fitting. Tee, transition, reducer, damper, and other families remain unresolved until separate reviewed geometry/input contracts exist. Four-or-more-port junctions are explicitly marked unsupported for automatic fitting selection.

`route_obstacles_from_snapshot` only treats entities on exact caller-approved layers as obstacles. It accepts closed straight-edged polylines with verified drawing scale. It does not infer wall/beam/fire/access meaning from arbitrary layer names. Exactly one aligned drawing is currently supported; multiple drawing coordinate frames are rejected until explicit registration transforms exist. The caller must classify obstacle layers and provide complete architectural, structural, and MEP obstacle coverage.

The existing `write_project_cad_dxf` writer serializes the package in metres and preserves source traceability in XDATA. Width outlines are plan-view envelopes only; they do not encode duct height, elevation, insulation, access clearances, vertical risers, or fabrication seams.

## Explicitly not claimed as complete P6

- Automatic discovery/classification of every architectural, structural, fire, access, ceiling, and MEP obstacle.
- Deterministic trunk-first reservation-aware routing constrains each branch by all previously accepted duct envelopes. Within each individual P4 network, bounded backtracking reorders branches and recomputes their reservations when a later branch fails. Previously routed P4 networks also reserve their envelopes for subsequent networks; only the segment incident to the same uniquely resolved indoor-unit anchor receives a bounded local connection opening. This is not a joint optimizer across Supply/Return networks or systems, does not backtrack the designated trunk, and does not enumerate multiple alternative paths for a fixed segment and reservation state; unresolved cross-network conflicts remain diagnostics and block completion.
- Fabrication geometry, manufacturer product selection, damper placement, and automatic coefficient selection for unsupported families. The limited CR3-1 elbow workflow does not generalize to other fittings.
- Complete fitting-loss pressure budgeting across a network containing any unresolved fitting. P4 application is intentionally blocked until the selected network's entire fitting schedule is resolved.
- Full critical-path / fan-static acceptance after generated fitting coefficients, terminal pressure losses, and fan boundary conditions are verified. Route-dependent section sizing and provisional path analysis are available, but the pressure budget is explicitly incomplete.
- Vertical routing, elevations, risers, ceiling-space coordination, and 3D model output.
- Graphical drag handles, multi-route approval workflow, and automatic rerouting remain unavailable; manual waypoint edits are accepted only after endpoint, orthogonality, obstacle, and duct-width validation.

These limitations must remain visible in UI and reports. A centerline or width envelope is not a fabrication-ready HVAC design.

## Verification plan

```bash
QT_QPA_PLATFORM=offscreen pytest -q tests/test_spatial_duct_router.py tests/test_project_spatial_routing_adapter.py tests/test_project_snapshot_spatial_routing.py tests/test_project_cad_routing_export.py tests/test_routed_cad_package.py tests/test_routed_network_engineering.py tests/test_routed_duct_qt_preview.py tests/test_p6_spatial_ui_integration.py tests/test_project_cad_mapping_placements.py tests/test_routed_route_editing.py
ruff check duct_design/routing duct_design/cad/qt_page.py integration/project_cad_export.py integration/project_cad_mapping_placements.py integration/project_cad_routing_export.py main.py ui_shell.py tests/test_spatial_duct_router.py tests/test_project_spatial_routing_adapter.py tests/test_project_snapshot_spatial_routing.py tests/test_project_cad_routing_export.py tests/test_routed_cad_package.py tests/test_routed_network_engineering.py tests/test_routed_duct_qt_preview.py tests/test_p6_spatial_ui_integration.py tests/test_project_cad_mapping_placements.py tests/test_routed_route_editing.py
```

Final CI verification is pending for the frozen implementation head. The package-level validation regressions cover width mismatch, stale length metadata, disconnected shared-node endpoints, and non-orthogonal geometry.
