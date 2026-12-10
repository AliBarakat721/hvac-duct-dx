# P6 Spatial Duct Routing — initial routing kernel

## Scope delivered in this change

This change introduces a deterministic 2D orthogonal centerline router in
`duct_design.routing`. It accepts explicit network node coordinates,
segment widths, and polygonal obstacles. Each duct segment is routed
independently while preserving its segment identity and endpoints.

Obstacle envelopes are expanded by half the duct width plus the configured
clearance. The router uses an orthogonal visibility grid and a shortest-path
search with a configurable bend penalty. It reports a segment-level failure
instead of silently drawing a straight line when no safe path exists.

All geometry is in metres. Shapely is already a required project dependency.

## Important limitations — not a completed automatic duct design workflow

This is the routing kernel only. It does not yet:
- derive spatial coordinates from Room Designer, CAD import, AHU/FCU, or
  diffuser/return-terminal placements;
- generate a shared main trunk and branch take-offs as a coordinated
  multi-terminal optimization;
- generate elbows, tees, transitions, reducers, dampers, or fitting schedules;
- account for ceiling voids, beams, structural levels, fire compartments,
  other MEP services, access zones, or vertical risers;
- size ducts or verify pressure loss (existing sizing/network calculations
  remain separate);
- convert routes into the existing verified CAD export snapshot or DXF;
- provide a Qt route-editing canvas or 3D visualization.

Consequently, this kernel must not be presented as a fabrication-ready design
or as full P6 acceptance. The next integration work must connect verified
source placements and room/obstacle geometry, coordinate branches and trunks,
validate clearances and levels, and add a traceable CAD rendering/export path.

## Verification

Run:

```bash
QT_QPA_PLATFORM=offscreen pytest -q tests/test_spatial_duct_router.py
ruff check duct_design/routing tests/test_spatial_duct_router.py
```

No local test execution is claimed by this commit.
