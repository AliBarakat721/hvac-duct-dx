# P6.2-B — Supply + Return Physical Circuit Pairing

## Purpose

P6.2-A established the automated RETURN critical-path workflow. P6.2-B must connect the independently calculated SUPPLY and RETURN sides into physically valid complete fan circuits. This is required before treating a COMPLETE fan pressure budget as meaningful.

## Verified implementation gap

- The engineering orchestrator currently calculates one DuctNetwork at a time and emits one SUPPLY or RETURN fan result.
- The fan engine's current COMPLETE behavior independently selects the maximum SUPPLY path and maximum RETURN path, then adds those maxima. If the governing paths belong to different rooms, this combines unrelated terminal branches.
- DuctTerminal.room_id is available, and the project integration layer maintains canonical ROOM_TERMINAL, TERMINAL_NETWORK, and ROOM_NETWORK relationships. The canonical project room identity is project_room_id / relationship room_id.

## Physical circuit model

For a room served by one declared system and fan:

1. Each SUPPLY terminal path is a candidate from the supply fan boundary to that terminal.
2. Each RETURN terminal path is a candidate from its return grille toward the return fan boundary.
3. Multiple terminals on the same side in one room are parallel alternatives. Select the governing SUPPLY path and governing RETURN path within that room; do not add their parallel branch losses.
4. A complete room circuit pairs the governing SUPPLY and RETURN paths only when both resolve to the same canonical project room, system, and fan.
5. The room circuit pressure requirement is the sum of its paired SUPPLY and RETURN path losses.
6. Rooms served by the same fan are parallel room circuits. Select the highest complete paired room-circuit loss. Do not add the global maximum SUPPLY loss from one room to the global maximum RETURN loss from another room.
7. Shared trunks may appear in candidate path traces for different rooms, but only the selected governing circuit contributes to the final total. No parallel branch losses are summed as series losses.

This policy must be checked against independent hand calculations and documented topology assumptions before it is treated as an engineering acceptance rule.

## Canonical identity and fail-closed rules

- Resolve room identity from current authoritative project relationships, not names, list positions, geometry proximity, or a terminal's unverified free-text field.
- Preserve the existing indoor_unit_id, project_room_id, system, terminal, and network identities. Do not create a parallel room or relationship registry.
- Require explicit and unambiguous terminal-to-network and terminal-to-room relationships on both sides.
- Require supply and return networks to resolve to the same declared system and fan.
- Keep supply and return airflow independently calculated. Never infer return airflow from supply airflow.
- Missing side, room mapping, fan identity, stale relationship, duplicate assignment, invalid topology, or missing terminal pressure loss blocks a complete circuit result.
- Missing pressure losses remain unknown (None); they are never replaced with zero.
- Preserve path segment IDs, actual segment airflow, terminal pressure loss, units, and provenance.

## Implementation sequence

1. Audit current project relationship resolution and identify the authoritative path from each terminal to canonical project_room_id, system, and fan.
2. Add a typed system-level input/result contract for one paired supply/return network set.
3. Expose all terminal path results from the existing critical-path analysis without duplicating duct sizing or pressure formulas.
4. Pair terminal paths by canonical room/system/fan identity and derive room-level governing side paths.
5. Update COMPLETE fan pressure calculation to select the governing paired room circuit rather than independently adding unrelated global side maxima.
6. Integrate the paired workflow into Automated Duct Design and the project UI/result snapshot.
7. Add independent hand-calculated benchmarks and negative tests for stale, missing, duplicate, and ambiguous relationships.
8. Run full Python 3.11/3.12 CI, Ruff, build/package checks, and GUI workflow tests on the exact PR head.

## Acceptance fixtures

- Same room has both sides; verify paired series pressure.
- SUPPLY maximum occurs in room A while RETURN maximum occurs in room B; verify the engine selects the maximum valid same-room paired circuit instead of adding those unrelated maxima.
- Multiple supply terminals and multiple return grilles in one room; verify parallel alternatives are handled without summation.
- Shared supply and return trunks; verify airflow basis and no duplicate series counting.
- Unequal supply and return design airflows; verify both remain independently sourced and validated.
- Missing side, missing terminal loss, missing room mapping, stale relationship, duplicate terminal mapping, and mismatched system/fan; verify fail-closed status and diagnostics.

## Explicit exclusions

P6.2-B does not establish complete fan-boundary inventory, authoritative FESP, manufacturer operating-point verification, final PASS/FAIL engineering acceptance, 3D coordination, or construction approval. P6.1 routing/CAD behavior remains unchanged.