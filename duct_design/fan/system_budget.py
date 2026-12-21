"""System-level Supply + Return fan pressure budget composition.

This adapter combines independently calculated critical paths from the existing
network engine. It does not calculate duct, fitting, or terminal losses itself
and never substitutes a missing side with zero.
"""
from __future__ import annotations

from dataclasses import replace
import math

from ..network.models import NetworkType
from ..network.pressure_analysis import CriticalPathAnalysisResult, PressureAnalysisStatus
from .boundary import EQUIPMENT_BOUNDARY_COMPONENT_TYPES, FanBoundaryInventory
from .engine import calculate_fan_pressure, pressure_path_from_critical_path
from .models import (
    BoundaryClassification,
    FanPressureInput,
    FanPressureResult,
    FanSystemType,
    PressureContribution,
)


def calculate_complete_system_pressure_budget(
    supply: CriticalPathAnalysisResult,
    return_path: CriticalPathAnalysisResult,
    *,
    fan_id: str,
    design_airflow_cfm: float,
    supply_airflow_cfm: float,
    return_airflow_cfm: float,
    fan_inlet_reference: str | None,
    fan_outlet_reference: str | None,
    air_density_kg_m3: float,
    inlet_velocity_fpm: float | None,
    outlet_velocity_fpm: float | None,
    boundaries_defined: bool,
    boundary_inventory: FanBoundaryInventory,
    equipment_contributions: tuple[PressureContribution, ...] = (),
    airflow_tolerance_cfm: float = 1.0,
) -> FanPressureResult:
    """Compose one AHU/fan budget from explicit critical Supply and Return paths.

    The current COMPLETE fan model assumes equal design airflow on both sides.
    Systems with exhaust, relief, or intentional imbalance must be modelled with
    explicit fan boundaries rather than having their flows silently forced to
    match. The supplied equipment contribution schedule and boundary inventory
    must account for every installed filter, coil, damper, louver, attenuator,
    and other equipment-side pressure component at the declared fan planes.
    """
    if not isinstance(supply, CriticalPathAnalysisResult):
        raise TypeError("supply must be a CriticalPathAnalysisResult.")
    if not isinstance(return_path, CriticalPathAnalysisResult):
        raise TypeError("return_path must be a CriticalPathAnalysisResult.")
    if supply.network_type != NetworkType.SUPPLY:
        raise ValueError("Supply critical path must belong to a SUPPLY network.")
    if return_path.network_type != NetworkType.RETURN:
        raise ValueError("Return critical path must belong to a RETURN network.")
    if supply.network_id == return_path.network_id:
        raise ValueError("Supply and Return networks must have distinct network IDs.")
    for label, analysis in (("Supply", supply), ("Return", return_path)):
        if analysis.status != PressureAnalysisStatus.COMPLETE:
            raise ValueError(f"{label} critical path is not complete.")
        if not analysis.critical_terminal_id or not analysis.pressure_budget_complete:
            raise ValueError(f"{label} critical path pressure budget is incomplete.")

    if not isinstance(fan_id, str) or not fan_id.strip():
        raise ValueError("fan_id must be a non-empty identifier.")
    for label, value in (
        ("design_airflow_cfm", design_airflow_cfm),
        ("supply_airflow_cfm", supply_airflow_cfm),
        ("return_airflow_cfm", return_airflow_cfm),
        ("air_density_kg_m3", air_density_kg_m3),
    ):
        if (
            isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value <= 0
        ):
            raise ValueError(f"{label} must be finite and positive.")
    if (
        isinstance(airflow_tolerance_cfm, bool)
        or not isinstance(airflow_tolerance_cfm, (int, float))
        or not math.isfinite(airflow_tolerance_cfm)
        or airflow_tolerance_cfm < 0
    ):
        raise ValueError("airflow_tolerance_cfm must be finite and non-negative.")

    for label, value in (("Supply", supply_airflow_cfm), ("Return", return_airflow_cfm)):
        if not math.isclose(
            float(value), float(design_airflow_cfm),
            rel_tol=0.0, abs_tol=float(airflow_tolerance_cfm),
        ):
            raise ValueError(
                f"{label} airflow does not reconcile with fan design airflow; "
                "model exhaust/relief or a separate fan explicitly."
            )

    supply_fan_path = pressure_path_from_critical_path(
        supply, airflow_cfm=float(design_airflow_cfm),
        boundary=BoundaryClassification.EXTERNAL,
        path_id=f"{supply.network_id}:{supply.critical_terminal_id}",
    )
    return_fan_path = pressure_path_from_critical_path(
        return_path, airflow_cfm=float(design_airflow_cfm),
        boundary=BoundaryClassification.EXTERNAL,
        path_id=f"{return_path.network_id}:{return_path.critical_terminal_id}",
    )
    # Segment/terminal IDs are only required to be unique inside one network.
    # Namespace pressure component IDs before combining independent networks.
    supply_fan_path = replace(
        supply_fan_path,
        contributions=tuple(
            replace(item, component_id=f"{supply.network_id}:{item.component_id}")
            for item in supply_fan_path.contributions
        ),
    )
    return_fan_path = replace(
        return_fan_path,
        contributions=tuple(
            replace(item, component_id=f"{return_path.network_id}:{item.component_id}")
            for item in return_fan_path.contributions
        ),
    )
    if not isinstance(equipment_contributions, tuple) or any(
        not isinstance(item, PressureContribution) for item in equipment_contributions
    ):
        raise TypeError("equipment_contributions must be a tuple of PressureContribution.")
    for item in equipment_contributions:
        if item.component_type not in EQUIPMENT_BOUNDARY_COMPONENT_TYPES:
            raise ValueError(
                "equipment_contributions may contain only equipment-boundary component types."
            )
        flow = item.airflow_cfm
        if (
            isinstance(flow, bool) or not isinstance(flow, (int, float))
            or not math.isfinite(flow) or flow <= 0
        ):
            raise ValueError(
                f"Equipment contribution {item.component_id!r} requires positive finite airflow."
            )
        if not math.isclose(
            float(flow), float(design_airflow_cfm),
            rel_tol=0.0, abs_tol=float(airflow_tolerance_cfm),
        ):
            raise ValueError(
                f"Equipment contribution {item.component_id!r} airflow does not "
                "reconcile with the selected fan operating point."
            )
    supply_fan_path = replace(
        supply_fan_path,
        contributions=(*supply_fan_path.contributions, *equipment_contributions),
    )
    if not isinstance(boundary_inventory, FanBoundaryInventory):
        raise TypeError("boundary_inventory must be an explicit FanBoundaryInventory.")
    fan_input = FanPressureInput(
        fan_id=fan_id,
        system_type=FanSystemType.COMPLETE,
        design_airflow_cfm=float(design_airflow_cfm),
        paths=(supply_fan_path, return_fan_path),
        fan_inlet_reference=fan_inlet_reference,
        fan_outlet_reference=fan_outlet_reference,
        air_density_kg_m3=float(air_density_kg_m3),
        inlet_velocity_fpm=inlet_velocity_fpm,
        outlet_velocity_fpm=outlet_velocity_fpm,
        boundaries_defined=boundaries_defined,
        boundary_inventory=boundary_inventory,
    )
    return calculate_fan_pressure(fan_input)
