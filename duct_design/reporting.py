"""Report serialization for an existing authoritative engineering result."""
from __future__ import annotations

import json
from pathlib import Path

from .orchestrator import EngineeringCalculationResult, to_primitive


ENGINEERING_SCOPE_NOTICE = (
    "PRELIMINARY ENGINEERING SCREENING ONLY — NOT A CONSTRUCTION-READY DESIGN OR "
    "SMACNA COMPLIANCE CERTIFICATION. Duct dimensions and losses depend on the "
    "entered network, airflow, geometry, fitting coefficients, and assumptions. "
    "This report does not establish duct gauge, reinforcement, leakage class, "
    "sealing, supports, insulation, acoustic compliance, or complete fan external "
    "static pressure. Filters, coils, dampers, louvers, equipment internals, and "
    "other system components are excluded unless explicitly represented with "
    "verified inputs. Fixed-flow balancing requirements are not damper settings "
    "or a nonlinear airflow-balancing solution. Engineer review against the "
    "project criteria and adopted standards is required before construction."
)

HEADERS = (
    "Record", "ID", "Airflow (CFM)", "Straight loss (in.w.g.)",
    "Fitting loss (in.w.g.)", "Total loss (in.w.g.)", "Status",
    "Standard uncertainty (in.w.g.)",
)
def engineering_report_table(result: EngineeringCalculationResult) -> tuple[tuple[str, ...], list[tuple[object, ...]], str]:
    """Build a report table from stored result fields only; no engine is called."""
    segment_by_id = {item.segment_id: item for item in result.network.segments}
    rows: list[tuple[object, ...]] = [(
        "Network", result.network_result.network_id,
        result.network_result.calculated_airflow_cfm, None, None, None,
        result.network_result.calculation_status.value, None,
    )]
    for item in result.network_result.segments:
        sizing = item.sizing_result
        segment_status = item.validation_status.value
        source_segment = segment_by_id.get(item.segment_id)
        if source_segment is not None and source_segment.fitting_k > 0:
            segment_status += " / LEGACY ΣK UNVERIFIED"
        rows.append((
            "Duct segment", item.segment_id, item.calculated_airflow_cfm,
            sizing.straight_friction_loss_inwg if sizing else None,
            sizing.fitting_loss_inwg if sizing else None,
            sizing.total_modeled_loss_inwg if sizing else None,
            segment_status, None,
        ))
    for item in result.fitting_results:
        details = [
            item.status.value,
            f"applicability={item.applicability_status.value}",
            f"close-coupling={item.close_coupling_status.value}",
            f"uncertainty={item.uncertainty_status.value}",
            *item.applicability_reasons,
            *item.close_coupling_reasons,
            *item.uncertainty_reasons,
        ]
        # Typed fitting losses are already included in the parent duct segment's
        # fitting_loss_inwg and total_modeled_loss_inwg by the orchestrator.
        # Keep this row as traceability-only detail so spreadsheet totals cannot
        # count the same physical loss a second time.
        details.append(f"pressure_loss_included_in_segment_inwg={item.pressure_loss_inwg:.9g}")
        rows.append(("Typed fitting", item.fitting_id, None, None,
                     None, None, "; ".join(details),
                     item.pressure_loss_standard_uncertainty_inwg))
    if result.critical_path is not None:
        path_status = result.critical_path.status.value
        legacy_k_segments = tuple(
            segment.segment_id
            for segment in result.network.segments
            if segment.fitting_k > 0
        )
        if legacy_k_segments:
            path_status += " / LEGACY ΣK UNVERIFIED"
        rows.append(("Critical path", result.critical_path.critical_terminal_id or "—", None,
                     None, None, result.critical_path.critical_path_pressure_loss_inwg,
                     path_status, None))
    if result.pressure_balancing is not None:
        balancing = result.pressure_balancing
        if balancing.terminal_requirements:
            for requirement in balancing.terminal_requirements:
                rows.append((
                    "Balancing requirement", requirement.terminal_id, None, None, None,
                    requirement.required_additional_loss_inwg,
                    "CRITICAL" if requirement.is_critical else balancing.status.value,
                    None,
                ))
                rows.append((
                    "Equalized path", requirement.terminal_id, None, None, None,
                    requirement.equalized_path_loss_inwg, balancing.status.value,
                    None,
                ))
        else:
            rows.append((
                "Pressure balancing", balancing.network_id, None, None, None,
                balancing.critical_path_pressure_loss_inwg, balancing.status.value,
                None,
            ))
    if result.fan_result is not None:
        rows.append(("Fan pressure", result.fan_result.fan_id,
                     result.fan_result.design_airflow_cfm, None, None,
                     result.fan_result.fan_total_pressure_inwg,
                     result.fan_result.status.value, None))
    summary = (
        f"Input fingerprint ({result.input_fingerprint_schema}): {result.input_fingerprint}. "
        f"Result fingerprint ({result.result_fingerprint_schema}): {result.result_fingerprint}. "
        "Values are copied from the authoritative engineering result model; this report does not recalculate."
        " Uncertainty is reported only when explicit independent input uncertainties were supplied. "
        "Legacy aggregate ΣK values are not fitting-specific verified coefficients. "
        "Typed fitting detail rows are informational only; their losses are already "
        "included in the corresponding duct-segment totals and must not be summed again. "
        + ENGINEERING_SCOPE_NOTICE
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
            "summary": (
                "Authoritative result model; no recalculation. "
                + ENGINEERING_SCOPE_NOTICE
            ),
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
