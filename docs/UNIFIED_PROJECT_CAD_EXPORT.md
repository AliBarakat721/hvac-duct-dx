# Unified Project CAD Export

## Status and scope

The unified export is an additive workflow alongside Room Designer DXF and Cart
Schedule DXF. It is a project-coordinate drawing, not a fabrication or
construction approval. It exports only verified source geometry and identifies
unavailable objects instead of manufacturing coordinates or routes.

The current application is a local PySide6 desktop program. The export service
is a typed in-process Python API; this repository has no FastAPI application,
HTTP router, or web frontend to extend. No HTTP endpoint or second server is
created by this implementation.

## Architecture

1. `build_project_cad_export_snapshot` reads canonical rooms via
   `ProjectRoomService.list_all_rooms()`, copies dependency state, snapshots P2
   relationship records, selected/installed equipment identities, project
   components, P4 topology/results, and explicitly scoped CAD geometry.
2. `validate_project_cad_export_snapshot` returns deterministic typed findings
   for identity/reference errors, room polygon and hole problems, dependencies,
   placement, topology, relationships, CAD units/conversion, and unsupported
   geometry.
3. `build_project_cad_export_workflow` composes the snapshot and validation and
   reports structural validity, DXF capability, full/partial spatial coverage,
   and per-object exportability.
4. `generate_project_cad_geometry` emits immutable geometry only from valid
   canonical boundaries, explicit placements, and verified CAD routes.
5. `write_project_cad_dxf` writes a metre-unit DXF atomically and returns an
   entity-handle trace for the canonical source references.
6. `ProjectCadExportService` coordinates these stages. The Qt File menu and
   Selection Cart include a distinct Unified Project CAD Export entry point.

The service does not mutate live source systems. The snapshot and generated
geometry are detached, immutable records. Output writing refuses overwrite
unless the caller explicitly requests it. The desktop UI requires confirmation
of the omission report before it invokes the service for a partial export.

## Source contracts and engineering meaning

- **P1 identity:** Existing persistent IDs are preserved verbatim. Conflicting
  project identities are validation errors; missing identities remain
  unavailable.
- **P2 relationships:** Relationship IDs, endpoints, source, status, stale
  reasons, handles, revisions, and signatures are copied. Only resolved,
  drawing/session-scoped relationships with matching revision and fingerprint
  evidence establish CAD geometry.
- **P3 rooms:** `ProjectRoomService.list_all_rooms()` is the only room geometry
  source used by the builder. Exterior polygons, every interior hole, source
  identifiers, revisions, metadata, and dependency state are preserved.
- **P4 networks:** Network nodes, segments, engineering lengths, airflow,
  dimensions, and result metadata remain topology/engineering data. None of
  these values imply a spatial path. A segment route is emitted only from a
  matching, verified `CAD_SEGMENT_NETWORK` geometry reference.
- **Selection and placement:** Confirmed selection is kept separate from
  installation. Equipment and terminals are exported as DXF points only from
  explicit verified metre-coordinate placement evidence or verified source
  geometry. Point entities mark locations; they do not imply a symbol or
  footprint. Verified rotation is preserved as XDATA only; absent rotation is
  omitted and reported unavailable, never defaulted to zero.
- **CAD contexts:** A CAD handle alone is not geometry. The source adapter
  reimports the persisted drawing path and checks its content fingerprint
  against the exact resolved drawing/session relationship evidence. A valid
  context must also provide actual entity geometry, consistent unit
  conversion, and matching signature (when present). When a
  relationship records a drawing revision or import fingerprint, the current
  context must expose matching values through `VerifiedCadDrawingContext`.
  Legacy relationships without revision/fingerprint evidence and source files
  that no longer match remain unavailable rather than being treated as current.
  DXF format version is not used as a drawing revision. Imported geometry is
  already in its declared target units; the builder verifies the source-to-metre
  factor and applies the target-to-metre conversion once.
  Non-zero polyline bulges also require a verified revision or fingerprint,
  because the existing P2 geometry signature does not include bulge values.
- **Persisted placements:** Indoor-unit, diffuser, and return coordinates are
  supplied only from a current, non-stale Room Designer layout tied to the
  canonical room and geometry revision. Terminal coordinates additionally
  require one exact resolved terminal relationship. Default-origin indoor-unit
  coordinates are not treated as verified placements.

## Validation and readiness

Validation findings have stable `ExportValidationCode` values and explicit
`ERROR`, `WARNING`, or `INFO` severity. Findings are sorted deterministically
and validation never edits the snapshot.

Readiness distinguishes:

- `NOT_READY`: structural errors exist, or no supported verified geometry is
  available.
- `READY_WITH_WARNINGS`: some verified geometry can be exported, but other
  objects or engineering information are unavailable.
- `READY`: the snapshot is structurally valid and all represented spatial
  objects are exportable without warnings.

The per-object readiness list says what can be written and why an object cannot
be written. A valid partial DXF is not described as a complete spatial project.

## Geometry and DXF conventions

Coordinates written to DXF are metres (`$INSUNITS = 6`). Deterministic layers
are:

- `P5_ROOM_BOUNDARY` - canonical exterior room boundaries.
- `P5_ROOM_HOLE` - each canonical interior hole, retained as its own closed
  ring. These are linework rings; no filled-region semantics are claimed.
- `P5_EQUIPMENT_POINT` - explicitly placed equipment locations.
- `P5_TERMINAL_POINT` - explicitly placed terminal locations.
- `P5_DUCT_ROUTE` - verified P2-associated spatial route geometry only.
- `P5_VERIFIED_CAD` - other supported, explicitly related CAD geometry.

Each written DXF entity carries `HVAC_DUCT_DX` XDATA with its source identity,
role, relationship ID where available, drawing/session identity, revision and
import fingerprint where verified, drawing handle, units, scale, and geometry
signature. A verified point rotation is included as `rotation_deg`; the field
is absent when rotation is not verified. The write result also maps generated
geometry keys to DXF handles.

Only points, lines, and supported 2D polylines are generated. Unsupported CAD
entities (including circles whose radius is not represented in the snapshot),
nonzero-Z geometry, unverified coordinate systems, missing conversion
provenance, absent placements, and missing routes are recorded as unavailable.
Equipment and terminals never generate symbol, footprint, or rotation geometry.
There is no conversion from engineering length or network topology to a
polyline.

## Desktop workflow

Use **File -> Unified Project CAD Export** or the separate **Unified Project CAD
Export** button on the Selection Cart page. The UI shows snapshot/readiness
state, verified geometry count, unavailable objects, and findings. It blocks
when no verified geometry is available or validation errors remain. For a
partial export, it requires explicit confirmation that unavailable geometry
will be omitted. Existing Room Designer and Cart Schedule exports remain
separate.

The main-window source adapter supplies `VerifiedCadDrawingContext` values only
when the current persisted source file matches revision/fingerprint evidence in
resolved project relationships. It supplies room-layout placements only when
canonical identity, current geometry revision, validation state, and explicit
placement confirmation are present. Missing or legacy source evidence remains
unavailable and is reflected in partial readiness; topology alone does not
create a duct route.

## Verification commands

The P5 implementation suites were executed successfully (99 passed). To rerun:

```bash
QT_QPA_PLATFORM=offscreen pytest -q \
  tests/test_p52_project_cad_export.py \
  tests/test_project_cad_export_validation.py \
  tests/test_project_cad_geometry.py \
  tests/test_project_cad_dxf.py \
  tests/test_project_cad_export_service.py \
  tests/test_unified_project_export_ui.py \
  tests/test_project_components_and_dxf.py \
  tests/test_room_dxf_export.py \
  tests/test_project_cad_export_sources.py \
  tests/test_p5_unified_export_roundtrip.py
```

The service is an in-process Python API; there is no HTTP API architecture.

## Manual DXF review checklist

1. Open a generated DXF in the target CAD application and verify it parses.
2. Confirm drawing units report metres and the coordinates match known source
   coordinates.
3. Inspect `P5_ROOM_BOUNDARY` and `P5_ROOM_HOLE`; verify every hole is retained
   as a separate closed ring.
4. Inspect the XDATA and `DxfEntityTrace` for several room/equipment/terminal
   entities and confirm canonical IDs and source handles are intact.
5. Confirm `P5_DUCT_ROUTE` contains only verified spatial routes; a topology-only
   P4 network must not appear as a route.
6. Compare UI warnings/unavailable objects with omitted geometry in the DXF.
7. Confirm existing Room Designer and Cart Schedule export actions still behave
   as separate features.

No real-project CAD viewer validation was performed for this remediation.
P5.3 verified symbols and footprints is a separate future item and is **NOT
STARTED**.

No result from this workflow is fabrication, construction, or engineering
certification.
