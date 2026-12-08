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
DEPENDENCY_STATUSES = frozenset(status.value for status in DependencyStatus)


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


def validate_dependency_graph(graph: Any) -> dict[str, dict[str, Any]]:
    """Validate a persisted graph without filling gaps or dropping records."""
    if not isinstance(graph, Mapping):
        raise ValueError("unified dependency graph must be an object")
    unknown = set(graph) - set(DEPENDENCY_KINDS)
    if unknown:
        raise ValueError(f"unsupported dependency nodes: {sorted(unknown)!r}")
    missing = set(DEPENDENCY_KINDS) - set(graph)
    if missing:
        raise ValueError(f"missing dependency nodes: {sorted(missing)!r}")

    result: dict[str, dict[str, Any]] = {}
    required_fields = {
        "kind", "status", "revision", "input_fingerprint",
        "result_fingerprint", "reason", "upstream",
    }
    for kind in DEPENDENCY_KINDS:
        record = graph[kind]
        if not isinstance(record, Mapping):
            raise ValueError(f"dependency node {kind!r} must be an object")
        if not required_fields.issubset(record):
            raise ValueError(f"dependency node {kind!r} is missing required fields")
        if record.get("kind") != kind:
            raise ValueError(f"dependency node {kind!r} has an inconsistent identity")
        status = record.get("status")
        if not isinstance(status, str) or status not in DEPENDENCY_STATUSES:
            raise ValueError(f"dependency node {kind!r} has an invalid status")
        revision = record.get("revision")
        if (not isinstance(revision, int) or isinstance(revision, bool)
                or revision < 0):
            raise ValueError(f"dependency node {kind!r} has an invalid revision")
        for field_name in ("input_fingerprint", "result_fingerprint", "reason"):
            value = record.get(field_name)
            if value is not None and not isinstance(value, str):
                raise ValueError(
                    f"dependency node {kind!r} has an invalid {field_name}")
        upstream = record.get("upstream")
        if not isinstance(upstream, Mapping):
            raise ValueError(f"dependency node {kind!r} upstream must be an object")
        normalized_upstream = {}
        for upstream_kind, upstream_revision in upstream.items():
            if upstream_kind not in DEPENDENCY_KINDS or upstream_kind == kind:
                raise ValueError(
                    f"dependency node {kind!r} references invalid upstream node "
                    f"{upstream_kind!r}")
            if (not isinstance(upstream_revision, int)
                    or isinstance(upstream_revision, bool) or upstream_revision < 0):
                raise ValueError(
                    f"dependency node {kind!r} has an invalid upstream revision")
            normalized_upstream[upstream_kind] = upstream_revision
        result[kind] = deepcopy(dict(record))
        result[kind]["upstream"] = normalized_upstream

    for kind, record in result.items():
        if record["status"] != DependencyStatus.CURRENT:
            continue
        for upstream_kind, upstream_revision in record["upstream"].items():
            upstream_record = result[upstream_kind]
            if (upstream_record["status"] != DependencyStatus.CURRENT
                    or upstream_record["revision"] != upstream_revision):
                raise ValueError(
                    f"current dependency node {kind!r} has stale or mismatched "
                    f"upstream node {upstream_kind!r}")

    visiting = set()
    visited = set()

    def visit(kind: str) -> None:
        if kind in visiting:
            raise ValueError("dependency graph contains a cycle")
        if kind in visited:
            return
        visiting.add(kind)
        for upstream_kind in result[kind]["upstream"]:
            visit(upstream_kind)
        visiting.remove(kind)
        visited.add(kind)

    for kind in DEPENDENCY_KINDS:
        visit(kind)
    return result


def effective_dependency_graph(
        graph: Mapping[str, Mapping[str, Any]] | None) -> dict[str, dict[str, Any]]:
    """Return reportable states with current nodes blocked by stale upstreams."""
    result = graph_for_persistence(graph)
    changed = True
    while changed:
        changed = False
        for kind in DEPENDENCY_KINDS:
            record = result[kind]
            if record.get("status") != DependencyStatus.CURRENT:
                continue
            if (not record.get("input_fingerprint")
                    or not record.get("result_fingerprint")):
                record["status"] = DependencyStatus.BLOCKED
                record["reason"] = "Required dependency fingerprints are missing."
                changed = True
                continue
            for upstream_kind, upstream_revision in (record.get("upstream") or {}).items():
                upstream_record = result.get(upstream_kind)
                if upstream_record is None:
                    record["status"] = DependencyStatus.INVALID
                    record["reason"] = f"Missing upstream dependency {upstream_kind}."
                    changed = True
                    break
                if (upstream_record.get("status") != DependencyStatus.CURRENT
                        or upstream_record.get("revision") != upstream_revision):
                    record["status"] = DependencyStatus.BLOCKED
                    record["reason"] = (
                        f"Upstream dependency {upstream_kind} is stale or changed.")
                    changed = True
                    break
    return result


__all__ = [
    "DEPENDENCY_KINDS", "DEPENDENCY_STATUSES", "DependencyStatus",
    "default_dependency_graph", "dependency_record", "effective_dependency_graph",
    "fingerprint", "graph_for_persistence", "graph_is_current",
    "invalidate_downstream", "mark_current", "validate_dependency_graph",
]
