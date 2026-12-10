# P6 Spatial Duct Routing — routing kernel, project adapter, and DXF centerlines

## Scope delivered in this change

The deterministic orthogonal centerline router in `duct_design.routing`
accepts metre-based node coordinates, duct widths, and polygonal obstacles.
It expands obstacles by half the duct width plus configured clearance, then
uses an orthogonal visibility grid and shortest-path search with a bend
penalty. A segment that cannot be routed produces a diagnostic; it is never
replaced by a guessed straight line.

Two adapters now sit above the routing kernel:

- `route_export_networks` routes immutable P4
  `DuctNetworkExportSnapshot` values when node coordinates already exist.
- `route_project_snapshot` resolves exact source equipment and terminal
  anchors from a complete `ProjectCadExportSnapshot`. The source indoor unit
  must be uniquely linked to the network's mapped rooms through resolved
  `ROOM_INDOOR_UNIT` relationships. Terminal nodes must match exact
  network/system/node IDs and carry current, available metre placements.
  Stale, ambiguous, mismatched, or unavailable evidence blocks routing.

For a junction without an explicit placement, the project adapter creates a
deterministic routing waypoint at the coordinate-wise median of its reachable
placed terminal subtree (downstream for supply, upstream for return). This
is generated design geometry, not a claim that the junction has been surveyed
or placed in CAD. If the topology cannot resolve a terminal subtree, routing
is blocked with a diagnostic.

P4 segment widths are converted from inches to metres. P4 engineering
lengths, airflow, topology, and fingerprints remain unchanged. Routing
geometry is generated separately and does not mutate the project snapshot.

## DXF centerline export

`build_routed_duct_geometry` converts a complete, diagnostic-free routing
result into traceable metre-based `LWPOLYLINE` centerlines on separate
`HVAC_DUCT_SUPPLY` and `HVAC_DUCT_RETURN` layers. The output can be merged
with the existing verified `ProjectCadGeometry` using
`merge_routed_duct_geometry`, then written through the existing atomic
`write_project_cad_dxf` writer. Each route carries source references to its
P4 segment and network.

This is a centerline overlay only. It does not yet draw duct-width outlines,
fittings, annotations, elevation/vertical transitions, or fabrication
geometry.

## Remaining P6 scope

This is not full P6 acceptance. Remaining work includes:
- coordinated multi-branch optimization and prevention of route overlaps /
  self-intersections between separate ducts;
- fitting generation: elbows, tees, transitions, reducers, dampers, and
  fitting schedules;
- validated obstacle envelopes from architectural, structural, and MEP
  geometry, including ceiling voids, beams, fire compartments, access zones,
  and vertical risers;
- integration with P4 sizing and pressure calculations for route-dependent
  engineering checks;
- Qt route preview/editing and 3D visualization;
- duct-width outlines and full CAD annotation/fitting representation.

All route geometry is in metres. Shapely is already a required dependency.
The implementation is not a fabrication-ready design and must not be treated
as full P6 acceptance until the remaining engineering checks and CAD workflow
are completed.

## Verification

Run:

```bash
QT_QPA_PLATFORM=offscreen pytest -q tests/test_spatial_duct_router.py tests/test_project_spatial_routing_adapter.py tests/test_project_snapshot_spatial_routing.py tests/test_project_cad_routing_export.py
ruff check duct_design/routing integration/project_cad_routing_export.py tests/test_spatial_duct_router.py tests/test_project_spatial_routing_adapter.py tests/test_project_snapshot_spatial_routing.py tests/test_project_cad_routing_export.py
```

No local test execution is claimed by this change.
