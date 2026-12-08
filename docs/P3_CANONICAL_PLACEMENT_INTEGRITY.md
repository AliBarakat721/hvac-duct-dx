# P3 — Canonical placement identity and restore integrity

## Implemented

Room Designer supply and return placements now preserve their existing placement IDs, canonical room identity, geometry revision, and stale metadata. Return placements also preserve per-placement airflow data when present.

Canonical-mode restoration requires every supply and return placement to include `canonical_room_id` and `geometry_revision`. The room ID must match the containing Room, and the placement revision must match the room revision. Legacy layouts without a canonical room remain readable and do not receive invented canonical IDs.

When canonical room geometry changes in Room Designer, both supply and return placements are marked stale while retaining their previous revision and identity. The application bridge applies the same identity and revision rules to both placement types.

`ProjectRoomService.restore_dict()` now rejects duplicate geometry within the same system and source-drawing scope. Validation remains staged in detached dictionaries, so a failed restore leaves the active registry unchanged.

## Files changed

- `room_designer.py`
- `main.py`
- `integration/project_room_service.py`
- `tests/test_p3_canonical_placement_integrity.py`

## Verification

Focused and relevant tests passed:

```text
42 passed
```

Ruff passed on the changed Python files. Python compilation passed for `room_designer.py`, `main.py`, and `integration`. `git diff --check` passed.

The full repository regression suite was not run, as required by the implementation task.
