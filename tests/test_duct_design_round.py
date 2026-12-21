import math

import pytest

from duct_design import (
    DuctDesignCalculationError,
    RoundDuctInput,
    RoundDuctOptions,
    equivalent_rectangular_dimensions,
    evaluate_round_duct,
    rectangular_equivalent_diameter_in,
    size_round_duct,
)


def test_round_velocity_uses_actual_circular_area():
    result = evaluate_round_duct(
        RoundDuctInput("R1", 1000, 50), 12, RoundDuctOptions()
    )
    expected_area = math.pi * 12**2 / 4
    assert result.area_sq_in == pytest.approx(expected_area)
    # The authoritative duct catalog stores 0.47195 L/s per CFM (2 dp).
    # Evaluate the reference with that same published conversion precision.
    expected_velocity_fpm = (
        1000 * 0.47195 / 1000
        / (expected_area * 0.0254**2)
        * 196.850394
    )
    assert result.velocity_fpm == pytest.approx(expected_velocity_fpm, rel=1e-9)



def test_round_network_sizing_uses_the_project_catalog_roughness(monkeypatch):
    from duct_design import round as round_module
    from duct_design.engine import DuctDesignOptions
    from duct_design.network.models import DuctShape
    from duct_design.network.network_engine import _size_segment

    class Catalog:
        def __init__(self):
            self.roughness_calls = []

        def get_conversion_factor(self, name):
            assert name == "L/s per cfm"
            return 0.47195

        def get_duct_roughness(self, material, condition):
            self.roughness_calls.append((material, condition))
            return {"roughness_mm": 0.8}

    catalog = Catalog()
    monkeypatch.setattr(round_module, "_DUCT_CATALOG", catalog)
    options = DuctDesignOptions(
        roughness_material="Galvanized Steel",
        roughness_condition="New",
    )

    result = _size_segment(
        "ROUND-CATALOG", 500, 30, 0.0, None, None,
        options, DuctShape.ROUND,
    )

    assert catalog.roughness_calls
    assert set(catalog.roughness_calls) == {("Galvanized Steel", "New")}
    reference = evaluate_round_duct(
        RoundDuctInput("ROUND-CATALOG", 500, 30),
        result.diameter_in,
        RoundDuctOptions(
            roughness_material="Galvanized Steel",
            roughness_condition="New",
        ),
    )
    assert result.darcy_friction_factor == pytest.approx(reference.darcy_friction_factor)
    assert result.friction_rate_inwg_100ft == pytest.approx(reference.friction_rate_inwg_100ft)


def test_round_options_require_roughness_material_and_condition_together():
    with pytest.raises(DuctDesignCalculationError, match="Select both"):
        evaluate_round_duct(
            RoundDuctInput("ROUND-ROUGHNESS", 500, 30),
            12,
            RoundDuctOptions(roughness_material="Galvanized Steel"),
        )


def test_round_fitting_loss_is_separate_from_straight_friction():
    plain = evaluate_round_duct(RoundDuctInput("R1", 800, 30), 10, RoundDuctOptions())
    fitted = evaluate_round_duct(
        RoundDuctInput("R1", 800, 30, 1.5), 10, RoundDuctOptions()
    )
    assert fitted.straight_friction_loss_inwg == pytest.approx(plain.straight_friction_loss_inwg)
    assert fitted.fitting_loss_inwg == pytest.approx(1.5 * fitted.velocity_pressure_inwg)
    assert fitted.total_modeled_loss_inwg == pytest.approx(
        fitted.straight_friction_loss_inwg + fitted.fitting_loss_inwg
    )


def test_round_sizing_respects_velocity_friction_and_size_grid():
    options = RoundDuctOptions(
        max_velocity_fpm=1400,
        max_friction_inwg_100ft=0.08,
        min_diameter_in=6,
        max_diameter_in=36,
        diameter_step_in=1,
    )
    result = size_round_duct(RoundDuctInput("R1", 1200, 40), options)
    assert result.velocity_fpm <= options.max_velocity_fpm
    assert result.friction_rate_inwg_100ft <= options.max_friction_inwg_100ft
    assert result.diameter_in.is_integer()


def test_round_sizing_fails_closed_when_no_candidate_is_feasible():
    options = RoundDuctOptions(
        max_velocity_fpm=100,
        max_friction_inwg_100ft=0.001,
        min_diameter_in=6,
        max_diameter_in=6,
    )
    with pytest.raises(DuctDesignCalculationError, match="No round diameter"):
        size_round_duct(RoundDuctInput("R1", 5000, 100), options)


def test_rectangular_to_round_huebscher_conversion():
    assert rectangular_equivalent_diameter_in(12, 8) == pytest.approx(
        1.30 * (12 * 8) ** 0.625 / (12 + 8) ** 0.25
    )


def test_round_to_rectangular_returns_matching_candidate():
    diameter = rectangular_equivalent_diameter_in(12, 8)
    width, height = equivalent_rectangular_dimensions(
        diameter, min_width_in=8, max_width_in=16,
        min_height_in=6, max_height_in=12, size_step_in=1,
        max_aspect_ratio=3, tolerance_pct=1.0,
    )
    assert abs(rectangular_equivalent_diameter_in(width, height) - diameter) / diameter <= 0.01


@pytest.mark.parametrize("field,value", [
    ("airflow_cfm", math.nan), ("length_ft", math.inf), ("fitting_k", -0.1)
])
def test_round_evaluation_rejects_invalid_inputs(field, value):
    values = {"airflow_cfm": 500, "length_ft": 20, "fitting_k": 0.0}
    values[field] = value
    with pytest.raises(DuctDesignCalculationError):
        evaluate_round_duct(RoundDuctInput("R1", **values), 10, RoundDuctOptions())


def test_round_options_reject_invalid_ranges():
    with pytest.raises(DuctDesignCalculationError, match="Maximum diameter"):
        size_round_duct(
            RoundDuctInput("R1", 500, 20),
            RoundDuctOptions(min_diameter_in=20, max_diameter_in=10),
        )


def test_round_turbulent_case_matches_independent_darcy_reference_values(monkeypatch):
    from duct_design import round as round_module

    class FallbackCatalog:
        def get_conversion_factor(self, _name):
            return None

    monkeypatch.setattr(round_module, "_DUCT_CATALOG", FallbackCatalog())
    monkeypatch.setattr(
        round_module, "air_properties",
        lambda _temperature_c, _absolute_pressure_kpa: (
            1.2041183163746156, 1.8134624959591882e-5
        ),
    )
    result = evaluate_round_duct(
        RoundDuctInput("REF-12", airflow_cfm=500, length_ft=100, fitting_k=2.0),
        diameter_in=12,
        options=RoundDuctOptions(),
    )

    # Independently evaluated from circular area, ideal-gas air density,
    # Sutherland viscosity, Colebrook-White Darcy friction, and Darcy-Weisbach.
    assert result.area_sq_in == pytest.approx(113.0973355, rel=1e-7)
    assert result.velocity_fpm == pytest.approx(636.61978, rel=1e-5)
    assert result.reynolds_number == pytest.approx(65451.47, rel=2e-4)
    assert result.darcy_friction_factor == pytest.approx(0.02086125, rel=2e-4)
    assert result.straight_friction_loss_inwg == pytest.approx(0.05273668, rel=2e-4)
    assert result.fitting_loss_inwg == pytest.approx(0.05055946, rel=2e-4)
    assert result.total_modeled_loss_inwg == pytest.approx(0.10329614, rel=2e-4)


def test_round_transitional_reynolds_case_is_explicitly_flagged():
    result = evaluate_round_duct(
        RoundDuctInput("TRANSITIONAL", airflow_cfm=23, length_ft=50),
        diameter_in=12,
        options=RoundDuctOptions(),
    )
    assert 2300 < result.reynolds_number < 4000
    assert any("Transitional Reynolds number" in warning for warning in result.warnings)


def test_round_flow_uses_catalog_cfm_conversion_when_available(monkeypatch):
    from duct_design import round as round_module

    class Catalog:
        def get_conversion_factor(self, name):
            assert name == "L/s per cfm"
            return 0.50

    monkeypatch.setattr(round_module, "_DUCT_CATALOG", Catalog())
    result = evaluate_round_duct(
        RoundDuctInput("CATALOG-CFM", airflow_cfm=100, length_ft=10),
        diameter_in=12,
        options=RoundDuctOptions(),
    )
    expected_area_m2 = math.pi * (12 * 0.0254) ** 2 / 4
    expected_velocity_fpm = (100 * 0.50 / 1000 / expected_area_m2) * 196.850394
    assert result.velocity_fpm == pytest.approx(expected_velocity_fpm)


@pytest.mark.parametrize(
    ("airflow_cfm", "min_diameter", "max_diameter", "max_velocity", "expected"),
    [
        (500, 6, 8, 2700, 6),
        (1000, 6, 8, 3000, 8),
    ],
)
def test_round_sizing_includes_configured_diameter_grid_endpoints(
    airflow_cfm, min_diameter, max_diameter, max_velocity, expected
):
    options = RoundDuctOptions(
        max_velocity_fpm=max_velocity,
        max_friction_inwg_100ft=10.0,
        min_diameter_in=min_diameter,
        max_diameter_in=max_diameter,
        diameter_step_in=1.0,
    )

    result = size_round_duct(
        RoundDuctInput("GRID-BOUNDARY", airflow_cfm, 20), options
    )

    assert result.diameter_in == pytest.approx(expected)
