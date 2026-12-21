"""Independent arithmetic benchmarks for pressure calculations.

Cases use stated SI/customary conversions and governing equations rather than
expected values copied from production outputs. Reference values were calculated
separately with the listed equations; tolerances cover numeric rounding only,
not model or source-data uncertainty.
"""
import pytest

import duct_design.engine as duct_engine
from duct_design.fan.boundary import (
    EQUIPMENT_BOUNDARY_COMPONENT_TYPES,
    FanBoundaryInventory,
    FanBoundaryInventoryItem,
    FanEquipmentArrangement,
    InventoryDisposition,
)
from duct_design import (
    BoundaryClassification,
    CoefficientSource,
    CoefficientValidity,
    DuctDesignOptions,
    DuctSegmentInput,
    FanPressureInput,
    FanPressurePath,
    FittingCoefficient,
    FittingInput,
    FittingType,
    PressureComponentType,
    PressureContribution,
    PressureDataSource,
    PressureUnit,
    ReferenceVelocity,
    calculate_fan_pressure,
    calculate_fitting_loss,
    evaluate_rectangular_duct,
)


def test_rectangular_duct_darcy_weisbach_benchmark(monkeypatch):
    """B-DUCT-01: 800 CFM through 12x8 in, 100 ft, K=0.5.

    Source basis: ideal-gas density and Sutherland viscosity at 20 C and
    101.325 kPa; Huebscher equivalent diameter; Colebrook-White Darcy factor;
    Darcy-Weisbach straight loss; aggregate fitting loss K*rho*V^2/2.
    An independent Newton solve of Colebrook gives f=0.019149559879 and
    straight/fitting losses of 0.224414320790/0.044910169670 in.w.g.
    """
    class FormulaOnlyCatalog:
        def get_air_properties(self, *_args, **_kwargs):
            return None

        def get_air_viscosity(self, *_args, **_kwargs):
            return None

        def get_conversion_factor(self, _name):
            return None

    # Keep this independent arithmetic benchmark isolated from the runtime
    # reference catalog so it continues to verify the formula fallback.
    monkeypatch.setattr(duct_engine, "_DUCT_CATALOG", FormulaOnlyCatalog())

    result = evaluate_rectangular_duct(
        DuctSegmentInput("B-DUCT-01", airflow_cfm=800, length_ft=100, fitting_k=0.5),
        width_in=12,
        height_in=8,
        options=DuctDesignOptions(),
    )

    assert result.darcy_friction_factor == pytest.approx(0.019149559879, rel=1e-8)
    assert result.straight_friction_loss_inwg == pytest.approx(
        0.224414320790, rel=1e-8
    )
    assert result.fitting_loss_inwg == pytest.approx(0.044910169670, rel=1e-8)
    assert result.total_modeled_loss_inwg == pytest.approx(0.269324490461, rel=1e-8)


def test_fitting_dynamic_pressure_conversion_benchmark():
    """B-FIT-01: K=0.5, rho=1.2 kg/m3, Vref=1000 fpm.

    Source basis: 1 fpm = 0.00508 m/s, delta-P=K*rho*V^2/2, and
    1 in.w.g. = 249.08891 Pa. The independently calculated loss is
    7.74192 Pa = 0.031080950172 in.w.g.
    """
    result = calculate_fitting_loss(
        FittingInput(
            fitting_id="B-FIT-01",
            segment_id="B-SEG-01",
            fitting_type=FittingType.ELBOW_90_RECTANGULAR,
            airflow_cfm=500,
            air_density_kg_m3=1.2,
            coefficient=FittingCoefficient(
                coefficient_id="B-K-050",
                fitting_type=FittingType.ELBOW_90_RECTANGULAR,
                k=0.5,
                reference_velocity=ReferenceVelocity.USER_DEFINED,
                source=CoefficientSource.USER_SUPPLIED,
                source_reference="independent arithmetic benchmark only",
                validity=CoefficientValidity.PROVISIONAL,
            ),
            reference_velocity_fpm=1000,
        )
    )

    assert result.pressure_loss_pa == pytest.approx(7.74192, abs=1e-10)
    assert result.pressure_loss_inwg == pytest.approx(0.031080950172, rel=1e-8)


def test_fan_pressure_budget_and_velocity_correction_benchmark():
    """B-FAN-01: two losses (100 Pa external, 50 Pa internal).

    Source basis: component losses are normalized by 249.08891 Pa/in.w.g.;
    fan total pressure adds outlet-minus-inlet velocity pressure, each
    rho*V^2/2 at 1.2 kg/m3 and velocities 800/400 fpm. Expected total is
    0.632032326128 in.w.g.; external-only static budget is 0.401463075976.
    """
    inventory = FanBoundaryInventory(
        fan_id="B-FAN-01",
        arrangement=FanEquipmentArrangement.DRAW_THROUGH,
        inlet_reference="B-INLET",
        outlet_reference="B-OUTLET",
        reviewed_component_types=tuple(EQUIPMENT_BOUNDARY_COMPONENT_TYPES),
        components=tuple(
            FanBoundaryInventoryItem(
                "B-INT-01" if kind is PressureComponentType.FILTER else f"NOT-INSTALLED-{kind.value}",
                kind,
                (
                    InventoryDisposition.INSTALLED
                    if kind is PressureComponentType.FILTER
                    else InventoryDisposition.NOT_INSTALLED
                ),
                BoundaryClassification.INTERNAL if kind is PressureComponentType.FILTER else None,
            )
            for kind in EQUIPMENT_BOUNDARY_COMPONENT_TYPES
        ),
    )
    result = calculate_fan_pressure(
        FanPressureInput(
            fan_id="B-FAN-01",
            system_type="SUPPLY",
            design_airflow_cfm=1000,
            paths=(
                FanPressurePath(
                    path_id="B-PATH-01",
                    system_type="SUPPLY",
                    network_id="B-NET-01",
                    design_airflow_cfm=1000,
                    contributions=(
                        PressureContribution(
                            component_id="B-EXT-01",
                            component_type=PressureComponentType.DUCT_FRICTION,
                            pressure_loss=100,
                            pressure_unit=PressureUnit.PA,
                            airflow_cfm=1000,
                            data_source=PressureDataSource.CALCULATED,
                            boundary=BoundaryClassification.EXTERNAL,
                        ),
                        PressureContribution(
                            component_id="B-INT-01",
                            component_type=PressureComponentType.FILTER,
                            pressure_loss=50,
                            pressure_unit=PressureUnit.PA,
                            airflow_cfm=1000,
                            data_source=PressureDataSource.MANUFACTURER,
                            boundary=BoundaryClassification.INTERNAL,
                            source_reference="B-FILTER-submittal",
                            source_revision="Rev-B",
                        ),
                    ),
                ),
            ),
            fan_inlet_reference="B-INLET",
            fan_outlet_reference="B-OUTLET",
            air_density_kg_m3=1.2,
            inlet_velocity_fpm=400,
            outlet_velocity_fpm=800,
            boundaries_defined=True,
            known_components_complete=True,
            boundary_inventory=inventory,
        )
    )

    assert result.component_pressure_loss_inwg == pytest.approx(
        0.602194613963, rel=1e-8
    )
    assert result.fan_total_pressure_inwg == pytest.approx(
        0.632032326128, rel=1e-8
    )
    assert result.fan_external_static_pressure_inwg == pytest.approx(
        0.401463075976, rel=1e-8
    )
    assert not result.fesp_is_authoritative
