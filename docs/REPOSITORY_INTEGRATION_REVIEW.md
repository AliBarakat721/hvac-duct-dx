# Repository integration review follow-up

This note records the production boundaries verified during the integration review.
It distinguishes callable library contracts from actions exposed in the desktop UI.

## CADViewer distribution

`CADViewer_Enhanced_Final` is included by the setuptools package finder. CI checks
that its runtime Python modules, `integration`, and `symbols` are present in both
the wheel and source distribution. The clean-wheel job also imports the packaged
CADViewer through `integration.cadviewer_adapter._load_cadviewer_main()`, which
exercises the dynamic loading path used by the application.

## Unified Project CAD export

The production desktop workflow is implemented through
`integration.project_cad_export_service.ProjectCadExportService` and
`main.App.export_unified_project_cad()`. It is exposed through both the File
menu and a distinct Selection Cart button; it is not the Room DXF export or the
Cart DXF schedule export.

The UI builds a typed snapshot from canonical project rooms, project
relationships, confirmed equipment selections, cart/layout state, P4 state, and
unified dependency fingerprints. The source adapter admits only current,
explicitly verified CAD drawing contexts and persisted room-layout placements.
The service reports readiness, unavailable objects, and validation findings;
it blocks invalid exports and requires explicit confirmation before writing a
partial export.

P4 network topology and engineering lengths do not imply spatial geometry. A
duct route is exported only when a matching, verified CAD route geometry
reference exists. Missing, stale, or ambiguous placements/routes are reported
and omitted or block export according to the validation contract; coordinates
and equipment connections are never guessed. The output is project-coordinate
DXF, not fabrication, construction, or engineering certification.

`symbols.project_export.export_project_dxf()` remains a separate lower-level
Python API and is not the implementation behind the desktop workflow.

## CAD workflow boundaries

The active CAD UI is `duct_design.cad.qt_page.CadIntegrationPage`. It owns the
mapping JSON contract, room polygon validation, explicit terminal/network mapping,
and the re-import preservation path. The reusable `duct_design.cad.workflow`
contracts are now used by that UI for typed terminal-assignment merging and
optional CAD-to-engineering room identity matching. Matching is opt-in: callers
must provide `engineering_rooms` and may provide `manual_room_matches`; ambiguous
or unmatched rooms remain errors rather than guessed assignments.

## HAP parser parity

The legacy text parser and structured parser are separate implementations. CI now
compares their normalized legacy fields against the same checked-in G01 RTF
fixture. This is a regression sentinel for that fixture, not proof of broad HAP
format equivalence. New legally shareable fixtures are still required for broader
coverage.

## Database copy contract

The repository-root `hvac_equipment.sqlite` is the build output. The wheel reads
`hap/resources/hvac_equipment.sqlite`. A successful build of the canonical root
database now synchronizes the packaged copy atomically through
`catalog.existing.sync_database_copies()`. CI verifies SHA-256 identity before
building distributions.

## Retained standalone and compatibility modules

The following files are intentionally not deleted as part of this integration
repair:

- `duct_design/duct_design_page_fixed.py` remains exported from
  `duct_design.__init__` and has compatibility tests; deleting it would break
  the public import surface.
- `diffuser_selection/service.py` is the catalog-driven domain engine for
  allocation-backed diffuser selection. The production `main.py` path dispatches
  validated P4 allocations through
  `integration.duct_network_integration.run_room_diffuser_selection`, records
  per-room results in `_p4_state`, and persists the corresponding cart summary.
  The legacy selector remains available for workflows without a validated P4
  allocation; the two engines must not be run as competing sources of truth.
- P4 selection determines catalog model, neck, quantity, airflow operating point,
  pressure and available acoustic/throw screening data. It does **not** place
  diffusers in room geometry or calculate ADPI/throw coverage. Those remain
  separate spatial-design acceptance steps, and the UI must continue to mark
  them unverified until actual placements and coverage checks are supplied.
- `update_718_catalog.py` is a one-off maintenance script and is intentionally
  not part of the installed application package.
- `diffuser_airflow.py` is not added as a top-level wheel module until its
  relationship to the active room-designer airflow calculation is consolidated.

These are explicit scope decisions, not claims that every module is on the
production GUI path.
