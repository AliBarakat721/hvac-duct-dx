"""Typed fan equipment-boundary inventory and fail-closed validation.

This module validates declared equipment-side components against the existing
fan pressure paths. It does not calculate pressure losses or infer absent
components; the existing fan pressure engine remains the sole calculator.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum

from .models import (
    BoundaryClassification,
    FanPressurePath,
    PressureComponentType,
    PressureContribution,
    PressureDataSource,
)

EQUIPMENT_BOUNDARY_COMPONENT_TYPES = (
    PressureComponentType.FILTER,
    PressureComponentType.COOLING_COIL,
    PressureComponentType.HEATING_COIL,
    PressureComponentType.DAMPER,
    PressureComponentType.EQUIPMENT,
    PressureComponentType.LOUVER,
    PressureComponentType.ATTENUATOR,
    PressureComponentType.OTHER,
)


class FanEquipmentArrangement(StrEnum):
    DRAW_THROUGH = "DRAW_THROUGH"
    BLOW_THROUGH = "BLOW_THROUGH"
    CUSTOM = "CUSTOM"


class InventoryDisposition(StrEnum):
    INSTALLED = "INSTALLED"
    NOT_INSTALLED = "NOT_INSTALLED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class FanBoundaryInventoryItem:
    """One uniquely identified equipment-side pressure component declaration."""

    component_id: str
    component_type: PressureComponentType
    disposition: InventoryDisposition
    boundary: BoundaryClassification | None = None


@dataclass(frozen=True)
class FanBoundaryInventory:
    """Explicit equipment configuration and reviewed component-class coverage."""

    fan_id: str
    arrangement: FanEquipmentArrangement
    inlet_reference: str
    outlet_reference: str
    reviewed_component_types: tuple[PressureComponentType, ...]
    components: tuple[FanBoundaryInventoryItem, ...] = ()
    arrangement_description: str | None = None


@dataclass(frozen=True)
class FanBoundaryInventoryDiagnostic:
    code: str
    message: str
    component_id: str | None = None


@dataclass(frozen=True)
class FanBoundaryInventoryValidation:
    is_complete: bool
    diagnostics: tuple[FanBoundaryInventoryDiagnostic, ...]
    installed_component_ids: tuple[str, ...]


def validate_fan_boundary_inventory(
    inventory: FanBoundaryInventory,
    paths: tuple[FanPressurePath, ...],
    *,
    expected_fan_id: str | None = None,
    expected_inlet_reference: str | None = None,
    expected_outlet_reference: str | None = None,
) -> FanBoundaryInventoryValidation:
    """Validate declared equipment components against traceable path contributions.

    Every equipment component class must be explicitly reviewed. Each installed
    component must map to exactly one pressure contribution with matching type,
    internal/external classification, source reference/revision, and airflow.
    A NOT_INSTALLED declaration must not have a pressure contribution. UNKNOWN,
    missing coverage, duplicates, and mismatches fail closed.
    """
    diagnostics: list[FanBoundaryInventoryDiagnostic] = []

    def add(code: str, message: str, component_id: str | None = None) -> None:
        diagnostics.append(FanBoundaryInventoryDiagnostic(code, message, component_id))

    if not isinstance(inventory.fan_id, str) or not inventory.fan_id.strip():
        add("invalid_fan_id", "Fan inventory must identify a non-empty fan ID.")
    if expected_fan_id is not None and inventory.fan_id != expected_fan_id:
        add("fan_id_mismatch", "Inventory fan ID does not match the selected fan.")
    try:
        arrangement = FanEquipmentArrangement(inventory.arrangement)
    except (TypeError, ValueError):
        arrangement = None
        add("invalid_equipment_arrangement", "A supported fan equipment arrangement is required.")
    if not isinstance(inventory.inlet_reference, str) or not inventory.inlet_reference.strip():
        add("missing_inlet_reference", "Fan inlet reference plane must be declared.")
    if not isinstance(inventory.outlet_reference, str) or not inventory.outlet_reference.strip():
        add("missing_outlet_reference", "Fan outlet reference plane must be declared.")
    if expected_inlet_reference is not None and inventory.inlet_reference != expected_inlet_reference:
        add("fan_inlet_reference_mismatch", "Inventory inlet reference plane does not match the selected Fan Boundary.")
    if expected_outlet_reference is not None and inventory.outlet_reference != expected_outlet_reference:
        add("fan_outlet_reference_mismatch", "Inventory outlet reference plane does not match the selected Fan Boundary.")
    if arrangement is FanEquipmentArrangement.CUSTOM and not (
        isinstance(inventory.arrangement_description, str)
        and inventory.arrangement_description.strip()
    ):
        add("missing_custom_arrangement_description", "CUSTOM arrangement requires a documented topology description.")

    reviewed: set[PressureComponentType] = set()
    for raw_type in inventory.reviewed_component_types:
        try:
            component_type = PressureComponentType(raw_type)
        except (TypeError, ValueError):
            add("invalid_reviewed_component_type", f"Unsupported reviewed component type {raw_type!r}.")
            continue
        if component_type not in EQUIPMENT_BOUNDARY_COMPONENT_TYPES:
            add("invalid_reviewed_component_type", f"{component_type.value} is not an equipment-boundary inventory class.")
            continue
        if component_type in reviewed:
            add("duplicate_reviewed_component_type", f"{component_type.value} was declared reviewed more than once.")
        reviewed.add(component_type)
    for required_type in EQUIPMENT_BOUNDARY_COMPONENT_TYPES:
        if required_type not in reviewed:
            add("unreviewed_component_class", f"{required_type.value} has no explicit installed/not-installed review.")

    contributions: dict[str, list[PressureContribution]] = {}
    for path in paths:
        for contribution in path.contributions:
            contributions.setdefault(contribution.component_id, []).append(contribution)

    seen_ids: set[str] = set()
    installed_ids: list[str] = []
    for item in inventory.components:
        component_id = item.component_id
        if not isinstance(component_id, str) or not component_id.strip():
            add("invalid_inventory_component_id", "Inventory component ID must be non-empty.", component_id)
            continue
        if component_id in seen_ids:
            add("duplicate_inventory_component_id", "Inventory component ID is duplicated.", component_id)
            continue
        seen_ids.add(component_id)
        try:
            component_type = PressureComponentType(item.component_type)
            disposition = InventoryDisposition(item.disposition)
        except (TypeError, ValueError):
            add("invalid_inventory_component_metadata", "Inventory component type or disposition is unsupported.", component_id)
            continue
        if component_type not in EQUIPMENT_BOUNDARY_COMPONENT_TYPES:
            add("invalid_inventory_component_type", "Duct, fitting, and terminal losses are represented by network paths, not equipment inventory rows.", component_id)
            continue
        matching = contributions.get(component_id, [])
        if disposition is InventoryDisposition.UNKNOWN:
            add("unknown_component_presence", "Component presence is unknown; inventory cannot be complete.", component_id)
            continue
        if disposition is InventoryDisposition.NOT_INSTALLED:
            if matching:
                add("not_installed_component_has_pressure", "A component declared NOT_INSTALLED has a pressure contribution.", component_id)
            if item.boundary is not None:
                add("not_installed_component_has_boundary", "A NOT_INSTALLED component must not claim an internal/external boundary.", component_id)
            continue
        installed_ids.append(component_id)
        if not isinstance(item.boundary, BoundaryClassification):
            try:
                item_boundary = BoundaryClassification(item.boundary)
            except (TypeError, ValueError):
                add("missing_component_boundary", "Installed component requires INTERNAL or EXTERNAL classification.", component_id)
                continue
        else:
            item_boundary = item.boundary
        if len(matching) != 1:
            add(
                "missing_component_pressure" if not matching else "duplicate_component_pressure",
                "Installed component must map to exactly one pressure contribution.",
                component_id,
            )
            continue
        contribution = matching[0]
        try:
            contribution_type = PressureComponentType(contribution.component_type)
            contribution_boundary = BoundaryClassification(contribution.boundary)
            contribution_source = PressureDataSource(contribution.data_source)
        except (TypeError, ValueError):
            add("invalid_component_pressure_metadata", "Pressure contribution type, boundary, or source is unsupported.", component_id)
            continue
        if contribution_source is PressureDataSource.UNKNOWN:
            add("unknown_pressure_data_source", "Installed component pressure requires an explicit manufacturer, measured, calculated, or user-provided source classification.", component_id)
        if contribution_type is not component_type:
            add("component_type_mismatch", "Inventory and pressure contribution component types differ.", component_id)
        if contribution_boundary is not item_boundary:
            add("component_boundary_mismatch", "Inventory and pressure contribution boundary classifications differ.", component_id)
        if not isinstance(contribution.source_reference, str) or not contribution.source_reference.strip():
            add("missing_pressure_source_reference", "Installed component pressure requires a source/document/measurement reference.", component_id)
        if not isinstance(contribution.source_revision, str) or not contribution.source_revision.strip():
            add("missing_pressure_source_revision", "Installed component pressure requires a source revision/version.", component_id)
        if (
            not isinstance(contribution.airflow_cfm, (int, float))
            or isinstance(contribution.airflow_cfm, bool)
            or not math.isfinite(contribution.airflow_cfm)
            or contribution.airflow_cfm <= 0
        ):
            add("invalid_component_airflow", "Installed component pressure requires finite positive airflow.", component_id)

    for component_id, matching in contributions.items():
        if len(matching) > 1:
            add("duplicate_pressure_component_id", "Pressure component ID occurs more than once across selected paths.", component_id)
        for contribution in matching:
            try:
                component_type = PressureComponentType(contribution.component_type)
            except (TypeError, ValueError):
                continue
            if component_type in EQUIPMENT_BOUNDARY_COMPONENT_TYPES and component_id not in seen_ids:
                add("undeclared_equipment_component", "Equipment-side pressure contribution is missing from the boundary inventory.", component_id)
                break

    ordered = tuple(sorted(diagnostics, key=lambda item: (item.code, item.component_id or "", item.message)))
    return FanBoundaryInventoryValidation(
        is_complete=not ordered,
        diagnostics=ordered,
        installed_component_ids=tuple(sorted(installed_ids)),
    )
