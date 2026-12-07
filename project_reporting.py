"""Unified reporting from validated, persisted Duct DX project documents.

This module deliberately consumes the project model rather than widgets or
engineering engines. Values are reported as stored, with their project path
shown as provenance; it never recalculates engineering results.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from project_persistence import migrate_project_document, validate_project_document

PROJECT_REPORT_HEADERS = (
    "Section", "Record", "Field", "Value", "Source"
)
PROJECT_REPORT_TITLE = "Duct DX Unified Engineering Project Report"


def report_dependency_status(document: dict) -> dict[str, Any]:
    """Summarize unified dependency states without recalculating results."""
    from integration.dependency_invalidation import graph_for_persistence
    engineering = document.get("engineering_data") or {}
    graph = graph_for_persistence(engineering.get("unified_dependencies"))
    stale_kinds = [kind for kind, item in graph.items() if item["status"] != "CURRENT"]
    return {"status": "CURRENT" if not stale_kinds else "STALE",
            "records": graph, "stale_kinds": stale_kinds}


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

    known = {"room_engineering", "duct_design", "cad"}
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
        f"stale/blocked records: {len(dependency_status['stale_kinds'])}."
    )
    return PROJECT_REPORT_HEADERS, rows, summary


def export_project_report(document: dict, path: str | Path) -> Path:
    """Export the unified project report as Word, Excel, PDF, or table format."""
    destination = Path(path)
    extension = destination.suffix.lower().lstrip(".")
    headers, rows, summary = project_report_table(document)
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
