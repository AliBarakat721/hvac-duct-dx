# Phase 3.1 Duct Design Contracts

Phase 3.1 publishes a Qt-independent boundary from the Phase 2
`room_engineering.RoomEngineeringResult` to duct-design inputs. The public entry
point is:

```python
from duct_design.contracts import adapt_room_engineering_result
result = adapt_room_engineering_result(room_result, overrides={...})
```

The contract identifier is `duct-design/v1`. `DuctDesignResult.calculation_status`
is `not_run` in this milestone. Phase 3.1 validates and persists inputs; it does
not perform network construction, duct sizing, pressure-loss calculation,
balancing, or fan selection.

## Models

- `DuctDesignProject` is the design envelope containing project identity, the
  source room-result reference, rooms, terminals, options, diagnostics, and
  metadata.
- `DuctDesignRoomInput` preserves stable room/system/zone IDs, canonical SI
  geometry, loads, airflow, provenance, and room diagnostics.
- `DuctTerminalInput` represents an optional explicit terminal assignment. A room
  airflow is never automatically copied to or divided among terminals.
- `DuctDesignOptions` is a versioned container for explicit design options. Each
  assumption carries its unit in the field name
  (`default_friction_rate_pa_per_m`, `default_max_velocity_m_s`,
  `terminal_airflow_tolerance_ratio`); `None` means that no assumption was made.
  The contract never supplies an implicit engineering default, and `values` is
  reserved for forward-compatible extension.
- `DuctDesignDiagnostic` contains a code, severity, message, related room or
  terminal, source reference, and optional corrective action.
- `DuctDesignResult` is the versioned validation envelope. Its calculation state
  remains `not_run` until a later Phase 3 milestone executes a design engine.

All internal engineering values use Phase 2 canonical units: m², m³, W, m³/s,
and °C. `DuctDesignValue` preserves raw values/units and the Phase 2 source
report, section, line, and room identity where available.

## Mapping and ownership

The adapter maps Phase 2 room IDs, system IDs, zone IDs, names, geometry, loads,
and airflows directly. Imported values use `hap_import` ownership. Existing
Phase 2 results are never mutated.

The adapter accepts only a real `room_engineering.models.RoomEngineeringResult`;
anything else raises `TypeError`. Duck-typed or legacy mapping wrappers are
rejected so that no second canonical room model can enter the duct design layer.

Phase 2 `EngineeringValue.source` is mapped through an explicit table
(`hap_report` → `hap_import`, `calculated` → `calculated`, `user`/`user_input` →
`user_input`, `default_assumption` → `default_assumption`). An unrecognised
source is reported as an `unknown_value_source` error and the value is dropped
rather than being silently relabelled.

Overrides are keyed by room ID and target field. The supported Phase 3.1
engineering overrides are `supply_airflow_m3_s` and `outdoor_airflow_m3_s`.
An override must supply both `value` and `unit`; no unit is assumed. Units are
converted using the existing normalization utility, and an incompatible unit is
an error rather than an implicit conversion. An effective override preserves the
imported value separately, records `user_override`, and retains the override
reason and optional revision ID. Invalid units and values become structured
`invalid_override` errors, reported exactly once.

No default airflow is invented. Missing supply airflow is an error requiring an
explicit user action. Missing geometry and optional loads are warnings. Total
cooling below sensible cooling, negative values, zero supply airflow, zero
terminal airflow, outdoor airflow greater than supply airflow, duplicate
identities, and unknown terminal room references are reported as structured
diagnostics. Each diagnostic identifies the room or terminal it refers to.

## Persistence

The result is stored additively under:

```text
engineering_data.duct_design
```

The value is the serialized `DuctDesignResult` object containing `contract`,
`project`, `diagnostics`, `validation_status`, and `calculation_status`.
`engineering_data.room_engineering` remains untouched. Existing legacy
`engineering_data.duct_design` records using `input_json` and `result_snapshot`
remain accepted, and projects without duct-design data restore an empty state.
Future contract versions are rejected rather than silently interpreted.

## Known limitations and extension points

Phase 3.1 does not infer terminal allocations, generate networks, size ducts,
calculate friction or fitting losses, balance airflow, calculate fan pressure, or
select equipment. Later phases can consume the stable room and terminal IDs,
provenance, diagnostics, and explicit options without coupling to HAP parser or
Qt internals.
