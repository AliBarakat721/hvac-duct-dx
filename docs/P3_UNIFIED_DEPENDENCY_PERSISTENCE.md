# P3 unified dependency persistence

## Scope

This slice reuses the existing dependency model in `integration/dependency_invalidation.py`. It does not add a second graph or registry. Project-wide records live in `engineering_data.unified_dependencies`; room-specific records remain inside each canonical room's `relationship` in `engineering_data.unified_room_registry`.

## Save and load integration

`App.save_project()` includes the project graph in the existing `engineering_data` payload. `create_project_document()` and `save_project()` validate and preserve that payload. `ProjectRoomService.to_dict()` continues to carry each room's dependency records with its CAD and HAP mapping provenance.

`App.open_project()` validates the document, restores the project graph, and stages the room registry before applying the project to the active window. A failed staged restore leaves the active room registry and dependency graph unchanged. The project graph is also included in the application rollback snapshot if UI restoration fails.

## Validation rules

Persisted graphs must contain the seven supported dependency kinds. Every record must use its matching kind identity, a supported status, a non-negative integer revision, valid fingerprints and reason values, and an upstream revision map. Upstream references must use supported node kinds. Self-references, cycles, and current nodes whose upstream state or revision does not match are rejected.

Project-document validation and room restoration both check that a current geometry node's revision matches the canonical room revision. When its fingerprint is present, it must match the room geometry before save and after restore. Legacy room graphs without a geometry fingerprint remain loadable if their revision matches; reporting blocks current results that lack required fingerprints. Existing canonical room identity and confirmed HAP mapping checks remain in force.

Validation runs before registry replacement. Restore builds replacement room, fingerprint, and relationship maps locally, then assigns them only after every room has passed validation. Project-document validation rejects invalid root and room graphs before the application begins its load transaction.

## Invalidation behavior

Accepted CAD rooms establish a current geometry dependency with a geometry fingerprint. A canonical geometry edit advances that room's geometry revision, refreshes its geometry fingerprint, and invalidates downstream results in that room's graph. The project-level aggregate graph is updated for CAD imports and canonical geometry edits.

HAP imports update the project graph and preserve the room-level source identity, import revision, and fingerprint. A changed room relationship makes its approval node stale and invalidates dependent result nodes. Explicit revalidation refreshes the geometry, HAP, and approval fingerprints while leaving downstream calculation results stale until recalculated. Calculation readiness also requires current geometry, HAP, and approval nodes. A failed HAP import marks affected HAP dependencies invalid and leaves downstream results stale. Equipment changes update the project graph and the room graph only when the cart record carries an explicit canonical room identity. Placement changes invalidate the project graph and, when explicitly associated, only that room's graph. These paths do not infer room links from names or list positions.

The reporting API returns project-level status and per-room status. It blocks current nodes when a required fingerprint is missing or when an upstream node is stale or has a different revision. Invalid graph data is reported as invalid rather than current.

## Legacy compatibility

Projects with no project-level dependency graph restore to a fresh graph whose nodes are `NOT_CHECKED`. Room relationships without dependency data remain valid and are not assigned invented identities or relationships. Existing schema migrations remain additive; this slice does not increment the project schema version.

## Focused tests and checks

The focused regression command covered dependency persistence, graph validation, project migrations, canonical room lifecycle, HAP synchronization/import, CAD room synchronization, CAD GUI integration, and geometry corrections. Result: **65 passed**.

Ruff passed on all changed Python files. Python compilation passed for those files. `git diff --check` passed for the tracked diff. The full repository test suite was not run.

## Remaining limitations

The existing invalidator uses the dependency kinds' established order to stale downstream categories. Room-level graph separation prevents a geometry, equipment, or placement edit from changing another room's graph. Within one room, the established ordering can conservatively stale later result kinds even when a particular result has no explicit upstream edge.

The project-level graph remains an aggregate and does not provide independent per-system records. Per-room independence is available where the project already has an explicit canonical room identity. This note covers the focused persistence slice and does not claim completion of all P3 work.
