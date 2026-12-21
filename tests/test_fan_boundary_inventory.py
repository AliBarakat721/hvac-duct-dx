import pytest

from duct_design.fan.boundary import (
    EQUIPMENT_BOUNDARY_COMPONENT_TYPES,
    FanBoundaryInventory,
    FanBoundaryInventoryItem,
    FanEquipmentArrangement,
    InventoryDisposition,
    validate_fan_boundary_inventory,
)
from duct_design.fan.models import (
    BoundaryClassification,
    FanPressurePath,
    FanSystemType,
    PressureComponentType,
    PressureContribution,
    PressureDataSource,
    PressureUnit,
)


def _contribution(
    component_id="FILTER-1",
    *,
    component_type=PressureComponentType.FILTER,
    boundary=BoundaryClassification.INTERNAL,
    airflow=1000.0,
    source_reference="manufacturer-submittal-123",
    source_revision="Rev-C",
):
    return PressureContribution(
        component_id=component_id,
        component_type=component_type,
        pressure_loss=0.35,
        pressure_unit=PressureUnit.IN_WG,
        airflow_cfm=airflow,
        data_source=PressureDataSource.MANUFACTURER,
        boundary=boundary,
        source_reference=source_reference,
        source_revision=source_revision,
    )


def _inventory(*, items=None, reviewed=None, arrangement=FanEquipmentArrangement.DRAW_THROUGH, description=None):
    return FanBoundaryInventory(
        fan_id="AHU-01",
        arrangement=arrangement,
        inlet_reference="AHU inlet plane",
        outlet_reference="AHU discharge plane",
        reviewed_component_types=tuple(reviewed if reviewed is not None else EQUIPMENT_BOUNDARY_COMPONENT_TYPES),
        components=tuple(items if items is not None else (
            FanBoundaryInventoryItem(
                "FILTER-1",
                PressureComponentType.FILTER,
                InventoryDisposition.INSTALLED,
                BoundaryClassification.INTERNAL,
            ),
        )),
        arrangement_description=description,
    )


def _paths(*contributions):
    return (FanPressurePath("SUPPLY-CRITICAL", FanSystemType.SUPPLY, "SUP-01", 1000, tuple(contributions)),)


def test_complete_inventory_requires_explicit_review_and_traceable_installed_component():
    result = validate_fan_boundary_inventory(
        _inventory(),
        _paths(_contribution()),
        expected_fan_id="AHU-01",
    )
    assert result.is_complete
    assert result.diagnostics == ()
    assert result.installed_component_ids == ("FILTER-1",)


def test_all_component_classes_can_be_explicitly_reviewed_not_installed():
    result = validate_fan_boundary_inventory(
        _inventory(items=[
            FanBoundaryInventoryItem(
                f"{kind.value}-NONE",
                kind,
                InventoryDisposition.NOT_INSTALLED,
            )
            for kind in EQUIPMENT_BOUNDARY_COMPONENT_TYPES
        ]),
        _paths(),
    )
    assert result.is_complete


def test_missing_component_class_review_blocks_inventory():
    reviewed = EQUIPMENT_BOUNDARY_COMPONENT_TYPES[:-1]
    result = validate_fan_boundary_inventory(_inventory(reviewed=reviewed), _paths(_contribution()))
    assert not result.is_complete
    assert any(item.code == "unreviewed_component_class" for item in result.diagnostics)


def test_unknown_component_presence_blocks_inventory():
    result = validate_fan_boundary_inventory(
        _inventory(items=[
            FanBoundaryInventoryItem(
                "FILTER-1", PressureComponentType.FILTER, InventoryDisposition.UNKNOWN,
            )
        ]),
        _paths(),
    )
    assert not result.is_complete
    assert any(item.code == "unknown_component_presence" for item in result.diagnostics)


def test_installed_component_without_pressure_contribution_is_blocked_not_zero():
    result = validate_fan_boundary_inventory(_inventory(), _paths())
    assert not result.is_complete
    assert any(item.code == "missing_component_pressure" for item in result.diagnostics)


def test_not_installed_component_with_pressure_contribution_is_rejected():
    result = validate_fan_boundary_inventory(
        _inventory(items=[
            FanBoundaryInventoryItem(
                "FILTER-1", PressureComponentType.FILTER, InventoryDisposition.NOT_INSTALLED,
            )
        ]),
        _paths(_contribution()),
    )
    assert not result.is_complete
    assert any(item.code == "not_installed_component_has_pressure" for item in result.diagnostics)


def test_component_type_and_boundary_mismatch_are_rejected():
    item = FanBoundaryInventoryItem(
        "FILTER-1", PressureComponentType.FILTER, InventoryDisposition.INSTALLED,
        BoundaryClassification.EXTERNAL,
    )
    result = validate_fan_boundary_inventory(
        _inventory(items=[item]),
        _paths(_contribution(component_type=PressureComponentType.COOLING_COIL)),
    )
    assert not result.is_complete
    codes = {diagnostic.code for diagnostic in result.diagnostics}
    assert {"component_type_mismatch", "component_boundary_mismatch"} <= codes


def test_missing_source_reference_or_revision_is_rejected():
    result = validate_fan_boundary_inventory(
        _inventory(),
        _paths(_contribution(source_reference=None, source_revision=None)),
    )
    assert not result.is_complete
    assert {item.code for item in result.diagnostics} >= {
        "missing_pressure_source_reference", "missing_pressure_source_revision",
    }


def test_duplicate_inventory_and_pressure_ids_are_rejected():
    item = FanBoundaryInventoryItem(
        "FILTER-1", PressureComponentType.FILTER, InventoryDisposition.INSTALLED,
        BoundaryClassification.INTERNAL,
    )
    result = validate_fan_boundary_inventory(
        _inventory(items=[item, item]),
        _paths(_contribution(), _contribution()),
    )
    assert not result.is_complete
    codes = {item.code for item in result.diagnostics}
    assert {"duplicate_inventory_component_id", "duplicate_pressure_component_id"} <= codes


def test_undeclared_equipment_pressure_component_is_rejected():
    result = validate_fan_boundary_inventory(_inventory(items=[]), _paths(_contribution()))
    assert not result.is_complete
    assert any(item.code == "undeclared_equipment_component" for item in result.diagnostics)


def test_custom_arrangement_requires_documented_topology():
    result = validate_fan_boundary_inventory(
        _inventory(arrangement=FanEquipmentArrangement.CUSTOM),
        _paths(_contribution()),
    )
    assert not result.is_complete
    assert any(item.code == "missing_custom_arrangement_description" for item in result.diagnostics)


def test_inventory_must_match_selected_fan():
    result = validate_fan_boundary_inventory(
        _inventory(),
        _paths(_contribution()),
        expected_fan_id="AHU-02",
    )
    assert not result.is_complete
    assert any(item.code == "fan_id_mismatch" for item in result.diagnostics)
