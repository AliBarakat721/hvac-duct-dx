# Room Engineering Interface Contract — v1

Phase 2 publishes `room_engineering.RoomEngineeringResult` as the boundary for later equipment-selection and HVAC design workflows. Consumers must not import HAP parser internals.

## Canonical units

All engineering values in this contract use SI units: `area_m2` in m², `volume_m3` in m³, `ceiling_height_m` in m, cooling/heating loads in W, airflow in m³/s, and temperatures in °C. The source report value and unit remain available in every `EngineeringValue` (`raw_value`, `raw_unit`, `source_section`, `source_line`, `source_report`).

## Room identity

`room_id` is stable and source-derived. For HAP spaces it is `<system_id>:zone-<zone>:space-<normalized-space-name>`; for a zone fallback it is `<system_id>:zone-<zone>`. `system_id` and `zone_id` are explicit and may be null only for user-created rooms. `room_name` is display text and must not be used as a positional key.

## Loads and airflow

`loads.total_cooling_w` is the HAP-authoritative total cooling load when available. `loads.sensible_cooling_w` is populated when the source provides it. `loads.latent_cooling_w` is calculated only when both total and sensible values exist and total is not below sensible. `loads.heating_w` is optional. `airflow.supply_m3_s` is the source required/design supply airflow when available; `airflow.outdoor_m3_s` is outdoor air when available. HAP values are never replaced by approximations.

## Missing data and validation

Missing data is represented by `None`, never by zero. Each room has `validation_status` (`passed`, `warning`, or `error`) and messages. A consumer must not treat `passed` as an engineering approval; it only means the implemented consistency checks found no issue. Unsupported or ambiguous source fields remain absent and are reported through parser/integration diagnostics.

## Matching

Use `room_engineering.match_rooms(imported, application, confirmed=...)`. Matching is deterministic: confirmed mappings, stable IDs, then normalized exact names. Positional matching is forbidden. Results explicitly report `matched`, `confirmed`, `unmatched`, `ambiguous`, or `duplicate`.

## Persistence

Persist `RoomEngineeringResult.to_dict()` under the existing project document's `engineering_data.room_engineering` key. Existing project files without this key remain valid and restore an empty room-engineering state.

## HVAC drawing symbols

Supply and return diffuser symbols are drawing-only representations. Their shape, arrows, and
placement do not imply ADPI verification, airflow validation, or engineering approval.

## P3.1 project-room registry boundary

`ProjectRoomService` owns the project-level canonical identity (`ProjectRoom.room_id`, persisted as `project_room_id`) and source relationships. CAD/HAP/Designer source IDs are mapping/provenance values, not canonical identity; display names are never positional keys. The registry is persisted under `engineering_data.unified_room_registry` in schema-v9 `.ductdx` projects (schema-v8 documents are migrated) and is restored only after document validation.

Accepted project room names must be English ASCII letters/digits with supported punctuation and whitespace. Invalid, empty, or non-English imported names are flagged `INVALID_NAME`; they are not normalized into valid names or eligible for matching or engineering calculations. A user must supply an explicit English replacement, while the unchanged imported value remains in provenance. Matching normalizes case, whitespace, and punctuation, excludes invalid/empty values, and requires explicit confirmation when multiple candidates remain. Name equality alone does not create a confirmed source mapping.

A source mapping, successful input validation, and engineering approval are separate states. The registry approval record requires a confirmed current HAP mapping, passing current engineering validation, valid geometry, and no stale reason; actor, reason, time, and approval history are persisted. A geometry revision change invalidates approval and linked Designer/diffuser revision associations. Revalidation against changed geometry requires current source/engineering input, followed by a new approval.

`require_ready_for_calculation()` and `require_rooms_ready_for_calculation()` are the service gates for a single room or room set. Callers must also supply the active project key and expected system where those boundaries apply; duplicate IDs, cross-project rooms, wrong-system rooms, invalid/stale/unapproved rooms are rejected. The application currently uses these gates for canonical-room equipment requirement and primary diffuser paths, and optional registry-backed aggregation. Legacy projects with no canonical registry remain on the existing compatible path. Do not infer that every lower-level airflow, Designer, or third-party calculation API is guarded merely because this contract defines the gate; that broader wiring remains an identified verification/completion item.
