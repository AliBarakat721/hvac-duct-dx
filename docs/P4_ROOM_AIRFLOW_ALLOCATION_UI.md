# P4 Room Airflow Allocation UI

The Project Networks workspace exposes **Manage Room Airflow Allocations**.
The editor is backed by the active project's canonical room registry and
confirmed equipment selections; it does not accept manually typed IDs.

## Data contract

- Equipment choices are limited to current confirmed selections with a positive
  catalog airflow value.
- Room choices are limited to canonical rooms in the same system that pass
  `ProjectRoomService.is_ready_for_calculation()`.
- The HAP required airflow is displayed only when the confirmed requirement
  belongs to that exact canonical room. A missing room requirement remains
  missing; system totals and other rooms' values are never substituted.
- The allocated airflow is an explicit user-confirmed value in CFM.
- The allocation is validated by `apply_room_airflow_allocations()`. This
  checks confirmed equipment, operating airflow capacity, canonical room
  readiness, system ownership, duplicate equipment/room pairs, and resolved
  equipment relationships.
- When a resolved indoor-unit relationship declares multiple served rooms,
  `expected_rooms_by_equipment` requires an explicit allocation for every
  linked room.

## Downstream behavior

Validated records are persisted in `_p4_state["airflow_allocations"]`.
Changing or removing an allocation invalidates the equipment dependency and
marks affected diffuser results and mapped network snapshots **STALE**.
The user must recalculate diffuser selection and the affected networks before
using or exporting those results.

This UI does not itself approve an equipment selection, infer a room airflow,
resolve an ambiguous equipment relationship, calculate a diffuser, or certify
fan ESP. Those remain explicit engineering workflow gates.
