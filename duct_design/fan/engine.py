"""Validated fan total-pressure and external-static pressure budgeting."""
from __future__ import annotations

import math

from ..engine import PA_PER_IN_WG
from ..network.models import NetworkType
from ..network.pressure_analysis import CriticalPathAnalysisResult, PressureAnalysisStatus
from .boundary import FanBoundaryInventory, validate_fan_boundary_inventory
from .models import (
    BoundaryClassification,
    FanCalculationStatus,
    FanPressureDiagnostic,
    FanPressureInput,
    FanPressurePath,
    FanPressureResult,
    FanSystemType,
    PressureBudgetLine,
    PressureComponentType,
    PressureContribution,
    PressureDataSource,
    PressureUnit,
)

CFM_TO_M3_S = 0.0004719474432
FPM_TO_M_S = 0.00508


class FanPressureCalculationError(ValueError):
    """Invalid fan pressure input or unsupported calculation request."""


def pressure_to_inwg(value: float, unit: PressureUnit) -> float:
    """Convert a validated pressure value to inches water gauge."""
    try:
        unit = PressureUnit(unit)
    except (TypeError, ValueError) as exc:
        raise FanPressureCalculationError(f"Unsupported pressure unit {unit!r}.") from exc
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        raise FanPressureCalculationError("Pressure must be finite.")
    if unit is PressureUnit.IN_WG:
        return float(value)
    if unit is PressureUnit.PA:
        return float(value) / PA_PER_IN_WG
    return float(value) * 1000.0 / PA_PER_IN_WG


def velocity_pressure_inwg(air_density_kg_m3: float, velocity_fpm: float) -> float:
    """Return rho V²/2 converted from Pa to in.w.g."""
    if not _finite_positive(air_density_kg_m3) or not _finite_nonnegative(velocity_fpm):
        raise FanPressureCalculationError("Air density must be positive and velocity must be finite and non-negative.")
    dynamic_pa = 0.5 * air_density_kg_m3 * (velocity_fpm * FPM_TO_M_S) ** 2
    return dynamic_pa / PA_PER_IN_WG


def pressure_path_from_critical_path(
    analysis: CriticalPathAnalysisResult,
    *,
    airflow_cfm: float,
    boundary: BoundaryClassification = BoundaryClassification.EXTERNAL,
    path_id: str | None = None,
) -> FanPressurePath:
    """Adapt the verified Phase 3 critical path without duplicating losses."""
    if (
        analysis.status is not PressureAnalysisStatus.COMPLETE
        or not analysis.critical_terminal_id
    ):
        raise FanPressureCalculationError(
            "A complete critical SUPPLY path is required; no pressure path was fabricated."
        )
    if not _finite_positive(airflow_cfm):
        raise FanPressureCalculationError("Path airflow must be finite and positive.")
    if analysis.network_type is NetworkType.RETURN:
        system_type = FanSystemType.RETURN
    elif analysis.network_type is NetworkType.SUPPLY:
        system_type = FanSystemType.SUPPLY
    else:
        raise FanPressureCalculationError(
            f"Unsupported critical-path network type {analysis.network_type!r}."
        )
    contributions: list[PressureContribution] = []
    for segment in analysis.critical_path_segments:
        contributions.extend((
            PressureContribution(
                component_id=f"{segment.segment_id}:straight",
                component_type=PressureComponentType.DUCT_FRICTION,
                pressure_loss=segment.straight_loss_inwg,
                pressure_unit=PressureUnit.IN_WG,
                airflow_cfm=segment.airflow_cfm,
                data_source=PressureDataSource.CALCULATED,
                boundary=boundary,
                network_id=analysis.network_id,
                segment_id=segment.segment_id,
            ),
            PressureContribution(
                component_id=f"{segment.segment_id}:fitting",
                component_type=PressureComponentType.FITTING,
                pressure_loss=segment.fitting_loss_inwg,
                pressure_unit=PressureUnit.IN_WG,
                airflow_cfm=segment.airflow_cfm,
                data_source=PressureDataSource.CALCULATED,
                boundary=boundary,
                network_id=analysis.network_id,
                segment_id=segment.segment_id,
            ),
        ))
    terminal_path = next(
        (
            item for item in analysis.terminal_paths
            if item.terminal_id == analysis.critical_terminal_id
        ),
        None,
    )
    if (
        terminal_path is not None
        and terminal_path.terminal_pressure_loss_inwg is not None
        and terminal_path.terminal_pressure_loss_inwg > 0
    ):
        terminal_airflow_cfm = airflow_cfm
        if terminal_path.segment_losses:
            # Supply paths are fan-to-terminal; explicit return paths are
            # terminal-to-fan. The terminal-side segment carries the terminal
            # airflow, which may be only a fraction of total fan airflow.
            terminal_segment = (
                terminal_path.segment_losses[0]
                if analysis.network_type is NetworkType.RETURN
                else terminal_path.segment_losses[-1]
            )
            if not _finite_positive(terminal_segment.airflow_cfm):
                raise FanPressureCalculationError(
                    "Critical terminal path has no valid terminal airflow."
                )
            terminal_airflow_cfm = terminal_segment.airflow_cfm
        try:
            terminal_source = PressureDataSource(terminal_path.terminal_pressure_data_source)
        except (TypeError, ValueError):
            terminal_source = PressureDataSource.UNKNOWN
        contributions.append(PressureContribution(
            component_id=f"{analysis.critical_terminal_id}:terminal",
            component_type=PressureComponentType.TERMINAL,
            pressure_loss=terminal_path.terminal_pressure_loss_inwg,
            pressure_unit=PressureUnit.IN_WG,
            airflow_cfm=terminal_airflow_cfm,
            data_source=terminal_source,
            boundary=boundary,
            network_id=analysis.network_id,
            source_reference=terminal_path.terminal_pressure_source_reference,
            source_revision=terminal_path.terminal_pressure_source_revision,
        ))
    return FanPressurePath(
        path_id=path_id or f"{analysis.network_id}:{analysis.critical_terminal_id}",
        system_type=system_type,
        network_id=analysis.network_id,
        design_airflow_cfm=airflow_cfm,
        contributions=tuple(contributions),
        pressure_budget_complete=analysis.pressure_budget_complete,
    )


def _finite_positive(value: object) -> bool:
    return _finite_number(value) and value > 0


def _finite_nonnegative(value: object) -> bool:
    return _finite_number(value) and value >= 0


def _finite_number(value: object) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _component_diagnostic(code: str, message: str, component_id: str | None = None, path_id: str | None = None):
    return FanPressureDiagnostic(code, message, component_id, path_id)


def _selected_paths(fan_input: FanPressureInput) -> tuple[FanPressurePath, ...]:
    expected = {
        FanSystemType.SUPPLY: {FanSystemType.SUPPLY},
        FanSystemType.RETURN: {FanSystemType.RETURN},
        FanSystemType.COMPLETE: {FanSystemType.SUPPLY, FanSystemType.RETURN},
    }[FanSystemType(fan_input.system_type)]
    return tuple(path for path in fan_input.paths if FanSystemType(path.system_type) in expected)


def calculate_fan_pressure(fan_input: FanPressureInput) -> FanPressureResult:
    """Calculate a traceable modeled pressure budget for the selected fan circuit.

    Component losses are summed once after unit normalization. Fan total pressure
    includes all selected component losses and the outlet-minus-inlet velocity
    pressure correction. External static pressure includes only contributions
    classified EXTERNAL and is returned only when reference planes and boundaries
    are explicitly defined. It is not an unconditional equipment/FESP claim.
    """
    diagnostics: list[FanPressureDiagnostic] = []
    try:
        system_type = FanSystemType(fan_input.system_type)
    except (TypeError, ValueError):
        raise FanPressureCalculationError(f"Unsupported fan system type {fan_input.system_type!r}.")
    if not isinstance(fan_input.fan_id, str) or not fan_input.fan_id.strip():
        diagnostics.append(_component_diagnostic("invalid_fan_id", "Fan ID must be a non-empty string."))
    if not _finite_positive(fan_input.design_airflow_cfm):
        diagnostics.append(_component_diagnostic("invalid_design_airflow", "Design airflow must be finite and positive."))
    if fan_input.supply_design_airflow_cfm is not None and not _finite_positive(fan_input.supply_design_airflow_cfm):
        diagnostics.append(_component_diagnostic("invalid_supply_design_airflow", "Supply design airflow must be finite and positive."))
    if fan_input.return_design_airflow_cfm is not None and not _finite_positive(fan_input.return_design_airflow_cfm):
        diagnostics.append(_component_diagnostic("invalid_return_design_airflow", "Return design airflow must be finite and positive."))
    if not _finite_positive(fan_input.air_density_kg_m3):
        diagnostics.append(_component_diagnostic("invalid_air_density", "Air density must be finite and positive."))
    if not _finite_nonnegative(fan_input.inlet_velocity_fpm) or not _finite_nonnegative(fan_input.outlet_velocity_fpm):
        diagnostics.append(_component_diagnostic("invalid_boundary_velocity", "Boundary velocities must be finite and non-negative."))

    try:
        selected_paths = _selected_paths(fan_input)
    except (KeyError, ValueError):
        selected_paths = ()
        diagnostics.append(_component_diagnostic("invalid_system_type", "Fan system type is not supported."))

    inventory_complete = False
    if not isinstance(fan_input.equipment_contributions, tuple) or any(
        not isinstance(item, PressureContribution) for item in fan_input.equipment_contributions
    ):
        diagnostics.append(_component_diagnostic(
            "invalid_equipment_contributions",
            "Equipment contributions must be a tuple of typed PressureContribution records.",
        ))
    if fan_input.boundary_inventory is None:
        diagnostics.append(_component_diagnostic(
            "fan-boundary-inventory-missing",
            "A typed, validated Fan Boundary Inventory is required before Fan Pressure is eligible.",
        ))
    elif not isinstance(fan_input.boundary_inventory, FanBoundaryInventory):
        diagnostics.append(_component_diagnostic(
            "fan-boundary-inventory-invalid",
            "Fan Boundary Inventory must be a typed FanBoundaryInventory instance.",
        ))
    else:
        inventory_paths = tuple(selected_paths)
        if fan_input.equipment_contributions:
            inventory_paths += (FanPressurePath(
                path_id=f"{fan_input.fan_id}:equipment",
                system_type=FanSystemType.SUPPLY,
                network_id=None,
                design_airflow_cfm=fan_input.design_airflow_cfm,
                contributions=fan_input.equipment_contributions,
            ),)
        inventory_validation = validate_fan_boundary_inventory(
            fan_input.boundary_inventory,
            inventory_paths,
            expected_fan_id=fan_input.fan_id,
            expected_inlet_reference=fan_input.fan_inlet_reference,
            expected_outlet_reference=fan_input.fan_outlet_reference,
        )
        inventory_complete = inventory_validation.is_complete
        for item in inventory_validation.diagnostics:
            diagnostics.append(_component_diagnostic(
                f"fan-boundary-{item.code}",
                item.message,
                item.component_id,
            ))
    expected_types = {
        FanSystemType.SUPPLY: {FanSystemType.SUPPLY},
        FanSystemType.RETURN: {FanSystemType.RETURN},
        FanSystemType.COMPLETE: {FanSystemType.SUPPLY, FanSystemType.RETURN},
    }.get(system_type, set())
    for path_candidate in fan_input.paths:
        try:
            candidate_type = FanSystemType(path_candidate.system_type)
        except (TypeError, ValueError):
            continue
        if candidate_type not in expected_types:
            diagnostics.append(_component_diagnostic(
                "unselected_path",
                f"Path {path_candidate.path_id} is not part of the explicitly selected {system_type} circuit.",
                path_id=path_candidate.path_id,
            ))
    required_types = (
        {FanSystemType.SUPPLY, FanSystemType.RETURN}
        if system_type is FanSystemType.COMPLETE
        else {system_type}
    )
    present_types = {FanSystemType(path.system_type) for path in selected_paths}
    if not required_types.issubset(present_types):
        missing = ", ".join(sorted(item.value for item in required_types - present_types))
        diagnostics.append(_component_diagnostic(
            "incomplete_system_paths",
            f"{system_type} calculation is missing required pressure path type(s): {missing}.",
        ))
    if system_type is FanSystemType.COMPLETE and present_types != {FanSystemType.SUPPLY, FanSystemType.RETURN}:
        diagnostics.append(_component_diagnostic(
            "missing_supply_or_return_path",
            "COMPLETE requires at least one SUPPLY path and at least one RETURN path.",
        ))

    path_ids: set[str] = set()
    component_ids: set[str] = set()
    lines: list[PressureBudgetLine] = []
    path_totals: dict[FanSystemType, list[tuple[str, float, float]]] = {
        FanSystemType.SUPPLY: [],
        FanSystemType.RETURN: [],
    }
    pressure_budget_complete = all(
        path.pressure_budget_complete for path in selected_paths
    )
    for path in selected_paths:
        path_type = FanSystemType(path.system_type)
        if not isinstance(path.path_id, str) or not path.path_id.strip() or path.path_id in path_ids:
            diagnostics.append(_component_diagnostic("duplicate_or_invalid_path_id", f"Invalid or duplicate path ID {path.path_id!r}." , path_id=path.path_id))
        path_ids.add(path.path_id)
        if not path.pressure_budget_complete:
            diagnostics.append(_component_diagnostic(
                "incomplete_terminal_pressure_budget",
                "Terminal/diffuser pressure loss is missing from the pressure budget.",
                path_id=path.path_id,
            ))
        if not path.contributions:
            diagnostics.append(_component_diagnostic(
                "missing_pressure_contribution",
                f"Path {path.path_id} has no pressure contributions; no zero-loss default was applied.",
                path_id=path.path_id,
            ))
        if not _finite_positive(path.design_airflow_cfm):
            diagnostics.append(_component_diagnostic("invalid_path_airflow", f"Path {path.path_id} airflow must be finite and positive.", path_id=path.path_id))
        path_total = 0.0
        path_external_total = 0.0
        for component in path.contributions:
            if component.component_id in component_ids:
                diagnostics.append(_component_diagnostic("duplicate_component_id", f"Duplicate pressure component ID {component.component_id}.", component.component_id, path.path_id))
            component_ids.add(component.component_id)
            if not isinstance(component.component_id, str) or not component.component_id.strip():
                diagnostics.append(_component_diagnostic("invalid_component_id", "Component ID must be non-empty.", component.component_id, path.path_id))
            if not _finite_nonnegative(component.pressure_loss):
                diagnostics.append(_component_diagnostic("invalid_pressure_loss", f"Component {component.component_id} pressure loss must be finite and non-negative.", component.component_id, path.path_id))
                continue
            if not _finite_positive(component.airflow_cfm):
                diagnostics.append(_component_diagnostic("invalid_component_airflow", f"Component {component.component_id} airflow must be finite and positive.", component.component_id, path.path_id))
                continue
            try:
                loss_inwg = pressure_to_inwg(component.pressure_loss, component.pressure_unit)
                component_type = PressureComponentType(component.component_type)
                source = PressureDataSource(component.data_source)
                boundary = BoundaryClassification(component.boundary)
            except (FanPressureCalculationError, TypeError, ValueError) as exc:
                diagnostics.append(_component_diagnostic("invalid_component_metadata", str(exc), component.component_id, path.path_id))
                continue
            if component.reference_velocity_fpm is not None and not _finite_nonnegative(component.reference_velocity_fpm):
                diagnostics.append(_component_diagnostic("invalid_reference_velocity", f"Component {component.component_id} reference velocity is invalid.", component.component_id, path.path_id))
                continue
            if component_type is PressureComponentType.TERMINAL and (
                source is PressureDataSource.UNKNOWN
                or not isinstance(component.source_reference, str)
                or not component.source_reference.strip()
                or not isinstance(component.source_revision, str)
                or not component.source_revision.strip()
            ):
                diagnostics.append(_component_diagnostic(
                    "missing_terminal_pressure_provenance",
                    f"Terminal {component.component_id} pressure loss lacks valid source/reference/revision evidence.",
                    component.component_id,
                    path.path_id,
                ))
            path_total += loss_inwg
            if boundary is BoundaryClassification.EXTERNAL:
                path_external_total += loss_inwg
            lines.append(PressureBudgetLine(
                component_id=component.component_id,
                component_type=component_type,
                system_type=path_type,
                pressure_loss_inwg=loss_inwg,
                airflow_cfm=component.airflow_cfm,
                data_source=source,
                boundary=boundary,
                network_id=component.network_id or path.network_id,
                segment_id=component.segment_id,
                reference_velocity_fpm=component.reference_velocity_fpm,
                source_reference=component.source_reference,
                source_revision=component.source_revision,
            ))
        if math.isfinite(path_total) and math.isfinite(path_external_total):
            path_totals[path_type].append((path.path_id, path_total, path_external_total))
        else:
            diagnostics.append(_component_diagnostic("path_pressure_overflow", f"Path {path.path_id} pressure total is not finite.", path_id=path.path_id))

    equipment_total = 0.0
    equipment_external_total = 0.0
    for component in fan_input.equipment_contributions:
        if component.component_id in component_ids:
            diagnostics.append(_component_diagnostic("duplicate_component_id", f"Duplicate pressure component ID {component.component_id}.", component.component_id))
        component_ids.add(component.component_id)
        if not _finite_nonnegative(component.pressure_loss) or not _finite_positive(component.airflow_cfm):
            diagnostics.append(_component_diagnostic("invalid_equipment_pressure", f"Equipment component {component.component_id!r} requires finite non-negative pressure and positive airflow.", component.component_id))
            continue
        try:
            loss_inwg = pressure_to_inwg(component.pressure_loss, component.pressure_unit)
            component_type = PressureComponentType(component.component_type)
            source = PressureDataSource(component.data_source)
            boundary = BoundaryClassification(component.boundary)
        except (FanPressureCalculationError, TypeError, ValueError) as exc:
            diagnostics.append(_component_diagnostic("invalid_equipment_metadata", str(exc), component.component_id))
            continue
        equipment_total += loss_inwg
        if boundary is BoundaryClassification.EXTERNAL:
            equipment_external_total += loss_inwg
        lines.append(PressureBudgetLine(
            component_id=component.component_id,
            component_type=component_type,
            system_type=FanSystemType.COMPLETE,
            pressure_loss_inwg=loss_inwg,
            airflow_cfm=component.airflow_cfm,
            data_source=source,
            boundary=boundary,
            network_id=component.network_id,
            segment_id=component.segment_id,
            reference_velocity_fpm=component.reference_velocity_fpm,
            source_reference=component.source_reference,
            source_revision=component.source_revision,
        ))

    # Parallel terminal paths carry portions of fan airflow. Validate the sum
    # per airside system rather than requiring each branch to carry total flow.
    for path_type in required_types:
        type_paths = [
            path for path in selected_paths
            if FanSystemType(path.system_type) is path_type
            and _finite_positive(path.design_airflow_cfm)
        ]
        if type_paths and _finite_positive(fan_input.design_airflow_cfm):
            path_airflow_total = math.fsum(path.design_airflow_cfm for path in type_paths)
            target_airflow = (
                fan_input.supply_design_airflow_cfm
                if path_type is FanSystemType.SUPPLY
                else fan_input.return_design_airflow_cfm
            )
            if target_airflow is None:
                target_airflow = fan_input.design_airflow_cfm
            if not _finite_positive(target_airflow):
                diagnostics.append(_component_diagnostic(
                    "invalid_side_design_airflow",
                    f"{path_type.value} design airflow must be finite and positive.",
                ))
                continue
            if not math.isclose(
                path_airflow_total,
                target_airflow,
                rel_tol=1e-3,
                abs_tol=1.0,
            ):
                diagnostics.append(_component_diagnostic(
                    "path_airflow_mismatch",
                    (
                        f"Sum of {path_type.value} path airflows "
                        f"({path_airflow_total:g} CFM) does not match declared "
                        f"{path_type.value} design airflow ({target_airflow:g} CFM)."
                    ),
                ))

    # Parallel paths share the same pressure differential. Select the highest
    # loss path per side; complete circuits combine critical supply and return.
    critical_paths = {
        path_type: (min(paths, key=lambda item: (-item[1], item[0])) if paths else None)
        for path_type, paths in path_totals.items()
    }
    supply_critical = critical_paths[FanSystemType.SUPPLY]
    return_critical = critical_paths[FanSystemType.RETURN]
    supply_total = supply_critical[1] if supply_critical else None
    return_total = return_critical[1] if return_critical else None
    selected_critical_paths = [
        item for item in (supply_critical, return_critical) if item is not None
    ]
    component_total = math.fsum(item[1] for item in selected_critical_paths) + equipment_total
    # External static can be governed by a different branch when internal
    # equipment losses differ, so select external-only critical paths separately.
    external_critical_paths = [
        min(paths, key=lambda item: (-item[2], item[0]))
        for paths in path_totals.values()
        if paths
    ]
    external_total = math.fsum(item[2] for item in external_critical_paths) + equipment_external_total

    blocking_codes = {
        "invalid_fan_id",
        "invalid_design_airflow",
        "invalid_supply_design_airflow",
        "invalid_return_design_airflow",
        "invalid_side_design_airflow",
        "invalid_air_density",
        "invalid_boundary_velocity",
        "invalid_system_type",
        "incomplete_system_paths",
        "incomplete_terminal_pressure_budget",
        "missing_supply_or_return_path",
        "duplicate_or_invalid_path_id",
        "invalid_path_airflow",
        "path_airflow_mismatch",
        "duplicate_component_id",
        "invalid_component_id",
        "invalid_pressure_loss",
        "invalid_component_airflow",
        "invalid_component_metadata",
        "invalid_equipment_contributions",
        "invalid_equipment_pressure",
        "invalid_equipment_metadata",
        "missing_terminal_pressure_provenance",
        "invalid_reference_velocity",
            "path_pressure_overflow",
            "missing_pressure_contribution",
            "unselected_path",
        }
    has_blocking_diagnostics = any(
        item.code in blocking_codes or item.code.startswith("fan-boundary-")
        for item in diagnostics
    )
    inlet_vp = outlet_vp = total_pressure = external_static = None
    if _finite_positive(fan_input.air_density_kg_m3) and _finite_nonnegative(fan_input.inlet_velocity_fpm) and _finite_nonnegative(fan_input.outlet_velocity_fpm):
        inlet_vp = velocity_pressure_inwg(fan_input.air_density_kg_m3, fan_input.inlet_velocity_fpm)
        outlet_vp = velocity_pressure_inwg(fan_input.air_density_kg_m3, fan_input.outlet_velocity_fpm)
        if pressure_budget_complete and not has_blocking_diagnostics and math.isfinite(component_total):
            total_pressure = component_total + outlet_vp - inlet_vp
    if not inventory_complete or has_blocking_diagnostics or not pressure_budget_complete:
        external_static = None
    elif (
        fan_input.boundaries_defined
        and fan_input.fan_inlet_reference
        and fan_input.fan_outlet_reference
    ):
        external_static = external_total
    elif fan_input.boundaries_defined:
        diagnostics.append(_component_diagnostic(
            "incomplete_fan_reference_planes",
            "Both fan inlet and outlet reference planes are required for external static pressure.",
        ))
    else:
        diagnostics.append(_component_diagnostic(
            "undefined_fan_boundaries",
            "Fan reference boundaries are not declared; FESP is not reported.",
        ))

    if has_blocking_diagnostics:
        status = FanCalculationStatus.INCOMPLETE
    elif (
        not inventory_complete
        or not pressure_budget_complete
        or not fan_input.boundaries_defined
        or not fan_input.fan_inlet_reference
        or not fan_input.fan_outlet_reference
    ):
        status = FanCalculationStatus.PRELIMINARY
    else:
        status = FanCalculationStatus.COMPLETE_MODELLED
    assumptions = (
        "Component losses are summed along each path after conversion to in.w.g.; parallel paths are compared and only the governing path is selected. Parallel path airflows are summed per airside system and checked against fan design airflow.",
        "Fan total pressure includes outlet velocity pressure minus inlet velocity pressure.",
        "External static pressure uses the maximum external-only path loss and requires declared fan reference planes.",
        "This is a modeled pressure budget, not an unconditional equipment-certified FESP selection.",
    )
    return FanPressureResult(
        fan_id=fan_input.fan_id,
        system_type=system_type,
        pressure_unit=PressureUnit.IN_WG,
        design_airflow_cfm=fan_input.design_airflow_cfm,
        supply_pressure_loss_inwg=supply_total,
        return_pressure_loss_inwg=return_total,
        component_pressure_loss_inwg=component_total if not has_blocking_diagnostics else None,
        inlet_velocity_pressure_inwg=inlet_vp,
        outlet_velocity_pressure_inwg=outlet_vp,
        fan_total_pressure_inwg=total_pressure,
        fan_external_static_pressure_inwg=external_static,
        fesp_is_authoritative=False,
        status=status,
        lines=tuple(sorted(lines, key=lambda item: item.component_id)),
        diagnostics=tuple(sorted(diagnostics, key=lambda item: (item.code, item.path_id or "", item.component_id or "", item.message))),
        assumptions=assumptions,
        equipment_pressure_loss_inwg=equipment_total if not has_blocking_diagnostics else None,
        return_design_airflow_cfm=(
            fan_input.return_design_airflow_cfm
            if fan_input.return_design_airflow_cfm is not None
            else None
        ),
    )


__all__ = ["FanPressureCalculationError", "calculate_fan_pressure", "pressure_path_from_critical_path", "pressure_to_inwg", "velocity_pressure_inwg"]
