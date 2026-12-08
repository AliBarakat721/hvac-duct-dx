# P3 HAP-to-ProjectRoom synchronization

## Purpose

HAP engineering rooms now synchronize with existing canonical `ProjectRoom` records through explicit mappings. `ProjectRoom.project_room_id` remains the only canonical room identity. HAP names, list positions, room numbers, and geometry are not identity rules.

The synchronization entry point is `integration.synchronize_hap_rooms()`. It accepts a `HapRoomSynchronizationRequest` containing the current `RoomEngineering` records, an explicit `HapRoomMapping` for each mapped source room, the HAP `source_identity`, and the source revision.

## Mapping record

Each mapping carries:

- `source_room_id`: the stable HAP room identifier. The adapter uses `RoomEngineering.room_id`, or the existing `extraction_metadata.hap_source_identity` when present.
- `project_room_id`: the existing canonical room ID.
- `source_project_id`: an optional project/source context identifier.
- `source_revision`: the HAP import revision.
- `source_fingerprint`: an optional caller-supplied fingerprint. If omitted, the adapter computes one from engineering inputs.
- `actor` and `reason`: audit fields required by the existing `ProjectRoomService.confirm_source_mapping()` contract.

The service rejects missing identifiers, unknown canonical references, cross-system mappings, cross-project mappings, duplicate source IDs, and attempts to map multiple HAP rooms to one canonical room.

## Synchronization behavior

The operation validates all mappings before changing the registry. If a later confirmation fails, the prior registry payload is restored, so no partial synchronization remains.

A repeated synchronization with the same source identity, fingerprint, and revision is a no-op. A changed fingerprint updates the engineering snapshot but marks the HAP mapping and canonical dependency state stale. The mapping remains available for review and explicit revalidation. A HAP room that is absent from a later revision is marked stale as unavailable. A current HAP room without an explicit mapping is retained as an unresolved diagnostic; it does not create a canonical room or establish an implicit association.

HAP engineering data is stored through the existing canonical relationship fields. The service records the HAP mapping, engineering snapshot, provenance, source revision, source fingerprint, and dependency state. Canonical geometry is never replaced by HAP data.

## Persistence and compatibility

The existing `ProjectRoomService.to_dict()` and `restore_dict()` payload remains the persistence boundary. Restore validation now rejects incomplete HAP mappings, invalid mapping statuses, duplicate confirmed HAP source IDs, and persisted HAP project references that do not match the active project context. Validation occurs before active registry replacement, preserving atomic restore behavior.

Legacy HAP mappings containing only `source_id` and `status` continue to restore. They do not receive invented source fingerprints or canonical IDs. Existing CAD mappings remain in the same `source_mappings` object and are preserved when HAP data is synchronized.

## Existing HAP workflow boundary

`integration.hap_import_lifecycle.reconcile_hap_import()` remains responsible for comparing HAP import revisions and identifying added, removed, modified, renamed, and duplicate HAP records. The new synchronization service is the explicit mapping and canonical persistence boundary. No HAP file format or UI workflow was replaced, and no broad UI refactor was added in this slice.
