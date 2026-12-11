# P2 HVAC CAD Integration Plan

**Status:** P2 Slices 1.3, 1.4, 2, 3, 4, 5, and 6 are complete and published on `feature/unified-hvac-project`. Slice 6 adds end-to-end acceptance coverage for the existing CAD adapter, canonical registry, persistence boundary, validator, App project lifecycle, and Qt diagnostics surface.

**Baseline:** P1 Persistent Entity Identity is complete on `feature/unified-hvac-project` at commit `5eb9f7c871d02717809deb9cfdc49fda5a2dc64e`. Subsequent P2 work remains on this feature branch.

## 1. Phase naming and intent

This repository uses “Phase 2” in two different ways:

1. **Engineering Phase 2 — Connected duct network.** This is already implemented in `duct_design/network/`, including typed nodes, directed segments, terminals, topology, validation, airflow aggregation, and sizing integration.
2. **Master-plan P2 — Unified project model and relationships.** This is the intended next phase. It formalizes relationships among canonical rooms, Indoor Units, Outdoor Units, terminals, duct networks, and imported CAD entities, then makes those relationships persistent, validated, reconstructible, and reviewable.

P2 therefore extends the existing integration architecture. It must not rebuild, fork, or rename the connected network engine.

## 2. Objectives

P2 will provide one explicit, project-level relationship contract that connects existing entities without merging their ownership responsibilities. It will:

- represent relationships between canonical project rooms, Indoor Units, Outdoor Units, CAD terminals, duct terminals, network nodes, network segments, networks, and source CAD handles;
- persist explicit CAD assignments, terminal mappings, network references, geometry signatures, and relationship provenance;
- validate referential integrity and cross-entity consistency before engineering calculation;
- reconstruct the same relationship state after save/reload without creating duplicate rooms, equipment, CAD entities, or network objects;
- integrate the existing CAD mapping output with the canonical `ProjectRoomService` registry and existing network topology;
- expose relationship state and diagnostics in the existing CAD workflow, without introducing a second drawing editor or a new source of truth.

## 3. Ownership boundaries and invariants

The following boundaries remain authoritative:

| Concern | Existing owner | P2 rule |
|---|---|---|
| Room geometry and room-local placements | Room Designer / `Room` | Reference rooms by canonical `project_room_id`; do not copy room geometry into the relationship registry as an editable parallel model. |
| Canonical project room identity and readiness | `ProjectRoomService` | Relationship validation consumes registry IDs and current geometry revisions; names and source handles are never positional keys. |
| Indoor Unit identity | P1 entity identity and room payload | Use stable `indoor_unit_id`; never identify a unit by list position or display label. |
| Outdoor Units | `project_components.py` | Keep project-level placement and Indoor Unit references; P2 adds cross-domain relationship checks but does not move Outdoor Units into rooms. |
| CAD geometry and source handles | `duct_design.cad` import models | Preserve source handles and geometry signatures; CAD entities remain geometry/provenance records, not inferred engineering objects. |
| CAD-to-network conversion | `duct_design.cad.mapping` | Continue requiring explicit direction, explicit terminal coordinates, explicit root, and endpoint-tolerance validation. |
| Duct network topology and calculations | `duct_design/network` | Reuse `DuctNetwork`, topology indexes, validation, and calculation results. Do not duplicate sizing or topology logic. |
| UI presentation | `CadIntegrationPage` and existing project shell | Add relationship review and diagnostics only; do not create a new CAD drawing canvas. |

Core invariants:

- A relationship is valid only when every referenced entity exists in the same project context and has the expected type/system.
- Visual touching, proximity, matching display names, or list position never establishes engineering connectivity.
- A CAD handle is a source reference, not a canonical project identity.
- A geometry signature change makes affected assignments stale and blocks calculation until explicitly reviewed or resolved.
- Relationship refresh is deterministic and idempotent: repeating import/merge/reload must not duplicate entities or reorder canonical IDs.
- Legacy files without P2 relationship data remain loadable and retain their existing behavior.

## 4. Proposed relationship contract

Introduce a typed, serializable relationship payload under the existing `engineering_data` container. The exact module and field names should be finalized during implementation, but the contract should be versioned independently from the outer project schema where practical.

Suggested shape:

```json
{
  "contract": "project-relationships/v1",
  "project_key": "...",
  "relationships": [
    {
      "relationship_id": "room_terminal:…",
      "relationship_type": "room_terminal",
      "status": "resolved",
      "source": "manual",
      "actor": "Ali",
      "reason": "Room Designer placement confirmed",
      "room_id": "ROOM-1",
      "system_id": "SYSTEM-1",
      "terminal_id": "T1",
      "air_terminal_id": "DIFFUSER-ID-1",
      "air_terminal_kind": "diffuser",
      "cad_handle": null,
      "stale_reasons": [],
      "metadata": {}
    }
  ],
  "diagnostics": []
}
```

The implementation uses typed records rather than passing unvalidated dictionaries between services. A relationship record supports only the applicable identifiers for its relationship type, with explicit validation for required and mutually exclusive fields. For `room_terminal`, `cad_handle` is optional and is only a source reference when present; Room Designer placements use `air_terminal_id` and `air_terminal_kind` (`diffuser` or `return_grille`). The physical link is `air terminal → terminal → node → segment`: `ROOM_TERMINAL` links the physical air terminal to `terminal_id`, and `TERMINAL_NETWORK` links that shared terminal ID to a node/network. `system_id` identifies the active system scope and is required for `room_indoor_unit`, `outdoor_indoor_unit`, `room_terminal`, and `room_network`; it is optional for `terminal_network`, `cad_segment_network`, and `cad_entity_assignment`. `source_system_id` is imported-source provenance only. The supported relationships are:

- `room_indoor_unit` — canonical room to stable Indoor Unit;

`ROOM_INDOOR_UNIT` is a room-scoped assignment: one Indoor Unit may serve multiple rooms within the same system. The uniqueness key is `(room_id, indoor_unit_id, system_id)`; the same unit ID remains globally owned by one system and must not be duplicated within a single room.
- `outdoor_indoor_unit` — Outdoor Unit component to stable Indoor Unit;
- `room_terminal` — canonical room to a diffuser/return terminal and its CAD source assignment;
- `terminal_network` — CAD terminal to `DuctTerminal`, network, and node;
- `cad_segment_network` — CAD source handles to directed network segments;
- `room_network` — room-level participation in a specific network, derived only from explicit terminal relationships;
- `cad_entity_assignment` — source-handle assignment/provenance for terminals, rooms, or duct segments.

A relationship registry/index should provide deterministic lookup by each stable key, while retaining the original records for persistence and audit. Index construction must reject duplicate relationship IDs and conflicting ownership rather than silently selecting one row.

Semantic exclusivity is enforced regardless of relationship status:

| Relationship type | Exclusive identity key(s) |
|---|---|
| `room_indoor_unit` | `room_id`, `indoor_unit_id`, `system_id` |
| `outdoor_indoor_unit` | `indoor_unit_id` |
| `room_terminal` | (`air_terminal_id`, `air_terminal_kind`); separately `terminal_id` |
| `terminal_network` | `terminal_id` |
| `cad_segment_network` | each `segment_id`; separately `cad_handle` |
| `room_network` | (`room_id`, `network_id`) |
| `cad_entity_assignment` | `cad_handle` |

Deterministic IDs can be created with `ProjectRelationship.create(...)` or `derive_relationship_id(...)`; explicit IDs remain supported. Registries expose immutable-style `with_relationship`, `with_replaced`, `without`, `with_status`, and `with_diagnostics` operations. Every operation returns a new fully validated registry; replacement is the path for changing an existing semantic assignment. Resolving a non-resolved relationship requires an actor and reason.

### Contract fields and provenance

Each relationship distinguishes:

- canonical IDs: `room_id`, `indoor_unit_id`, `component_id`, `air_terminal_id`, `terminal_id`, `network_id`, `node_id`, and `segment_ids`;
- source identifiers: optional CAD `cad_handle`, `imported_room_id`, and provenance-only `source_system_id`;
- geometry/revision data: entity geometry signature, room geometry revision, mapping revision, and optional import fingerprint;
- relationship provenance: manual/automatic source, actor/reason where available, creation/update metadata, and current status;
- diagnostics/staleness: stable diagnostic code, severity, affected identifier, and whether explicit user review is required.

The contract must not turn a calculation snapshot into the editable source model. Existing `CadImport`, mapping JSON, network snapshots, room registry, and project components remain separate persisted artifacts; the relationship payload references them.

## 5. Implementation slices

### Slice 1 — Relationship contract and typed persistence payload — implemented

### Slice 1.1 — Relationship contract corrections — complete

### Slice 1.2 — Relationship contract hardening — complete

This follow-up hardens the pre-persistence contract without changing its version:

- rejects string-like and non-array `segment_ids` / `stale_reasons` values;
- makes each segment ID exclusive across networks and reports both conflicting IDs and the segment;
- requires explicit `status` and `source` in deserialized relationship payloads;
- validates `project_key` as `str | None` and preserves non-blank values exactly;
- exposes metadata as an immutable mapping while serializing detached plain dictionaries;
- removes diagnostics attached to a relationship when that relationship is removed.

### Slice 1.3 — Relationship contract hardening — complete

The typed contract now recursively freezes JSON metadata mappings and arrays, rejects cyclic, unsupported, and non-finite values, and returns detached JSON-compatible data from `to_dict()`. Deterministic relationship IDs require the explicit identity fields defined for their relationship type; incomplete or extra keys and blank identifiers are rejected. Segment-set identity is independent of input order. Focused regression coverage passes (85 tests). Commit `ce5af30ab3afba153ec03e0ddefcc222d3a35449` was pushed to `origin/feature/unified-hvac-project`, and the remote branch SHA was verified to match.

### Slice 1.4 — Relationship status history — complete

Each actual transition appends an immutable event with relationship ID, prior/new status, UTC-aware timestamp, optional actor/reason, and relevant stale reasons. Same-status calls are idempotent and append no event; leaving a status and later returning to it records each real transition. Existing resolution actor/reason requirements remain enforced. Transition provenance is stored in history while the relationship's original actor/reason remain unchanged. History chains and timestamps are validated, serialization is deterministic, missing legacy history defaults to empty, and malformed supplied history is rejected. Focused contract coverage passes (92 tests). Commit `70e4a0021e9a145e055daa3d9192bcb2641fdf8f` was pushed to `origin/feature/unified-hvac-project`, and the remote SHA was verified to match.

#### Persistence prerequisite

Slice 4 must persist and restore each relationship's immutable status-history array alongside the current status and provenance.

Define the typed relationship records, relationship status/source enums, serialization/deserialization, contract version, and deterministic ordering rules. This slice defines the payload for later additive persistence under `engineering_data`; it does not yet wire the registry into project save/load, preserving the existing CAD, room-engineering, unified-room-registry, and project-components payloads.

Deliverables:

- typed relationship model and registry/index;
- strict validation for IDs, relationship types, status, provenance, signatures, and project/system scope;
- `to_dict()`/`from_dict()` round-trip behavior;
- explicit empty/default behavior for legacy documents.

### Slice 2 — Referential-integrity and cross-entity validator

Build a pure-Python validator that consumes the canonical room registry, project components, CAD import/mapping state, and existing `DuctNetwork` objects. It should return structured diagnostics rather than raising for ordinary review findings; malformed persistence payloads may continue to raise `ProjectFileError` at the document boundary.

Validation should cover:

- unknown room, Indoor Unit, Outdoor Unit, network, terminal, node, segment, or CAD handle;
- duplicate IDs and duplicate/conflicting relationships;
- room/system/project mismatches;
- terminal room IDs that are absent, ambiguous, stale, or not ready for calculation;
- CAD assignment geometry signatures that no longer match the imported entity;
- CAD terminal category/network-type mismatches;
- endpoint/root/tolerance failures delegated to or normalized from existing CAD diagnostics;
- terminal-to-node and node-to-segment inconsistencies against existing topology;
- disconnected networks, missing terminal paths, invalid direction, and other existing network validation failures;
- Indoor/Outdoor Unit references that violate the P1 project-wide identity rules.

The validator must not infer a missing relationship. It should report `unresolved`, `ambiguous`, `stale`, or `invalid` states with actionable codes.

#### Slice 2 implementation checkpoint

`integration/referential_integrity.py` now provides the read-only `validate_project_relationships()` API and immutable diagnostic/report records. It consumes canonical rooms from `ProjectRoomService` or `ProjectRoom` snapshots, Room Designer layout snapshots keyed by system, Outdoor Unit components from the existing project-components payload, scoped CAD imports, and existing `DuctNetwork` records. It avoids importing the Qt-heavy Room Designer module.

The validator checks canonical room and system ownership, diffuser/return identity and ownership, Indoor/Outdoor Unit references, CAD handle scope and geometry signatures, and network/node/segment/terminal ownership. It delegates structural topology checks to `validate_network()`, reports duplicate semantic relationships and ambiguous snapshots, and sorts findings independently of input ordering. It builds temporary indexes only; validation does not mutate authoritative state.

`tests/test_p2_referential_integrity.py` covers valid cross-system graphs, missing and cross-system references, stale CAD geometry, duplicate IDs and scopes, network topology, scoped validation, deterministic findings, and read-only behavior. The focused validator suite passes (15 tests); the selected relationship, P1 identity, room, persistence, network, CAD workflow, and validator regression command passes (196 tests). Commit `abf7b3941e16693c06c72fabf8b5bf62b8181424` published the validator, tests, and plan update; the remote SHA matched after fetch.

### Slice 3 — CAD assignment and network integration adapters

Adapt the current `CadIntegrationPage`/CAD workflow output into the relationship contract. Reuse `CadDiffuserAssignment`, `CadRoomMatch`, `CadNetworkMapping`, `build_network_from_cad()`, and existing geometry-signature behavior.

The adapter should:

- map explicit CAD terminal assignments to canonical room IDs only after an explicit room match;
- associate generated `DuctTerminal` records with their source terminal mapping and CAD handle;
- associate network segments with the source CAD segment handles without treating handles as new entity IDs;
- retain manual assignments when automatic re-import changes suggestions;
- mark missing or changed source entities stale and block calculation until reviewed;
- produce one canonical relationship set for the current project state.

No proximity search, nearest-room inference, implicit root selection, or automatic direction inference is permitted.

#### Slice 3 implementation checkpoint

`integration/cad_relationship_adapters.py` now provides a Qt-independent,
atomic adapter around `build_network_from_cad()`. It requires explicit drawing,
session, revision, source-handle, canonical room, terminal, and terminal-
placement identities; emits canonical room-terminal, terminal-network, and
CAD-segment-network relationships; preserves the generated `DuctNetwork` as
the existing network owner; and rejects invalid or ambiguous mappings before
returning a registry. Repeated imports are deterministic and idempotent.

Source fingerprint and geometry changes produce stale relationships with
immutable status-history transitions. Missing source mappings remain in the
registry as stale records rather than being silently deleted. Commit
`176a85cb05696075daadae8624f19c57d6bfa76e` published the adapter and focused
tests. The focused adapter and selected P2/CAD/network/persistence regression
command passed 170 tests. Ruff, formatting, compilation, and `git diff --check`
also passed.

Known limitation: Slice 3 exposes the pure adapter API but does not yet wire
the relationship registry into save/reload, the Qt review surface, or the
application's existing CAD page lifecycle. Those are Slice 4 and Slice 5 work.

### Slice 4 — Save/reload reconstruction, migration, and idempotence

Integrate relationship persistence with `project_persistence.py` using the existing validate → migrate → restore boundary. Prefer an additive relationship contract that can be absent from legacy files; do not require old projects to invent relationships from names or geometry.

Migration rules:

- legacy projects without the relationship key restore an empty/unresolved relationship registry and retain current CAD/network behavior;
- existing `engineering_data.cad` and room registry data remain unchanged unless a relationship payload is explicitly present;
- P1 Indoor Unit IDs and Outdoor Unit references continue to be normalized and validated first;
- migration is deterministic and idempotent; a second migration produces the same relationship payload and diagnostics;
- save/reload reconstructs indexes from persisted records rather than appending to existing runtime collections;
- repeated CAD refresh/re-import merges by stable IDs/handles and signatures, never by list position;
- stale geometry or missing source entities remain visible as review findings rather than being silently deleted.

A project-load rollback boundary must remain intact: if the relationship payload is malformed or violates document-level requirements, opening the project must fail without partially mutating application state.

#### Slice 4 implementation checkpoint

The optional `engineering_data.project_relationships` payload is now validated
through `ProjectRelationshipRegistry.from_dict()` at the existing project
document boundary and restored through `restore_project_relationships()`. The
existing additive schema policy is preserved: schema version remains 8, legacy
documents without relationship data restore an empty registry, and malformed
relationship payloads fail before runtime state is restored. Save remains
atomic through the existing temporary-file and replace flow.

The implementation was published in `420a0f4a44325acc0630fb1a021111513d4f2dc8`
and a follow-up formatting cleanup was published in
`7900292f7c8de416dd7b86c7df8e7692dcdccf03`. The focused persistence, CAD,
relationship, referential-integrity, network, and migration command passed 173
tests. Ruff, compilation, and `git diff --check` passed.

Known limitation: Slice 4 provided persistence validation and restoration but
did not yet connect the restored registry to the application shell or expose
relationship diagnostics in the Qt UI. Slice 5 adds that integration.

### Slice 5 — Relationship review and diagnostics UI — implemented

The existing `CadIntegrationPage` now contains a compact, read-only relationship health panel. It shows:

- counts of resolved, stale, unresolved, ambiguous, and invalid relationships;
- canonical room, Indoor Unit, Outdoor Unit, terminal, network, and CAD handle references for selected findings;
- severity and category counts with filters;
- the validator's machine-readable diagnostic code, message, canonical IDs, provenance, and remediation;
- an explicit Validate / Refresh action that re-runs the existing validator without repair.

`App` now owns the canonical `ProjectRelationshipRegistry`, persists it through the existing additive `engineering_data.project_relationships` payload, restores it inside the staged project-open transaction, and restores it during rollback. The panel receives validator inputs from `ProjectRoomService`, existing project components, cart room snapshots, and the current CAD-owned network. It does not create a second relationship model or mutate the registry, status history, identities, CAD mappings, or persistence data.

The UI does not duplicate room geometry, equipment placement, or network editing. It does not claim that a drawing symbol itself proves airflow, connectivity, or engineering approval. When a persisted relationship references a CAD drawing that is not currently loaded, the validator reports the existing CAD-scope diagnostic; the UI does not fabricate a drawing context.

Focused coverage is in `tests/test_p2_relationship_diagnostics.py` for category mapping, canonical codes/IDs, empty clean state, read-only table behavior, and registry immutability. The focused diagnostics, validator, and persistence command passed 26 tests with Qt enabled offscreen. The selected P2 regression suite passed 129 tests. A complete repository collection was attempted but stopped at 23 unrelated missing-dependency errors for PySide6, ezdxf, and networkx. Ruff lint, new-file formatting checks, compilation, and `git diff --check` passed; legacy formatting drift in `main.py` and `duct_design/cad/qt_page.py` was left untouched. Implementation commit: `2b11f45`.

### Slice 6 — End-to-end tests and regression verification

Slice 6 is complete. `tests/test_p2_slice6_acceptance.py` verifies a multi-room, multi-terminal CAD relationship graph through the existing adapter, canonical registry, status history, provenance, schema-8 save/open boundary, restoration, referential-integrity validation, malformed-payload rejection, App project switching, failed-open rollback, and deterministic project isolation. Existing diagnostics widget tests and the complete repository suite provide the Qt and regression coverage.

The focused Slice 6 module passes 4 tests. The focused P2, persistence, CAD, room lifecycle, and network suite passes 195 baseline tests, and the complete repository suite passes 1,169 tests with 6 documented skips and 3 deprecation warnings. Ruff, repository-source compilation, and `git diff --check` pass.

The acceptance fixture enters at the explicit `CadImport` adapter boundary. It does not claim manual visual verification or replace live DXF parsing with a mock. The full repository CAD workflow tests remain part of regression evidence; a manual visual review of the multi-room CAD UI remains outside this headless acceptance run.

## 6. Acceptance test matrix

### Valid relationship paths

- Canonical room → explicit CAD diffuser/return assignment → `DuctTerminal` → terminal node → directed segment path resolves successfully.
- Canonical room → stable Indoor Unit → valid Outdoor Unit reference resolves successfully.
- Supply network uses source-to-terminal direction; return network uses explicit grille-to-sink direction.
- Multiple terminals in one room remain separate relationships and preserve their individual CAD handles and terminal IDs.
- Reconstructed indexes return the same records in deterministic order after save/reload.

### Rejection and diagnostic cases

- Unknown room, Indoor Unit, Outdoor Unit, network, terminal, node, segment, or CAD handle.
- Duplicate relationship IDs, duplicate canonical IDs, and two incompatible relationships claiming the same exclusive assignment.
- CAD room match is ambiguous, unmatched, or based only on a display name without explicit confirmation.
- Terminal has no room when a room relationship is required, or references a room from another system/project.
- CAD entity is missing after re-import.
- CAD geometry signature changed since a manual assignment was saved.
- Invalid CAD units, invalid endpoint tolerance, unconnected root, ambiguous endpoint cluster, or terminal outside endpoint tolerance.
- Terminal category does not match the network type or mapped layer.
- Network topology is disconnected, cyclic, has unknown references, or fails existing validation.
- Existing P1-invalid Outdoor Unit references and project-wide duplicate Indoor Unit IDs.

### Persistence and compatibility

- P2 relationship data survives save/reload with stable IDs, signatures, status, and diagnostics.
- Migrating the same document twice is idempotent.
- Repeated CAD refresh/re-import is idempotent and does not duplicate relationships or entities.
- Legacy schema-v8 projects with no relationship data still load and preserve their prior room, component, CAD, and network behavior.
- A malformed relationship payload fails within the existing project validation boundary without leaving partial runtime state.
- Unknown optional fields remain tolerated according to current persistence policy.

### Quality gates

Run the focused P2 tests, the existing CAD/network/project persistence suites, and the complete pytest suite. Also run Ruff with the repository configuration, Python compilation, and `git diff --check`. The implementation is not ready for acceptance if existing P1 or legacy persistence behavior regresses.

## 7. Non-goals

P2 will not:

- replace or redesign `duct_design/network`;
- reimplement duct sizing, airflow aggregation, pressure analysis, balancing, or fitting-loss formulas;
- add native DWG parsing;
- infer connectivity from proximity, visual touching, nearest-neighbor matching, display names, or list positions;
- create a second room/equipment/network model;
- build a full Outdoor Unit drag canvas;
- make CAD symbols or geometry imply engineering approval;
- introduce a general automatic dependency graph for every derived calculation;
- change the existing single-source-of-truth project workflow;
- claim construction, commissioning, ADPI, manufacturer selection, or field-balancing compliance.

## 8. Risks and mitigations

| Risk | Mitigation |
|---|---|
| A new registry becomes a parallel source of truth | Store references and provenance only; reconstruct indexes from authoritative room, component, CAD, and network payloads. |
| Legacy projects are forced into guessed relationships | Treat absent relationships as empty/unresolved; require explicit user confirmation for new links. |
| CAD re-import silently moves manual assignments | Reuse existing merge/signature logic and preserve missing/changed manual rows as blocking diagnostics. |
| Network model is duplicated in integration code | Use adapters around `DuctNetwork`, topology, and validation; do not define replacement node/segment classes. |
| Display names appear to work in simple fixtures | Test renamed, reordered, duplicate, ambiguous, and cross-system rooms; require canonical IDs. |
| UI review becomes a hidden editor | Make the P2 surface read-only/diagnostic and direct changes back to existing mapping and room workflows. |
| Persistence migration mutates runtime state partially | Keep validation and reconstruction detached until the whole document passes, matching the current load rollback boundary. |

## 9. Recommended implementation order and approval gate

Implement in the following order: contract/types, validator, pure adapters, persistence integration/migration, UI diagnostics, then end-to-end and regression tests. Each slice should remain independently testable and should preserve the existing CAD/network behavior.

**Slices 1.2, 1.3, 1.4, 2, 3, and 4 are complete and published.** The current execution is authorized to implement slices 5–6 in order, publishing each separately. The next slice is relationship review and diagnostics UI; end-to-end work must not begin until Slice 5 is remotely verified.
