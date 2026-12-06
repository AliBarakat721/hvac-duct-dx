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
