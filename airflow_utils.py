"""Airflow field normalization and reconciliation helpers.

Cart entries represent room/system requirements; they do not model a shared
physical unit's ownership across multiple rooms. Never infer room allocations
from a selected unit's available airflow.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

#: Explicit, tested conversion factors to CFM.
AIRFLOW_TO_CFM: dict[str, float] = {
    "cfm": 1.0,
    "ft3/min": 1.0,
    "ft³/min": 1.0,
    "l/s": 2.1188800032893,
    "m3/s": 2118.8800032893,
    "m³/s": 2118.8800032893,
    "m3/h": 0.5885777786914722,
    "m³/h": 0.5885777786914722,
    "cmh": 0.5885777786914722,
}


def normalize_airflow_unit(unit: Any) -> str:
    """Validate and return a canonical airflow unit label, or raise ValueError."""
    if not isinstance(unit, str) or not unit.strip():
        raise ValueError("airflow unit must be a non-empty string")
    key = unit.strip().lower()
    if key not in AIRFLOW_TO_CFM:
        raise ValueError(f"unsupported airflow unit: {unit!r}")
    if key in {"cfm", "ft3/min", "ft³/min"}:
        return "CFM"
    if key == "l/s":
        return "L/s"
    if key in {"m3/s", "m³/s"}:
        return "m³/s"
    return "m³/h"


def convert_airflow(value: Any, from_unit: str, to_unit: str = "CFM") -> float:
    """Convert a finite airflow value between explicit supported units."""
    try:
        numeric = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"airflow value must be numeric: {value!r}") from exc
    if not math.isfinite(numeric):
        raise ValueError("airflow value must be finite")
    src_norm = normalize_airflow_unit(from_unit).lower()
    dst_norm = normalize_airflow_unit(to_unit).lower()
    cfm_value = numeric * AIRFLOW_TO_CFM[src_norm]
    return cfm_value / AIRFLOW_TO_CFM[dst_norm]


def _finite_positive(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) and result > 0 else None


def validate_room_airflow_allocations(
        item: Mapping[str, Any], *, absolute_tolerance_cfm: float = 1.0,
        relative_tolerance: float = 0.01) -> dict[str, Any]:
    """Validate an equipment-to-room airflow allocation contract.

    A shared unit must have exactly one positive allocation for every served
    room. Allocated airflow may be lower than the unit's rated airflow (the
    remainder is reported as unallocated), but it may not exceed the available
    unit airflow.
    """
    served_raw = item.get("equipment_served_systems", ())
    served = tuple(str(value).strip() for value in served_raw if str(value).strip()) \
        if isinstance(served_raw, (list, tuple, set)) else ()
    allocations_raw = item.get("room_airflow_allocations")
    allocations = dict(allocations_raw) if isinstance(allocations_raw, Mapping) else {}
    normalized: dict[str, float] = {}
    issues: list[str] = []
    if len(set(served)) != len(served):
        issues.append("equipment_served_systems contains duplicate room IDs")
    if not served:
        issues.append("shared equipment has no served room IDs")
    missing = [room_id for room_id in served if room_id not in allocations]
    extra = [str(room_id) for room_id in allocations if str(room_id) not in served]
    if missing:
        issues.append("missing airflow allocation for: " + ", ".join(missing))
    if extra:
        issues.append("airflow allocation contains unknown room(s): " + ", ".join(extra))
    for room_id in served:
        if room_id not in allocations:
            continue
        value = _finite_positive(allocations[room_id])
        if value is None:
            issues.append(f"airflow allocation for {room_id} must be positive and finite")
        else:
            normalized[room_id] = value

    equipment = _finite_positive(item.get("equipment_airflow_cfm"))
    if equipment is None:
        equipment = _finite_positive(item.get("available_unit_cfm"))
    total = math.fsum(normalized.values())
    tolerance = max(float(absolute_tolerance_cfm),
                    abs(equipment or 0.0) * float(relative_tolerance))
    if equipment is None:
        issues.append("equipment airflow is unavailable")
    elif total > equipment + tolerance:
        issues.append(
            f"allocated airflow {total:g} CFM exceeds equipment airflow {equipment:g} CFM")
    return {
        "valid": not issues,
        "issues": tuple(issues),
        "served_systems": served,
        "allocations": normalized,
        "equipment_airflow_cfm": equipment,
        "allocated_airflow_cfm": total,
        "unallocated_airflow_cfm": max((equipment or 0.0) - total, 0.0),
        "tolerance_cfm": tolerance,
    }


def resolve_diffuser_airflow(item: Mapping[str, Any]) -> dict[str, Any]:
    """Resolve the airflow that is allowed to reach diffuser selection.

    ``available_unit_cfm`` is legacy storage for the selected equipment's
    catalog operating point.  It is promoted to the explicit
    ``equipment_airflow_cfm`` field, but room-required/design airflow is never
    used as an implicit substitute.  Shared equipment must carry an explicit
    per-room allocation, and explicitly unconfirmed cart items are rejected.
    """
    raw_unit = item.get("airflow_unit")
    unit_error: str | None = None
    airflow_unit = "CFM"
    if raw_unit is not None:
        try:
            airflow_unit = normalize_airflow_unit(raw_unit)
        except ValueError as exc:
            unit_error = str(exc)

    catalog_airflow = _finite_positive(item.get("catalog_airflow_cfm"))
    selected_operating = _finite_positive(item.get("selected_operating_airflow_cfm"))
    equipment = _finite_positive(item.get("equipment_airflow_cfm"))
    if equipment is None:
        equipment = selected_operating
    if equipment is None:
        equipment = catalog_airflow
    if equipment is None:
        equipment = _finite_positive(item.get("available_unit_cfm"))

    if catalog_airflow is None:
        catalog_airflow = equipment
    if selected_operating is None:
        selected_operating = equipment

    if unit_error is None and raw_unit is not None and airflow_unit != "CFM":
        # Convert non-CFM values explicitly if caller stored raw airflow in non-CFM units.
        raw_eq = _finite_positive(item.get("equipment_airflow"))
        if raw_eq is not None and item.get("equipment_airflow_cfm") is None:
            equipment = convert_airflow(raw_eq, airflow_unit, "CFM")

    required = _finite_positive(item.get("room_required_airflow_cfm"))
    if required is None:
        required = _finite_positive(item.get("required_airflow_cfm"))
    if required is None:
        required = _finite_positive(item.get("required_cfm"))
    if required is None:
        required = _finite_positive(item.get("cfm"))

    room_design = _finite_positive(item.get("room_design_airflow_cfm"))
    if room_design is None:
        room_design = _finite_positive(item.get("design_cfm")) or required

    if unit_error is not None:
        return {
            "catalog_airflow_cfm": catalog_airflow,
            "selected_operating_airflow_cfm": selected_operating,
            "equipment_airflow_cfm": equipment,
            "room_required_airflow_cfm": required,
            "room_design_airflow_cfm": room_design,
            "allocated_airflow_cfm": None,
            "diffuser_design_airflow_cfm": None,
            "airflow_unit": str(raw_unit),
            "airflow_provenance": "invalid_airflow_unit",
            "error": unit_error,
        }

    if item.get("selection_confirmed") is False:
        return {
            "catalog_airflow_cfm": catalog_airflow,
            "selected_operating_airflow_cfm": selected_operating,
            "equipment_airflow_cfm": equipment,
            "room_required_airflow_cfm": required,
            "room_design_airflow_cfm": room_design,
            "allocated_airflow_cfm": None,
            "diffuser_design_airflow_cfm": None,
            "airflow_unit": airflow_unit,
            "airflow_provenance": "unconfirmed_equipment_selection",
            "error": "Equipment selection is unconfirmed; confirm the selection before diffuser or duct calculation.",
        }

    served_systems = item.get("equipment_served_systems")
    allocated_airflow: float | None = _finite_positive(
        item.get("allocated_airflow_cfm", item.get("room_airflow_allocation_cfm"))
    )
    if isinstance(served_systems, (list, tuple, set)) and len(served_systems) > 1:
        allocation_check = validate_room_airflow_allocations(item)
        allocation = allocated_airflow
        allocations = item.get("room_airflow_allocations")
        room_key = item.get("canonical_room_id") or item.get("room_id") or item.get("system")
        if allocation is None and isinstance(allocations, Mapping):
            allocation = _finite_positive(allocations.get(room_key))
            if allocation is None and item.get("system") is not None:
                allocation = _finite_positive(allocations.get(item.get("system")))
        if allocation is None or not allocation_check["valid"]:
            error = ("; ".join(allocation_check["issues"])
                     if allocation_check["issues"] else
                     "Equipment serves multiple rooms but no room airflow allocation is recorded.")
            return {
                "catalog_airflow_cfm": catalog_airflow,
                "selected_operating_airflow_cfm": selected_operating,
                "equipment_airflow_cfm": equipment,
                "room_required_airflow_cfm": required,
                "room_design_airflow_cfm": room_design,
                "allocated_airflow_cfm": allocation,
                "diffuser_design_airflow_cfm": None,
                "airflow_unit": airflow_unit,
                "airflow_provenance": "invalid_shared_equipment_allocation",
                "allocation_check": allocation_check,
                "error": error,
            }
        diffuser = allocation
        allocated_airflow = allocation
        provenance = "selected_equipment_room_allocation"
    elif equipment is not None:
        if allocated_airflow is not None and allocated_airflow > equipment + 1.0:
            return {
                "catalog_airflow_cfm": catalog_airflow,
                "selected_operating_airflow_cfm": selected_operating,
                "equipment_airflow_cfm": equipment,
                "room_required_airflow_cfm": required,
                "room_design_airflow_cfm": room_design,
                "allocated_airflow_cfm": allocated_airflow,
                "diffuser_design_airflow_cfm": None,
                "airflow_unit": airflow_unit,
                "airflow_provenance": "over_capacity_room_allocation",
                "error": (
                    f"allocated airflow {allocated_airflow:g} CFM exceeds "
                    f"equipment airflow {equipment:g} CFM"
                ),
            }
        diffuser = allocated_airflow if allocated_airflow is not None else equipment
        provenance = (
            "selected_equipment_room_allocation"
            if allocated_airflow is not None
            else "selected_equipment_airflow"
        )
    else:
        diffuser = None
        provenance = "missing_selected_equipment_airflow"

    result = {
        "catalog_airflow_cfm": catalog_airflow,
        "selected_operating_airflow_cfm": selected_operating,
        "equipment_airflow_cfm": equipment,
        "room_required_airflow_cfm": required,
        "room_design_airflow_cfm": room_design,
        "allocated_airflow_cfm": allocated_airflow,
        "diffuser_design_airflow_cfm": diffuser,
        "airflow_unit": airflow_unit,
        "airflow_provenance": provenance,
    }
    if isinstance(served_systems, (list, tuple, set)) and len(served_systems) > 1:
        result["allocation_check"] = allocation_check
    if diffuser is None:
        result["error"] = "Selected equipment supply airflow is unavailable; diffuser airflow cannot be inferred from room load."
    return result


def design_airflow_cfm(item: Mapping[str, Any]) -> float:
    """Return the authoritative diffuser design airflow, or zero if unverified."""
    resolved = resolve_diffuser_airflow(item)
    value = resolved.get("diffuser_design_airflow_cfm")
    return float(value) if value is not None else 0.0


def room_required_airflow_cfm(item: Mapping[str, Any]) -> float:
    """Return the room requirement for reconciliation and reporting only."""
    for key in ("room_required_airflow_cfm", "required_airflow_cfm", "required_cfm", "cfm"):
        value = item.get(key)
        if value is not None:
            try:
                flow = float(value)
            except (TypeError, ValueError):
                continue
            if math.isfinite(flow):
                return flow
    return 0.0


def normalize_airflow_fields(item: dict[str, Any]) -> dict[str, Any]:
    """Add explicit fields while preserving legacy saved-project semantics."""
    required = item.get("required_cfm")
    if required is None:
        required = item.get("cfm")
    if required is not None:
        item.setdefault("required_cfm", required)
        item.setdefault("required_airflow_cfm", required)
    item.setdefault("room_required_airflow_cfm", required)
    item.setdefault("room_design_airflow_cfm", item.get("design_cfm", required))
    item.setdefault("equipment_airflow_cfm", item.get("available_unit_cfm"))
    item.setdefault("catalog_airflow_cfm", item.get("equipment_airflow_cfm"))
    item.setdefault("selected_operating_airflow_cfm", item.get("equipment_airflow_cfm"))
    item.setdefault("airflow_unit", "CFM")
    resolved = resolve_diffuser_airflow(item)
    item.setdefault("diffuser_design_airflow_cfm", resolved["diffuser_design_airflow_cfm"])
    item.setdefault("available_unit_cfm", None)
    if not item.get("available_unit_cfm_status"):
        item["available_unit_cfm_status"] = "unknown_unverified"
    if not item.get("airflow_source"):
        item["airflow_source"] = "not recorded"
    if not item.get("airflow_provenance"):
        item["airflow_provenance"] = resolved["airflow_provenance"]
    return item


def reconcile_airflow(item: Mapping[str, Any]) -> dict[str, Any]:
    """Report required/design/available flow without reconciling implicitly."""
    required = item.get("required_cfm")
    if required is None:
        required = item.get("cfm")
    try:
        required = float(required) if required is not None else None
    except (TypeError, ValueError):
        required = None
    if required is not None and not math.isfinite(required):
        required = None

    resolved = resolve_diffuser_airflow(item)
    design = resolved["diffuser_design_airflow_cfm"]
    available = item.get("equipment_airflow_cfm", item.get("available_unit_cfm"))
    if available is None:
        available = item.get("available_unit_cfm")
    try:
        available = float(available) if available is not None else None
    except (TypeError, ValueError):
        available = None
    if available is not None and (
            not math.isfinite(available) or available <= 0):
        available = None

    provenance = str(item.get(
        "available_unit_cfm_status", "unknown_unverified"))
    difference = None
    if required is None or available is None:
        status = "unverified"
    else:
        difference = available - required
        verified = (provenance == "verified"
                    or provenance.startswith("verified_"))
        if abs(difference) < 0.5:
            status = "match" if verified else "match_unverified"
        elif difference < 0:
            status = "shortfall" if verified else "shortfall_unverified"
        else:
            status = "excess" if verified else "excess_unverified"
    return {
        "required_cfm": required,
        "available_unit_cfm": available,
        "design_cfm": design,
        "equipment_airflow_cfm": resolved["equipment_airflow_cfm"],
        "room_required_airflow_cfm": resolved["room_required_airflow_cfm"],
        "room_design_airflow_cfm": resolved["room_design_airflow_cfm"],
        "diffuser_design_airflow_cfm": design,
        "difference_cfm": difference,
        "status": status,
        "reconciled": False,
        "provenance": provenance,
        "airflow_error": resolved.get("error"),
    }


def combine_selected_unit_airflow(
        units: Sequence[Mapping[str, Any]],
        esp_tolerance_inwg: float = 0.005) -> dict[str, Any]:
    """Sum catalog-point flows only when recorded selection conditions align."""
    records = []
    for unit in units:
        try:
            quantity = int(unit.get("qty", 1))
        except (TypeError, ValueError):
            quantity = 0
        flow = unit.get("airflow_cfm", unit.get("flow"))
        esp = unit.get("airflow_esp_inwg")
        if flow is None or quantity <= 0:
            return {
                "available_unit_cfm": None,
                "status": "unknown_missing_airflow_point",
            }
        try:
            flow = float(flow)
            esp = float(esp) if esp is not None else None
        except (TypeError, ValueError):
            return {
                "available_unit_cfm": None,
                "status": "unknown_unverified_operating_point",
            }
        if not math.isfinite(flow) or flow <= 0 or esp is None or not math.isfinite(esp):
            return {
                "available_unit_cfm": None,
                "status": "unknown_unverified_operating_point",
            }
        fan_speed = unit.get("fan_speed_resolved")
        catalog_prefix = unit.get("catalog_prefix")
        if fan_speed is None or catalog_prefix is None:
            return {
                "available_unit_cfm": None,
                "status": "unknown_unverified_operating_point",
            }
        records.append((flow, quantity, esp, fan_speed, catalog_prefix))
    if not records:
        return {"available_unit_cfm": None, "status": "unknown_no_units"}
    reference = records[0]
    if any(
            entry[3] != reference[3]
            or entry[4] != reference[4]
            or abs(entry[2] - reference[2]) > esp_tolerance_inwg
            for entry in records[1:]):
        return {
            "available_unit_cfm": None,
            "status": "unknown_incompatible_operating_points",
        }
    return {
        "available_unit_cfm": sum(flow * quantity
                                  for flow, quantity, *_ in records),
        "status": "unverified_catalog_points",
    }


def airflow_summary_text(item: Mapping[str, Any]) -> str:
    """Format a concise, explicit airflow reconciliation for the UI."""
    result = reconcile_airflow(item)
    required = result["required_cfm"]
    available = result["available_unit_cfm"]
    design = result["design_cfm"]
    required_text = f"{required:,.0f} CFM" if required is not None else "Unknown"
    available_text = (
        f"{available:,.0f} CFM" if available is not None
        else "Unknown / unverified")
    design_text = f"{design:,.0f} CFM" if design is not None else "Unknown"
    esp = item.get("airflow_esp_inwg")
    esp_text = f"{float(esp):.3f} in.wg" if esp is not None else "unknown ESP"
    requested_esp = item.get("requested_esp_inwg")
    requested_esp_text = (
        f"{float(requested_esp):.3f} in.wg"
        if requested_esp is not None else "unknown requested ESP")
    status = result["status"]
    if status.startswith("shortfall"):
        detail = f"{abs(result['difference_cfm']):,.0f} CFM shortfall"
    elif status.startswith("excess"):
        detail = f"{result['difference_cfm']:,.0f} CFM excess / unallocated"
    elif status.startswith("match"):
        detail = "airflows numerically match; not reconciled"
    else:
        detail = "availability unverified"
    return (
        f"Room required: {required_text} | Equipment supply: {available_text} "
        f"({esp_text} point, requested {requested_esp_text}; "
        f"{result['provenance']}) | Diffuser design: {design_text} "
        f"| {detail}"
        + (f" | {result['airflow_error']}" if result.get("airflow_error") else ""))
