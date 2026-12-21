# Integration architecture

## Ownership boundaries

The Room Designer owns room geometry, wall/opening boundaries, room-local diffusers, return grilles, indoor units, dampers, room validation, and room-level DXF export. Its `Room.to_dict()` payload is the authoritative room layout used by the diffuser workflow and project persistence.

Duct Design CAD owns project-level imported geometry, explicit entity/layer mapping, network construction, duct sizing, airflow distribution, and project-wide engineering reports. Project export is built as one DXF document in project coordinates; it is not implemented by concatenating room files.

The 3D view consumes the same `Room` instance used by the 2D plan. Equipment boxes remain the current 3D representation, while positions and rotations are read from the room model rather than copied into a second store.

Outdoor units are project-level components. They are deliberately not placed in `Room.dampers` or `Room.indoor_units`, and are persisted under `engineering_data.project_components.outdoor_units`. Each placement has an independent project coordinate, rotation, dimensions, stable ID, and optional indoor-unit relationship IDs.

## DXF block naming and compatibility

New exports use namespaced blocks:

- `DX_DAMPER` and `DX_DAMPER_SCALE_<key>`
- `DX_INDOOR_UNIT`
- `DX_OUTDOOR_UNIT`
- Existing size-specific diffuser and return names (`SCD4_*`, `SCD3_*`, `RETURN4_*`)

The importer/reconstruction catalog continues to recognize the older `DAMPER`, `DAMPER_SCALE_*`, and `INDOOR_UNIT` names. This allows previously exported files to be read without allowing generic names to be emitted into new drawings.

Room export refuses to overwrite an existing path unless the caller explicitly confirms the replacement. The Room Designer presents that warning before writing a file.

## Validation and persistence

Equipment placement uses center-based coordinates and checks the rotated footprint against the full room polygon, including concave boundaries, diffuser/return footprints, and other equipment. `R` rotates by 90 degrees; Delete and right-click remove selected components. Project files remain schema-compatible because the new project component container is optional and old files restore an empty component set.

## Known limitations

The current 3D view still displays equipment as boxes and does not yet render the detailed 2D symbol primitives in 3D. Project-level outdoor-unit UI controls are exposed through the shared project-component state and project CAD export path; a dedicated project canvas for dragging outdoor units remains future UI work. No unsupported HVAC connection or refrigerant engineering assumptions are inferred: relationship IDs are persisted as user/application data only.

The existing non-CAD DiffuserCanvas fallback remains rectangular by design. When `cad_room` is absent, legacy width/length inputs are still the correct source of geometry; when it is present, the Room Designer geometry remains authoritative.

## Unified project room registry (P3.1 continuation)

The project-owned `ProjectRoomService` is the canonical registry for rooms accepted from CAD. Canonical room IDs are independent of source handles and display names; the registry serializes under `engineering_data.unified_room_registry` in the schema-v9 `.ductdx` document (schema-v8 documents are migrated). The project loader validates/restores this registry within the existing project-open rollback boundary. HAP source IDs, mapping status, original/source names, engineering payload, provenance, revision, validation, approval history, and stale reasons remain relationship/provenance data rather than replacing the canonical identity.

The Diffuser Selection UI exposes **Open Project Room Registry**. Its dialog lists canonical IDs, English names, source/system, geometry revision, validation/approval/stale state, and details. HAP suggestions show confidence/reasons but do not establish a mapping; users must explicitly confirm or reject a candidate with actor and reason. Revalidation and approval likewise require a reason; approval is rejected unless the room has valid geometry, current confirmed HAP mapping, current passing engineering validation, and no stale reason. Invalid imported names remain invalid until an explicit English replacement is supplied; source values remain provenance.

Equipment requirement creation in the registry-backed application path and the primary diffuser calculation/selection entry points require canonical-room readiness, expected system, and active project ownership. Aggregation accepts an optional registry context and enforces readiness and selected-system checks when registry-backed; the no-registry legacy path remains compatible. Registry-backed equipment processing does not fall back to a legacy system-level requirement when canonical rooms are present but not ready. An explicitly supplied but empty registry also fails closed for single-room requirements, multi-room aggregation, and diffuser selection; legacy authorization is retained only when no registry or canonical calculation context is supplied. These are the verified application/service boundaries; this does not prove that every lower-level calculation API, airflow distribution calculation, or external caller is gated.

Room Designer launch requires explicit selection of a canonical room when associating a registry-backed layout. It stores the canonical room ID and geometry revision on the room and its diffuser records; it does not infer associations from names. Geometry changes stale the registry approval and linked layout/dependent diffuser state so readiness must be restored against current inputs. This does not implement an automatic general dependency graph for every derived calculation.

Physical Indoor Unit placement changes (position or orientation) are treated as equipment-source changes for the associated canonical room. The project dependency coordinator invalidates room diffuser/duct/report results and marks every mapped SUPPLY and RETURN network snapshot for that room STALE; unrelated rooms and networks remain current. The Room Designer bridge ignores derived verification flags when detecting physical placement changes, so merely refreshing review metadata does not invalidate engineering results.

Legacy projects with no canonical registry retain their existing project, equipment, and diffuser behavior. Registry workflows are covered by synthetic/unit integration tests and application persistence tests. No live CAD drawing and HAP report were jointly imported and matched, no hardware-specific GUI session was performed, and not every calculation surface has been demonstrated to reject stale/unapproved rooms; refer to the P3.1 continuation status for acceptance results and gaps.


## Indoor Unit sharing and relationship integrity

A single persisted Indoor Unit identity may be associated with multiple canonical
rooms when those rooms are served by the same system. The room-to-unit relationship
identity is therefore the tuple `(room_id, indoor_unit_id, system_id)`; uniqueness
of `indoor_unit_id` alone applies to the Outdoor Unit ownership link, not to each
served-room association. Referential-integrity validation of raw relationship
iterables mirrors the registry contract. Room Designer records may repeat the same
Indoor Unit ID across distinct room layouts in one system, but duplicate placement
records within one room or cross-system reuse remain errors.

## Gate 3 lifecycle regression coverage

The Gate 3 regression suite distinguishes physical Indoor Unit placement edits from
equipment identity/ownership changes. A placement edit invalidates the affected
canonical room's downstream diffuser/duct results and its mapped SUPPLY and RETURN
network snapshots, while preserving the existing ROOM_INDOOR_UNIT relationship.
Replacing a confirmed Indoor Unit identity must replace the ownership relationship
and stale dependent calculations.

The cross-object persistence test saves and restores the canonical room registry,
equipment cart, project components, relationship registry, and P4 state in one
project document, then checks that their room/unit identities remain consistent.
A separate stale-result roundtrip verifies that stale network snapshots remain
quarantined in the project report after reopening the project.

These tests complement the existing separate-process relationship restart test and
the existing stale engineering-report export rejection test. They do not substitute
for a GUI-driven Room Designer interaction test or hardware-specific GUI acceptance.

