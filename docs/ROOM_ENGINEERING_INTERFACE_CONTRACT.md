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
