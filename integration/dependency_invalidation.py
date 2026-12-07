"""Unified dependency/result validity contracts for the HVAC Duct DX project.

The contract is intentionally JSON-shaped so it can be embedded in existing
project-room relationships and project engineering snapshots without breaking
older files.  A result is current only when its own fingerprint and every
recorded upstream revision still match the current dependency graph.
"""
from __future__ import annotations

from copy import deepcopy
from enum import StrEnum
from hashlib import sha256
import json
from typing import Any, Mapping


class DependencyStatus(StrEnum):
    CURRENT = "CURRENT"
    STALE = "STALE"
    INVALID = "INVALID"
    BLOCKED = "BLOCKED"
    NOT_CHECKED = "NOT_CHECKED"
    REVALIDATION_FAILED = "REVALIDATION_FAILED"


DEPENDENCY_KINDS = ("geometry", "hap", "approval", "equipment", "diffuser", "duct", "report")


def fingerprint(value: Any) -> str:
    """Return a deterministic SHA-256 fingerprint for JSON-compatible values."""
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return sha256(encoded.encode("utf-8")).hexdigest()


def dependency_record(
    kind: str,
    *,
    status: DependencyStatus | str = DependencyStatus.NOT_CHECKED,
    revision: int = 0,
    input_fingerprint: str | None = None,
    result_fingerprint: str | None = None,
    reason: str | None = None,
    upstream: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    """Build the stable persisted shape for one dependency or result."""
    if kind not in DEPENDENCY_KINDS:
        raise ValueError(f"Unsupported dependency kind: {kind!r}")
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 0:
        raise ValueError("dependency revision must be a non-negative integer")
    return {
        "kind": kind,
        "status": str(status),
        "revision": revision,
        "input_fingerprint": input_fingerprint,
        "result_fingerprint": result_fingerprint,
        "reason": reason,
        "upstream": {str(key): int(value) for key, value in (upstream or {}).items()},
    }


def default_dependency_graph() -> dict[str, dict[str, Any]]:
    """Return a new graph with all seven F5 nodes explicitly represented."""
    return {kind: dependency_record(kind) for kind in DEPENDENCY_KINDS}


def _status(record: Mapping[str, Any] | None) -> str:
    return str((record or {}).get("status") or DependencyStatus.NOT_CHECKED)


def invalidate_downstream(
    graph: Mapping[str, Mapping[str, Any]],
    source: str,
    *,
    reason: str,
    source_revision: int | None = None,
) -> dict[str, dict[str, Any]]:
    """Invalidate source and all downstream nodes, preserving old evidence."""
    if source not in DEPENDENCY_KINDS:
        raise ValueError(f"Unsupported dependency kind: {source!r}")
    result = {kind: deepcopy(dict(record)) for kind, record in graph.items()}
    for kind in DEPENDENCY_KINDS:
        result.setdefault(kind, dependency_record(kind))
    index = DEPENDENCY_KINDS.index(source)
    revision = int(source_revision if source_revision is not None else result[source].get("revision", 0))
    result[source]["revision"] = revision
    # A changed source revision is itself the current source; the old
    # downstream decisions are what become stale or blocked.
    result[source]["status"] = DependencyStatus.CURRENT
    result[source]["reason"] = None
    for kind in DEPENDENCY_KINDS[index + 1:]:
        current = result[kind]
        current["status"] = DependencyStatus.BLOCKED if kind == "approval" and source != "geometry" else DependencyStatus.STALE
        current["reason"] = str(reason)
        current["upstream"] = {**dict(current.get("upstream") or {}), source: revision}
    return result


def mark_current(
    graph: Mapping[str, Mapping[str, Any]],
    kind: str,
    *,
    revision: int,
    input_value: Any = None,
    result_value: Any = None,
    upstream: Mapping[str, int] | None = None,
) -> dict[str, dict[str, Any]]:
    """Mark one node current with auditable fingerprints and upstream revisions."""
    if kind not in DEPENDENCY_KINDS:
        raise ValueError(f"Unsupported dependency kind: {kind!r}")
    result = {name: deepcopy(dict(record)) for name, record in (graph or {}).items()}
    result.setdefault(kind, dependency_record(kind))
    record = result[kind]
    record.update({
        "kind": kind, "status": DependencyStatus.CURRENT, "revision": int(revision),
        "input_fingerprint": fingerprint(input_value) if input_value is not None else record.get("input_fingerprint"),
        "result_fingerprint": fingerprint(result_value) if result_value is not None else record.get("result_fingerprint"),
        "reason": None, "upstream": {str(k): int(v) for k, v in (upstream or record.get("upstream") or {}).items()},
    })
    return result


def graph_is_current(graph: Mapping[str, Mapping[str, Any]], kinds: tuple[str, ...] = DEPENDENCY_KINDS) -> bool:
    """Whether all requested nodes are explicitly current."""
    return all(_status(graph.get(kind)) == DependencyStatus.CURRENT for kind in kinds)


def graph_for_persistence(graph: Mapping[str, Mapping[str, Any]] | None) -> dict[str, dict[str, Any]]:
    """Normalize legacy/missing graphs while retaining all known records."""
    result = default_dependency_graph()
    for kind, record in (graph or {}).items():
        if kind in result and isinstance(record, Mapping):
            result[kind].update(deepcopy(dict(record)))
    return result


__all__ = [
    "DEPENDENCY_KINDS", "DependencyStatus", "default_dependency_graph",
    "dependency_record", "fingerprint", "graph_for_persistence", "graph_is_current",
    "invalidate_downstream", "mark_current",
]
