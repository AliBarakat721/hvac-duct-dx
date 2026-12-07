"""Revision-aware HAP import reconciliation and approval invalidation."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Mapping


def source_identity(path: str | Path | None, text: str) -> tuple[str, str]:
    """Return ``(display_name, sha256)`` for the imported source.

    The desktop extractor supplies both a path and extracted text. Prefer the
    original file bytes so two files with the same name cannot share identity;
    fall back to extracted text for manual/unsaved imports.
    """
    candidate = Path(path) if path else None
    if candidate is not None and candidate.is_file():
        name = candidate.name
        digest = sha256(candidate.read_bytes()).hexdigest()
    else:
        name = candidate.name if candidate is not None else "HAP report"
        digest = sha256((text or "").encode("utf-8")).hexdigest()
    return name, digest


def _room_fingerprint(room: Mapping[str, Any]) -> str:
    """Fingerprint engineering inputs, excluding source-location metadata."""
    data = deepcopy(dict(room))
    data.pop("source_report", None)
    metadata = data.get("extraction_metadata")
    if isinstance(metadata, dict):
        data["extraction_metadata"] = {
            key: value for key, value in metadata.items()
            if key not in {"source_identity", "import_revision"}
        }
    return sha256(json.dumps(data, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _room_index(payload: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not isinstance(payload, Mapping):
        return {}
    return {
        str(room.get("room_id")): dict(room)
        for room in payload.get("rooms", [])
        if isinstance(room, Mapping) and room.get("room_id")
    }


def reconcile_hap_import(
    service,
    previous_result: Mapping[str, Any] | None,
    current_result: Mapping[str, Any],
    *,
    filename: str,
    sha256_digest: str,
    import_revision: int,
) -> dict[str, Any]:
    """Reconcile one import and invalidate affected canonical relationships.

    The function is deliberately UI-independent so the lifecycle can be
    covered with deterministic tests and reused by non-Qt import paths.
    """
    previous = _room_index(previous_result)
    current = _room_index(current_result)
    added = sorted(set(current) - set(previous))
    removed = sorted(set(previous) - set(current))
    rename_pairs = []
    unmatched_added = set(added)
    unmatched_removed = set(removed)
    for old_id in removed:
        old_room = previous[old_id]
        candidates = [new_id for new_id in unmatched_added
                      if current[new_id].get("system_id") == old_room.get("system_id")
                      and current[new_id].get("zone_id") == old_room.get("zone_id")
                      and current[new_id].get("zone_id")]
        if len(candidates) == 1:
            new_id = candidates[0]
            rename_pairs.append((old_id, new_id))
            unmatched_removed.discard(old_id)
            unmatched_added.discard(new_id)
    added = sorted(unmatched_added)
    removed = sorted(unmatched_removed)
    modified = sorted(
        room_id for room_id in set(previous) & set(current)
        if _room_fingerprint(previous[room_id]) != _room_fingerprint(current[room_id])
    )
    renamed = sorted({old_id for old_id, _ in rename_pairs} | {
        room_id for room_id in modified
        if previous[room_id].get("room_name") != current[room_id].get("room_name")
    })

    changed_ids = set(removed) | set(modified) | set(renamed)
    invalidated = []
    for canonical in service.list_all_rooms():
        relationship = service.relationship(canonical.room_id)
        mapping = (relationship.get("source_mappings") or {}).get("hap", {})
        source_id = str(mapping.get("source_id") or "")
        if source_id not in changed_ids:
            continue
        if source_id in removed:
            reason = f"HAP room {source_id} was removed in import revision {import_revision}."
        elif source_id in renamed:
            reason = f"HAP room {source_id} was renamed in import revision {import_revision}."
        else:
            reason = f"HAP engineering inputs changed in import revision {import_revision}."
        service.invalidate_source_dependency(
            canonical.room_id, reason=reason, source_identity=f"{filename}#{sha256_digest}",
            import_revision=import_revision,
        )
        invalidated.append(canonical.room_id)

    return {
        "import_revision": int(import_revision),
        "source_filename": filename,
        "source_sha256": sha256_digest,
        "source_identity": f"{filename}#{sha256_digest}",
        "imported_at_utc": datetime.now(timezone.utc).isoformat(),
        "added_room_ids": added,
        "modified_room_ids": modified,
        "renamed_room_ids": renamed,
        "rename_pairs": [list(pair) for pair in rename_pairs],
        "removed_room_ids": removed,
        "invalidated_canonical_room_ids": sorted(invalidated),
    }
