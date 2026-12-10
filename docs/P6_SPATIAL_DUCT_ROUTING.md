# P6 Spatial Duct Routing — routing kernel and P4 adapter

## Scope delivered in this change

This change introduces a deterministic 2D orthogonal centerline router in
`duct_design.routing`. It accepts explicit network node coordinates,
segment widths, and polygonal obstacles. Each duct segment is routed
independently while preserving its segment identity and endpoints.

Obstacle envelopes are expanded by half the duct width plus the configured
clearance. The router uses an orthogonal visibility grid and a shortest-path
search with a configurable bend penalty. It reports a segment-level failure
instead of silently drawing a straight line when no safe path exists.

The P6 adapter, `route_export_networks`, consumes immutable P4
`DuctNetworkExportSnapshot` values. It uses only node placements explicitly
marked available in the snapshot, requires the P4 dependency status to be
`CURRENT`, and converts the P4 segment width from inches to metres. It
preserves the P4 snapshot and does not rewrite engineering lengths, airflow,
topology, or fingerprints. Missing coordinates and widths are explicit
diagnostics; no coordinates or dimensions are inferred.

All routing geometry is in metres. Shapely is already a required project
dependency.

## Important limitations — not a completed automatic duct design workflow

This is still an early spatial-routing integration slice. It does not yet:
- automatically populate P4 duct-node placements from Room Designer terminal
  placements and verified CAD relationships;
- generate a shared main trunk and branch take-offs as a coordinated
  multi-terminal optimization;
- generate elbows, tees, transitions, reducers, dampers, or fitting schedules;
- account for ceiling voids, beams, structural levels, fire compartments,
  other MEP services, access zones, or vertical risers;
- size ducts or verify pressure loss (existing sizing/network calculations
  remain separate);
- convert generated routes into the existing verified CAD export snapshot or
  DXF;
- provide a Qt route-editing canvas or 3D visualization.

The adapter therefore routes only networks whose node coordinates have
already been explicitly established. It must not be presented as a
fabrication-ready design or as full P6 acceptance. The next integration work
must safely map verified AHU/FCU and terminal placements to P4 node IDs,
supply actual obstacle geometry, coordinate trunks and branches, validate
clearances and levels, and add a traceable CAD rendering/export path.

## Verification

Run:

```bash
QT_QPA_PLATFORM=offscreen pytest -q tests/test_spatial_duct_router.py tests/test_project_spatial_routing_adapter.py
ruff check duct_design/routing tests/test_spatial_duct_router.py tests/test_project_spatial_routing_adapter.py
```

No local test execution is claimed by this change.
