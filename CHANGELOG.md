# Changelog

## [Unreleased]

### Fixed
- Corrected CAD workspace unit resolution: unitless DXFs now require an explicit
  unit choice instead of treating CADViewer's millimetre display default as
  metadata; explicit overrides update the drawing and existing room scales.
- Made CAD workspace drawing notifications observe the selected unit before
  refresh, and log listener failures instead of silently discarding them.

## [1.1.0] - 2026-12-09

### Added
- Added a dynamic catalog registry, canonical equipment schema, transactional
  multi-format import workflow, source provenance, and import history.
- Extracted equipment selection into the Qt-free `equipment_selection/`
  package, with traceable selection results and persisted cart identities.
- Added Phase 2 room-engineering contracts and project-owned canonical room
  identity, explicit CAD/HAP synchronization, relationship and dependency
  persistence, and invalidation/reporting paths.
- Added typed duct-design contracts and integrations for connected networks,
  supply/return workflows, pressure analysis, and equipment/airflow/diffuser
  reporting.
- Added a CAD workspace and unified project CAD export for verified project
  geometry, identities, units, and provenance.
- Added Diffuser Selection quantity controls and a Compare Candidates dialog
  with airflow, neck velocity, pressure drop, NC, T50/L, Table 4, and screening
  reasons.
- Room Designer places return diffusers (R1, R2, …) inside the room, as far as possible from supply diffusers and with wall clearance; returns are saved with the room, drawn in plan/3D, and warned when inside a supply T50 throw.
- Square supply diffusers whose 4-way T50/L toward a wall exceeds the band become the same-size 3SCD with the blank side toward that wall; 3SCD selections are oriented automatically and round diffusers get a relocation warning.
- Added a preliminary rectangular duct segment engine using an equal-friction round equivalent, Darcy-Weisbach friction, iterative Colebrook-White factors, and user-entered aggregate fitting K values.
- Added a PySide6 Duct Design page in the main navigation for multiple independent duct sections, configurable sizing limits, and per-section pressure-loss results.
- Added engineering-basis documentation and tests for unit conversions, equivalent diameter, friction-factor solving, fitting losses, feasibility limits, and UI integration.

### Changed
- Diffuser Selection now displays the full 24-candidate ranked shortlist
  instead of truncating the combo box at eight entries.
- Diffuser ranking now prefers, at equal quantity, a neck size whose velocity
  lies in the preferred 400–800 FPM band before the largest neck.
- Return diffuser selection accepts `floor_area_ft2` and uses at least one
  return per `max_area_per_return_ft2` (default 400 ft²); the CLI, GUI, and
  reports pass the room area.
- The 400 ft² coverage and 60 ft² density limits are configurable via
  `max_area_per_diffuser_ft2` / `min_area_per_diffuser_ft2` on `rank_options`,
  `select_diffuser`, `evaluate_layout`, and `select_layout_for_geometry`
  (defaults unchanged).
- Room Designer Auto-Space uses the configurable 400 ft² / 60 ft² area limits
  (capped at 24) instead of a fixed 400 ft² and 12-diffuser cap.

### Fixed
- An explicitly chosen Diffuser Selection Candidate (e.g. `4SCD-9 × 3`) is
  honored by `select_layout_for_geometry` instead of being replaced by a
  different top-ranked option.
- The chosen Candidate is stored by identity (`selected_option_key` =
  `model|size|qty`) rather than by list index, while
  `selected_option_index` remains accepted for legacy projects.
- Added the missing `entity_identity` module to the built wheel and a clean,
  isolated wheel-import check to CI and release workflows.

### Scope and limitations
- The Duct Design page sizes independent constant-flow sections; it does not
  itself size a connected network or establish complete fan static pressure.
  Separate integrated network workflows provide modeled topology and path
  analysis with documented unsupported cases. No SMACNA construction compliance
  is claimed.

## [1.0.0] - 2026-11-16

### Added
- Added a feature-request issue template that asks for engineering references where applicable.
- Added source-traceable normalized diffuser operating points and a catalog audit covering printed pages, geometry, throw direction, airflow, velocity, pressure, acoustic labels, and verification status.
- Added diffuser catalog integrity tests for point ordering, directional-flow reconciliation, the CCD SI guide, ceiling limits, the 18×18 AK discrepancy, and out-of-range performance warnings.

### Fixed
- Included the runtime SQLite equipment database in built Python wheels and resolved it from packaged resources when no source-tree database is present.
- Surfaced an explicit warning when diffuser performance is evaluated outside the catalog velocity range; endpoint values remain clamped only for diagnostic compatibility.

### Scope and known limitations
- The diffuser workflow is catalog-based selection and geometry-aware screening; ADPI and full design compliance are not verified.
- This release does not size supply ducts from friction rate or implement Darcy-Weisbach/Colebrook-White, duct-material roughness selection, or commercial duct-size rounding. It is not a substitute for duct-sizing software or final engineering review.
- Vendor questions about the diffuser throw definitions, acoustic basis, the 18×18 AK value, and differences between catalog and legacy airflow values remain documented for supplier confirmation.

## [0.1.0] - Initial public repository baseline

- Moved the HAP smoke-test fixture under `tests/hap/fixtures/`.
- Added shared application version metadata and included it in the GUI title/About text and Word report footer.
- Added a `pyproject.toml` with CLI entry points and optional `ocr`, `room3d`, and `dev` extras.
- Removed EasyOCR and VTK/PyVista from the core requirements.
- Fixed the database rebuild default to use the QDMT workbook committed in `data/`.
- Added clearer GUI errors when the equipment database cannot be opened.
- Updated HAP architecture documentation status and CI guidance.

Initial public repository baseline: HAP extraction, DX equipment selection, diffuser screening/layout, reports, and project persistence.
