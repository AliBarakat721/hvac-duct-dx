"""Report serialization for an existing authoritative engineering result."""
from __future__ import annotations

import json
from pathlib import Path

from .orchestrator import EngineeringCalculationResult, to_primitive


HEADERS = ("Record", "ID", "Airflow (CFM)", "Straight loss (in.w.g.)", "Fitting loss (in.w.g.)", "Total loss (in.w.g.)", "Status")


def engineering_report_table(result: EngineeringCalculationResult) -> tuple[tuple[str, ...], list[tuple[object, ...]], str]:
    """Build a report table from stored result fields only; no engine is called."""
    rows: list[tuple[object, ...]] = [(
        "Network", result.network_result.network_id,
        result.network_result.calculated_airflow_cfm, None, None, None,
        result.network_result.calculation_status.value,
    )]
    for item in result.network_result.segments:
        sizing = item.sizing_result
        rows.append((
            "Duct segment", item.segment_id, item.calculated_airflow_cfm,
            sizing.straight_friction_loss_inwg if sizing else None,
            sizing.fitting_loss_inwg if sizing else None,
            sizing.total_modeled_loss_inwg if sizing else None,
            item.validation_status.value,
        ))
    for item in result.fitting_results:
        rows.append(("Typed fitting", item.fitting_id, None, None,
                     item.pressure_loss_inwg, item.pressure_loss_inwg,
                     item.status.value))
    if result.critical_path is not None:
        rows.append(("Critical path", result.critical_path.critical_terminal_id or "—", None,
                     None, None, result.critical_path.critical_path_pressure_loss_inwg,
                     result.critical_path.status.value))
    if result.pressure_balancing is not None:
        balancing = result.pressure_balancing
        if balancing.terminal_requirements:
            for requirement in balancing.terminal_requirements:
                rows.append((
                    "Balancing requirement", requirement.terminal_id, None, None, None,
                    requirement.required_additional_loss_inwg,
                    "CRITICAL" if requirement.is_critical else balancing.status.value,
                ))
                rows.append((
                    "Equalized path", requirement.terminal_id, None, None, None,
                    requirement.equalized_path_loss_inwg, balancing.status.value,
                ))
        else:
            rows.append((
                "Pressure balancing", balancing.network_id, None, None, None,
                balancing.critical_path_pressure_loss_inwg, balancing.status.value,
            ))
    if result.fan_result is not None:
        rows.append(("Fan pressure", result.fan_result.fan_id,
                     result.fan_result.design_airflow_cfm, None, None,
                     result.fan_result.fan_total_pressure_inwg,
                     result.fan_result.status.value))
    summary = (
        f"Input fingerprint ({result.input_fingerprint_schema}): {result.input_fingerprint}. "
        f"Result fingerprint ({result.result_fingerprint_schema}): {result.result_fingerprint}. "
        "Values are copied from the authoritative engineering result model; this report does not recalculate."
    )
    return HEADERS, rows, summary


def export_engineering_report(result: EngineeringCalculationResult, path: str | Path) -> Path:
    """Export the same result model to PDF, XLSX, Markdown, or JSON."""
    if getattr(result, "dependency_status", "CURRENT") != "CURRENT":
        reason = getattr(result, "dependency_reason", None) or "upstream inputs changed; recalculate before exporting."
        raise ValueError(
            f"Cannot export {result.dependency_status} engineering result: {reason}"
        )
    destination = Path(path)
    extension = destination.suffix.lower().lstrip(".")
    if extension == "json":
        payload = {
            "title": "HVAC DUCT DX Engineering Report",
            "input_fingerprint_schema": result.input_fingerprint_schema,
            "input_fingerprint": result.input_fingerprint,
            "result_fingerprint_schema": result.result_fingerprint_schema,
            "result_fingerprint": result.result_fingerprint,
            "summary": "Authoritative result model; no recalculation.",
            "engineering_result": to_primitive(result),
        }
        destination.write_text(json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
        return destination
    if extension not in {"pdf", "xlsx", "md", "csv", "html"}:
        raise ValueError("Engineering report format must be .pdf, .xlsx, .md, .csv, .html, or .json.")
    from exporters import export_table

    headers, rows, summary = engineering_report_table(result)
    export_table(str(destination), extension, headers, rows, summary)
    return destination
