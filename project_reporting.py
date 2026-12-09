"""Unified reporting from validated, persisted Duct DX project documents.

This module deliberately consumes the project model rather than widgets or
engineering engines. Values are reported as stored, with their project path
shown as provenance; it never recalculates engineering results.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from project_persistence import migrate_project_document, validate_project_document

PROJECT_REPORT_HEADERS = (
    "Section", "Record", "Field", "Value", "Source"
)
PROJECT_REPORT_TITLE = "Duct DX Unified Engineering Project Report"


def report_dependency_status(document: dict) -> dict[str, Any]:
    """Summarize unified dependency states without recalculating results."""
    from integration.dependency_invalidation import (
        default_dependency_graph, effective_dependency_graph,
        graph_for_persistence,
        validate_dependency_graph,
    )

    def summarize(graph):
        invalid = False
        try:
            if graph is not None:
                validate_dependency_graph(graph)
            records = effective_dependency_graph(graph)
        except (TypeError, ValueError) as exc:
            invalid = True
            records = (graph_for_persistence(graph)
                       if isinstance(graph, Mapping)
                       else default_dependency_graph())
            for kind in records:
                if isinstance(graph, Mapping) and kind not in graph:
                    continue
                records[kind]["status"] = "INVALID"
                records[kind]["reason"] = f"Dependency graph is invalid: {exc}"
        stale = [kind for kind, item in records.items()
                 if item["status"] in {"STALE", "REVALIDATION_FAILED"}]
        blocked = [kind for kind, item in records.items()
                   if item["status"] == "BLOCKED"]
        invalid_kinds = [kind for kind, item in records.items()
                         if item["status"] == "INVALID"]
        not_checked = [kind for kind, item in records.items()
                       if item["status"] == "NOT_CHECKED"]
        has_current = any(item["status"] == "CURRENT" for item in records.values())
        if invalid or invalid_kinds:
            status = "INVALID"
        elif stale:
            status = "STALE"
        elif blocked:
            status = "BLOCKED"
        elif not_checked and has_current:
            status = "PARTIAL"
        elif not_checked:
            status = "NOT_CHECKED"
        else:
            status = "CURRENT"
        return {
            "status": status,
            "records": records,
            "stale_kinds": stale,
            "blocked_kinds": blocked,
            "invalid_kinds": invalid_kinds,
            "not_checked_kinds": not_checked,
        }

    engineering = document.get("engineering_data") or {}
    root = summarize(engineering.get("unified_dependencies"))
    room_summaries = {}
    registry = engineering.get("unified_room_registry") or {}
    rooms = registry.get("rooms", []) if isinstance(registry, dict) else ()
    for room in rooms:
        if not isinstance(room, dict):
            continue
        room_id = room.get("project_room_id")
        if not isinstance(room_id, str) or not room_id:
            continue
        relationship = room.get("relationship") or {}
        graph = (relationship.get("unified_dependencies")
                 if isinstance(relationship, dict) else None)
        room_summaries[room_id] = summarize(graph)

    statuses = {root["status"], *(item["status"] for item in room_summaries.values())}
    status = next(
        (candidate for candidate in (
            "INVALID", "STALE", "BLOCKED", "PARTIAL", "NOT_CHECKED", "CURRENT",
        ) if candidate in statuses),
        "INVALID",
    )
    return {
        "status": status,
        "records": root["records"],
        "stale_kinds": root["stale_kinds"],
        "blocked_kinds": root["blocked_kinds"],
        "invalid_kinds": root["invalid_kinds"],
        "not_checked_kinds": root["not_checked_kinds"],
        "rooms": room_summaries,
    }


def _flatten(value: Any, prefix: str = ""):
    """Yield dotted field paths and scalar values from JSON-compatible data."""
    if isinstance(value, dict):
        if not value:
            yield prefix or "value", "{}"
        for key, item in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            yield from _flatten(item, path)
    elif isinstance(value, list):
        if not value:
            yield prefix or "value", "[]"
        for index, item in enumerate(value):
            yield from _flatten(item, f"{prefix}[{index}]")
    else:
        yield prefix or "value", value


def _record_id(value: dict, fallback: str) -> str:
    return str(
        value.get("system_name") or value.get("system_id")
        or value.get("room_id") or value.get("id") or fallback
    )


def project_report_table(document: dict) -> tuple[tuple[str, ...], list[tuple[Any, ...]], str]:
    """Create a source-labelled report table from a project document.

    The table preserves numeric and null values for spreadsheet use. Nested
    lists and objects are expanded into deterministic dotted paths rather than
    interpreted as engineering calculations.
    """
    current = validate_project_document(migrate_project_document(document))
    rows: list[tuple[Any, ...]] = []

    def add(section: str, record: str, data: Any, source: str) -> None:
        for field, value in _flatten(data):
            rows.append((section, record, field, value, source))

    metadata = current["metadata"]
    add("Project Information", metadata.get("project_name", "Project"), metadata,
        "project.metadata")
    add("Design Settings", "Settings", current["settings"], "project.settings")
    add("Equipment Selection Criteria", "Selection Inputs",
        current["selection_inputs"], "project.selection_inputs")

    for index, system in enumerate(current.get("systems", []), start=1):
        add("HAP & System Data", _record_id(system, f"System {index}"), system,
            f"project.systems[{index - 1}]")

    for index, record in enumerate(current.get("cart", []), start=1):
        name = str(record["system_name"])
        source = f"project.cart[{index - 1}]"
        add("Equipment & Airflow", name, record["equipment"], source + ".equipment")
        if record.get("room") is not None:
            add("Room Geometry & Diffusers", name, record["room"], source + ".room")
        if record.get("diffuser_selection_snapshot") is not None:
            add("Diffuser Selection", name, record["diffuser_selection_snapshot"],
                source + ".diffuser_selection_snapshot")
        add("Layout Validation", name, record["layout"], source + ".layout")

    selections = current.get("selections") or []
    for index, selection in enumerate(selections, start=1):
        add("Confirmed Equipment Selections", _record_id(selection, f"Selection {index}"),
            selection, f"project.selections[{index - 1}]")

    engineering = current.get("engineering_data", {})
    dependency_status = report_dependency_status(current)
    add("Dependency Validity", "Unified Dependency Graph", dependency_status,
        "project.engineering_data.unified_dependencies")
    room_engineering = engineering.get("room_engineering")
    if room_engineering is not None:
        add("Room Engineering", "Room Engineering", room_engineering,
            "project.engineering_data.room_engineering")

    duct_data = engineering.get("duct_design", {})
    if duct_data:
        if "input_json" in duct_data:
            add("Duct Design Inputs", "Duct Design", duct_data["input_json"],
                "project.engineering_data.duct_design.input_json")
        if duct_data.get("result_snapshot") is not None:
            add("Duct Network Calculations", "Duct Network",
                duct_data["result_snapshot"],
                "project.engineering_data.duct_design.result_snapshot")

    cad_data = engineering.get("cad", {})
    if cad_data:
        add("CAD Geometry & Assignments", "CAD", cad_data,
            "project.engineering_data.cad")

    p4_state = engineering.get("p4_state")
    stale_p4_issues: list[str] = []
    if isinstance(p4_state, Mapping):
        if p4_state.get("airflow_allocations"):
            add("Multi-Room Airflow Allocations", "Allocations",
                p4_state["airflow_allocations"],
                "project.engineering_data.p4_state.airflow_allocations")
        if p4_state.get("return_terminals"):
            add("Return Air Terminals", "Return Terminals",
                p4_state["return_terminals"],
                "project.engineering_data.p4_state.return_terminals")
        room_statuses = dependency_status.get("rooms", {})
        for room_id, diff_res in sorted((p4_state.get("diffuser_results") or {}).items()):
            dep_stat = str((diff_res or {}).get("dependency_status") or "CURRENT")
            room_diff_stat = ((room_statuses.get(room_id) or {}).get("records", {}).get("diffuser", {}).get("status"))
            effective_stat = room_diff_stat if room_diff_stat and room_diff_stat != "CURRENT" else dep_stat
            if effective_stat != "CURRENT":
                reason = (diff_res or {}).get("stale_reason") or "diffuser result is stale or blocked"
                stale_p4_issues.append(f"Diffuser {room_id}: {effective_stat} ({reason})")
                add("Blocked / Stale Results", f"Diffuser:{room_id}",
                    {"status": effective_stat, "reason": reason},
                    f"project.engineering_data.p4_state.diffuser_results.{room_id}")
            else:
                add("P4 Diffuser Selection", room_id, diff_res,
                    f"project.engineering_data.p4_state.diffuser_results.{room_id}")
        for net_id, net_entry in sorted((p4_state.get("networks") or {}).items()):
            snap = (net_entry or {}).get("result_snapshot")
            if snap is None:
                continue
            dep_stat = str(snap.get("dependency_status") or "CURRENT")
            mapped_rooms = snap.get("mapped_room_ids") or ()
            room_duct_stale = any(
                ((room_statuses.get(rid) or {}).get("records", {}).get("duct", {}).get("status")) not in (None, "CURRENT")
                for rid in mapped_rooms
            )
            if dep_stat != "CURRENT" or room_duct_stale:
                effective_stat = dep_stat if dep_stat != "CURRENT" else "STALE"
                reason = snap.get("stale_reason") or "network result is stale or blocked"
                stale_p4_issues.append(f"Network {net_id}: {effective_stat} ({reason})")
                add("Blocked / Stale Results", f"Network:{net_id}",
                    {"status": effective_stat, "reason": reason},
                    f"project.engineering_data.p4_state.networks.{net_id}.result_snapshot")
            else:
                add("P4 Duct Network Calculations", net_id, snap,
                    f"project.engineering_data.p4_state.networks.{net_id}.result_snapshot")

    known = {"room_engineering", "duct_design", "cad", "p4_state"}
    for key, payload in engineering.items():
        if key not in known:
            add("Other Engineering Data", str(key), payload,
                f"project.engineering_data.{key}")

    summary = (
        f"Project: {metadata.get('project_name', 'Untitled')} | "
        f"Schema: {current['schema_version']} | "
        f"Systems: {len(current.get('systems', []))} | "
        f"Equipment records: {len(current.get('cart', []))}. "
        "Values are taken from the validated project model; no engineering "
        "calculations are performed during report generation. "
        f"Dependency status: {dependency_status['status']}; "
        f"stale/blocked records: {len(dependency_status['stale_kinds']) + len(dependency_status['blocked_kinds']) + sum(len(item['stale_kinds']) + len(item['blocked_kinds']) for item in dependency_status['rooms'].values())}; "
        f"blocked P4 results: {len(stale_p4_issues)}."
    )
    return PROJECT_REPORT_HEADERS, rows, summary


def export_project_report(document: dict, path: str | Path, *, allow_stale: bool = False) -> Path:
    """Export the unified project report as Word, Excel, PDF, or table format."""
    current = validate_project_document(migrate_project_document(document))
    if not allow_stale:
        engineering = current.get("engineering_data") or {}
        p4_state = engineering.get("p4_state")
        if isinstance(p4_state, Mapping):
            dep_status = report_dependency_status(current)
            issues: list[str] = []
            for room_id, diff_res in sorted((p4_state.get("diffuser_results") or {}).items()):
                stat = str((diff_res or {}).get("dependency_status") or "CURRENT")
                if stat != "CURRENT":
                    issues.append(f"Diffuser {room_id} is {stat}")
            for net_id, net_entry in sorted((p4_state.get("networks") or {}).items()):
                snap = (net_entry or {}).get("result_snapshot")
                if isinstance(snap, Mapping):
                    stat = str(snap.get("dependency_status") or "CURRENT")
                    if stat != "CURRENT":
                        issues.append(f"Network {net_id} is {stat}")
            for room_id, room_dep in sorted(dep_status.get("rooms", {}).items()):
                for kind in ("geometry", "hap", "approval", "equipment", "diffuser", "duct"):
                    kstat = room_dep.get("records", {}).get(kind, {}).get("status")
                    if kstat in {"STALE", "INVALID", "BLOCKED", "REVALIDATION_FAILED"}:
                        issues.append(f"Room {room_id} {kind} is {kstat}")
            if issues:
                raise ValueError(
                    "Refusing to export project report containing stale or invalid results: "
                    + "; ".join(issues)
                )
    destination = Path(path)
    extension = destination.suffix.lower().lstrip(".")
    headers, rows, summary = project_report_table(current)
    if extension == "docx":
        from exporters import export_word

        export_word(str(destination), headers, rows, summary,
                    title=PROJECT_REPORT_TITLE)
    elif extension in {"csv", "xlsx", "pdf", "html", "json", "md"}:
        from exporters import export_table

        export_table(str(destination), extension, headers, rows, summary,
                     title=PROJECT_REPORT_TITLE)
    else:
        raise ValueError(
            "Project report format must be .docx, .xlsx, .pdf, .csv, .html, .json, or .md.")
    return destination


__all__ = [
    "PROJECT_REPORT_HEADERS", "PROJECT_REPORT_TITLE", "export_project_report",
    "project_report_table", "report_dependency_status",
]
