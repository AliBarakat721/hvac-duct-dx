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
- Route-dependent P4 section re-sizing and provisional critical-path analysis using generated centerline lengths and explicitly supplied original sizing options.
- A read-only Qt plan preview for centerlines, width envelopes, and the preliminary fitting schedule.
- CAD page integration: the live App snapshot provider rebuilds a detached P6 snapshot from canonical rooms, relationships, selected equipment/cart, P4 state, dependencies, current CAD drawing, and verified placements. The CAD page exposes Generate Routes, preview, DXF export, and fitting-schedule CSV export. Derived route packages are invalidated whenever canonical project/CAD mapping inputs change, preventing stale export. For the active CAD-built P4 network, the provider converts the user's explicit source/sink and terminal mapping coordinates from the selected target units into metre-based verified placements, and requires uniquely resolved indoor-unit and terminal relationships.
- Topology-derived preliminary fitting schedule entries for orthogonal elbows, tees, and rectangular size transitions.
- A DXF writer round-trip test is included for the generated centerline and width-envelope package; the preliminary fitting inventory is separately exportable as CSV.

## Spatial anchor and topology rules

`route_project_snapshot` uses only current, explicit source equipment and terminal placements. A source is linked through resolved `ROOM_INDOOR_UNIT` relationships. Supply terminals require diffuser identities; return terminals require return-grille identities. Both `ROOM_TERMINAL` and `TERMINAL_NETWORK` relationships must match the P4 network and node exactly.

Missing junction coordinates are generated as deterministic coordinate-median waypoints from their reachable terminal subtree. These are design waypoints, not surveyed or verified CAD placements. This is a heuristic for the fixed P4 topology; it is not a global Steiner-tree optimizer. Projects requiring exact trunk placement should provide explicit junction coordinates.

## CAD output and fitting schedule

`build_routed_cad_package` returns:
- supply/return centerline polylines;
- closed duct-width envelopes generated from the routed centerlines;
- a traceable preliminary fitting schedule for each orthogonal route bend, each three-port junction, and each dimension change.

The fitting schedule does not fabricate or select elbows, tees, reducers, transitions, turning vanes, dampers, or manufacturer products. Fitting radii, transition lengths, branch angles, access requirements, fitting coefficients, and route-dependent pressure losses still require engineering selection/verification. Four-or-more-port junctions are explicitly marked unsupported for automatic fitting selection.

`route_obstacles_from_snapshot` only treats entities on exact caller-approved layers as obstacles. It accepts closed straight-edged polylines with verified drawing scale. It does not infer wall/beam/fire/access meaning from arbitrary layer names. Exactly one aligned drawing is currently supported; multiple drawing coordinate frames are rejected until explicit registration transforms exist. The caller must classify obstacle layers and provide complete architectural, structural, and MEP obstacle coverage.

The existing `write_project_cad_dxf` writer serializes the package in metres and preserves source traceability in XDATA. Width outlines are plan-view envelopes only; they do not encode duct height, elevation, insulation, access clearances, vertical risers, or fabrication seams.

## Explicitly not claimed as complete P6

- Automatic discovery/classification of every architectural, structural, fire, access, ceiling, and MEP obstacle.
- Global multi-branch/trunk optimization or automatic rerouting around previously routed ducts. Inter-duct conflicts are detected and reported, not silently resolved.
- Fitting fabrication geometry, detailed fitting dimensions, damper placement, fitting coefficient selection, and fitting pressure-loss integration.
- Full critical-path / fan-static acceptance after generated fitting coefficients, terminal pressure losses, and fan boundary conditions are verified. Route-dependent section sizing and provisional path analysis are available, but the pressure budget is explicitly incomplete.
- Vertical routing, elevations, risers, ceiling-space coordination, and 3D model output.
- Graphical drag handles, multi-route approval workflow, and automatic rerouting remain unavailable; manual waypoint edits are accepted only after endpoint, orthogonality, obstacle, and duct-width validation.

These limitations must remain visible in UI and reports. A centerline or width envelope is not a fabrication-ready HVAC design.

## Verification plan

```bash
QT_QPA_PLATFORM=offscreen pytest -q tests/test_spatial_duct_router.py tests/test_project_spatial_routing_adapter.py tests/test_project_snapshot_spatial_routing.py tests/test_project_cad_routing_export.py tests/test_routed_cad_package.py tests/test_routed_network_engineering.py tests/test_routed_duct_qt_preview.py tests/test_p6_spatial_ui_integration.py tests/test_project_cad_mapping_placements.py tests/test_routed_route_editing.py
ruff check duct_design/routing duct_design/cad/qt_page.py integration/project_cad_export.py integration/project_cad_mapping_placements.py integration/project_cad_routing_export.py main.py ui_shell.py tests/test_spatial_duct_router.py tests/test_project_spatial_routing_adapter.py tests/test_project_snapshot_spatial_routing.py tests/test_project_cad_routing_export.py tests/test_routed_cad_package.py tests/test_routed_network_engineering.py tests/test_routed_duct_qt_preview.py tests/test_p6_spatial_ui_integration.py tests/test_project_cad_mapping_placements.py tests/test_routed_route_editing.py
```

Final CI verification is pending for the frozen implementation head.
## P6.1 legacy routing-result CAD centerline export

The P6.1 `build_routed_duct_geometry` API converts a validated
`ProjectRoutingResult` into metre-based `LWPOLYLINE` centerlines on separate
`HVAC_DUCT_SUPPLY` and `HVAC_DUCT_RETURN` layers. It can be merged with an
existing `ProjectCadGeometry` using `merge_routed_duct_geometry`. This legacy
export path is centerline-only; it does not replace the broader routed CAD
package and fitting-schedule capabilities described above.

The exporter rejects empty networks, routing diagnostics, unsupported
network types, duplicate network/segment IDs, malformed numeric field types
(including strings, booleans, and nulls), non-finite coordinates, zero-length
edges, invalid widths/lengths/bend counts, and declared lengths inconsistent
with the supplied centerline points. Every exported route carries one
segment reference and one network reference. Coordinates remain in metres.

### Independent source-coverage boundary

The current `ProjectRoutingResult` / `RoutedNetwork` contract has no
independent manifest of expected source Segment IDs per network. The legacy
`ProjectRoutingResult.is_complete` flag describes only the routes and
diagnostics present in the result; it does not compare them against an
independent source manifest. Consequently, a clean result and successful
centerline export can contain only a subset of source segments while still
appearing complete. This exporter does not report or imply independent
source-coverage verification. That guarantee requires an agreed manifest
contract in the routing adapter/result model, confirmed by its owner before
any shared adapter/model file is changed.

This legacy export path emits 2D centerlines only. It does not generate duct
bodies, width outlines, fitting geometry, fabrication data, shop drawings,
or fabrication-ready output.
