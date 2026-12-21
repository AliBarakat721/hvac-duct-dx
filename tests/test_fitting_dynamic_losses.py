import math

import pytest

from duct_design import (
    CoefficientSource,
    CoefficientValidity,
    FittingCalculationError,
    FittingApplicabilityStatus,
    FittingCalculationStatus,
    FittingCoefficient,
    FittingGeometry,
    FittingInput,
    FittingInteractionStatus,
    FittingType,
    ReferenceVelocity,
    UncertaintyStatus,
    calculate_fitting_loss,
    calculate_fitting_losses,
    evaluate_fitting_applicability,
    integrate_fitting_losses,
)


def coefficient(
    fitting_type=FittingType.ELBOW_90_RECTANGULAR,
    *,
    k=0.5,
    reference=ReferenceVelocity.USER_DEFINED,
    validity=CoefficientValidity.PROVISIONAL,
    source=CoefficientSource.USER_SUPPLIED,
    **metadata,
):
    return FittingCoefficient(
        coefficient_id="fixture-k-050",
        fitting_type=fitting_type,
        k=k,
        reference_velocity=reference,
        source=source,
        source_reference="synthetic test fixture; not design data",
        validity=validity,
        **metadata,
    )


def fitting(**kwargs):
    values = dict(
        fitting_id="F1",
        segment_id="S1",
        fitting_type=FittingType.ELBOW_90_RECTANGULAR,
        airflow_cfm=500,
        air_density_kg_m3=1.2,
        coefficient=coefficient(),
        geometry=FittingGeometry(inlet_width_in=12, inlet_height_in=12),
        reference_velocity_fpm=1000,
    )
    values.update(kwargs)
    return FittingInput(**values)


def test_explicit_reference_velocity_uses_dynamic_pressure_formula_and_units():
    result = calculate_fitting_loss(fitting())
    assert result.reference_velocity is ReferenceVelocity.USER_DEFINED
    assert result.reference_velocity_fpm == pytest.approx(1000)
    assert result.dynamic_pressure_pa == pytest.approx(15.48384)
    assert result.pressure_loss_pa == pytest.approx(7.74192)
    assert result.pressure_loss_inwg == pytest.approx(7.74192 / 249.08891)
    assert result.coefficient_source is CoefficientSource.USER_SUPPLIED


def test_inlet_outlet_and_branch_reference_areas_are_explicit():
    base = dict(
        airflow_cfm=600,
        reference_velocity_fpm=None,
        geometry=FittingGeometry(
            inlet_width_in=12, inlet_height_in=12,
            outlet_width_in=8, outlet_height_in=12,
            branch_width_in=6, branch_height_in=10,
        ),
    )
    inlet = calculate_fitting_loss(fitting(**base, coefficient=coefficient(reference=ReferenceVelocity.INLET)))
    outlet = calculate_fitting_loss(fitting(**base, coefficient=coefficient(reference=ReferenceVelocity.OUTLET)))
    branch = calculate_fitting_loss(fitting(**base, coefficient=coefficient(reference=ReferenceVelocity.BRANCH)))
    assert inlet.reference_velocity_fpm < outlet.reference_velocity_fpm < branch.reference_velocity_fpm



def test_round_fitting_reference_velocity_uses_circular_inlet_area():
    result = calculate_fitting_loss(fitting(
        fitting_type=FittingType.ELBOW_ROUND,
        airflow_cfm=600.0,
        coefficient=coefficient(
            fitting_type=FittingType.ELBOW_ROUND,
            reference=ReferenceVelocity.INLET,
        ),
        geometry=FittingGeometry(inlet_diameter_in=12.0),
        reference_velocity_fpm=None,
    ))
    diameter_m = 12.0 * 0.0254
    area_m2 = math.pi * diameter_m**2 / 4.0
    expected_velocity_fpm = 600.0 * 0.0004719474432 / area_m2 / 0.00508

    assert result.reference_velocity is ReferenceVelocity.INLET
    assert result.reference_velocity_fpm == pytest.approx(expected_velocity_fpm)
    assert result.dynamic_pressure_pa == pytest.approx(
        0.5 * 1.2 * (expected_velocity_fpm * 0.00508) ** 2
    )


def test_missing_user_defined_velocity_and_missing_geometry_are_rejected():
    with pytest.raises(FittingCalculationError, match="USER_DEFINED"):
        calculate_fitting_loss(fitting(reference_velocity_fpm=None, geometry=FittingGeometry()))
    with pytest.raises(FittingCalculationError, match="Geometry is missing"):
        calculate_fitting_loss(fitting(
            reference_velocity_fpm=None,
            coefficient=coefficient(reference=ReferenceVelocity.INLET),
            geometry=FittingGeometry(),
        ))


@pytest.mark.parametrize("field", ["airflow_unit", "air_density_unit", "geometry_unit", "reference_velocity_unit"])
def test_invalid_units_are_rejected(field):
    with pytest.raises(FittingCalculationError, match="Invalid"):
        calculate_fitting_loss(fitting(**{field: "SI"}))


@pytest.mark.parametrize("airflow", [0, -1, math.nan, math.inf, -math.inf])
def test_invalid_or_zero_airflow_is_explicitly_handled(airflow):
    if airflow == 0:
        result = calculate_fitting_loss(fitting(airflow_cfm=0))
        assert result.status is FittingCalculationStatus.ZERO_FLOW
        assert result.pressure_loss_inwg == 0
    else:
        with pytest.raises(FittingCalculationError, match="airflow"):
            calculate_fitting_loss(fitting(airflow_cfm=airflow))


def test_source_database_sha256_must_be_a_valid_hex_digest_when_supplied():
    bad = coefficient(source_database_sha256="not-a-sha256")
    with pytest.raises(FittingCalculationError, match="64-character hexadecimal digest"):
        calculate_fitting_loss(fitting(coefficient=bad))

    good = coefficient(source_database_sha256="a" * 64)
    result = calculate_fitting_loss(fitting(coefficient=good))
    assert result.fitting_id == "F1"


@pytest.mark.parametrize("k", [-0.1, math.nan, math.inf])
def test_invalid_k_is_rejected(k):
    with pytest.raises(FittingCalculationError, match="K"):
        calculate_fitting_loss(fitting(coefficient=coefficient(k=k)))


def test_unsupported_coefficient_and_mismatched_type_are_not_silently_used():
    with pytest.raises(FittingCalculationError, match="UNSUPPORTED"):
        calculate_fitting_loss(fitting(coefficient=coefficient(validity=CoefficientValidity.UNSUPPORTED)))
    with pytest.raises(FittingCalculationError, match="does not match"):
        calculate_fitting_loss(fitting(coefficient=coefficient(FittingType.TEE_BRANCH)))


def test_geometry_validation_rejects_bad_dimensions_aspect_and_angle():
    with pytest.raises(FittingCalculationError, match="dimensions"):
        calculate_fitting_loss(fitting(geometry=FittingGeometry(inlet_width_in=0, inlet_height_in=12)))
    with pytest.raises(FittingCalculationError, match="angle"):
        calculate_fitting_loss(fitting(geometry=FittingGeometry(angle_deg=181), reference_velocity_fpm=1000))
    with pytest.raises(FittingCalculationError, match="aspect-ratio"):
        bad = coefficient()
        bad = FittingCoefficient(**{**bad.__dict__, "aspect_ratio_min": 10, "aspect_ratio_max": 2})
        calculate_fitting_loss(fitting(coefficient=bad))


def test_coefficient_limits_reject_out_of_range_velocity_and_aspect_ratio():
    velocity_limited = coefficient(velocity_max_fpm=500)
    with pytest.raises(FittingCalculationError, match="outside documented"):
        calculate_fitting_loss(fitting(coefficient=velocity_limited))

    aspect_limited = coefficient(
        reference=ReferenceVelocity.INLET,
        aspect_ratio_min=1,
        aspect_ratio_max=1.2,
    )
    with pytest.raises(FittingCalculationError, match="outside documented"):
        calculate_fitting_loss(fitting(
            coefficient=aspect_limited,
            reference_velocity_fpm=None,
            airflow_cfm=500,
            geometry=FittingGeometry(inlet_width_in=12, inlet_height_in=8),
        ))


def test_geometry_and_flow_direction_limits_are_enforced():
    direction_limited = coefficient(flow_directions=("CONVERGING",))
    with pytest.raises(FittingCalculationError, match="outside documented coefficient directions"):
        calculate_fitting_loss(fitting(
            coefficient=direction_limited,
            geometry=FittingGeometry(
                inlet_width_in=12,
                inlet_height_in=12,
                flow_direction="DIVERGING",
            ),
        ))

    angle_limited = coefficient(
        angle_min_deg=45,
        angle_max_deg=90,
    )
    with pytest.raises(FittingCalculationError, match="fitting angle"):
        calculate_fitting_loss(fitting(
            coefficient=angle_limited,
            geometry=FittingGeometry(
                inlet_width_in=12, inlet_height_in=12, angle_deg=30,
            ),
        ))


def test_reynolds_limits_are_insufficient_without_viscosity_and_checked_when_supplied():
    reynolds_limited = coefficient(
        reference=ReferenceVelocity.INLET,
        reynolds_min=10_000,
        reynolds_max=100_000,
    )
    base = fitting(
        coefficient=reynolds_limited,
        reference_velocity_fpm=None,
        geometry=FittingGeometry(inlet_width_in=12, inlet_height_in=12),
    )
    missing = evaluate_fitting_applicability(base)
    assert missing.status is FittingApplicabilityStatus.INSUFFICIENT_DATA

    with_viscosity = FittingInput(
        **{**base.__dict__, "air_dynamic_viscosity_pa_s": 1.81e-5}
    )
    checked = evaluate_fitting_applicability(with_viscosity)
    assert checked.status is FittingApplicabilityStatus.PROVISIONAL
    assert checked.reynolds_number == pytest.approx(51_300, rel=0.03)


def test_verified_junction_coefficient_uses_separate_branch_reference_area():
    branch_coefficient = coefficient(
        FittingType.TEE_BRANCH,
        reference=ReferenceVelocity.BRANCH,
        validity=CoefficientValidity.VERIFIED,
        source=CoefficientSource.VERIFIED_REFERENCE,
        source_document="ASHRAE Duct Systems Design Guide",
        source_page="15",
        coefficient_definition="TOTAL_PRESSURE_LOSS",
    )
    tee = fitting(
        fitting_type=FittingType.TEE_BRANCH,
        coefficient=branch_coefficient,
        geometry=FittingGeometry(
            inlet_width_in=12,
            inlet_height_in=12,
            branch_width_in=6,
            branch_height_in=10,
            flow_direction="DIVERGING",
        ),
        reference_velocity_fpm=None,
    )
    applicability = evaluate_fitting_applicability(tee)
    result = calculate_fitting_loss(tee)

    assert applicability.status is FittingApplicabilityStatus.APPLICABLE
    assert applicability.is_applicable
    assert result.reference_velocity is ReferenceVelocity.BRANCH
    assert result.source_document == "ASHRAE Duct Systems Design Guide"
    assert result.source_page == "15"


def test_manufacturer_coefficient_without_test_standard_carries_warning():
    manufacturer_coefficient = coefficient(
        validity=CoefficientValidity.VERIFIED,
        source=CoefficientSource.MANUFACTURER,
        source_document="Manufacturer performance data",
        source_page="table 2",
        coefficient_definition="TOTAL_PRESSURE_LOSS",
    )
    result = evaluate_fitting_applicability(
        fitting(coefficient=manufacturer_coefficient)
    )

    assert result.status is FittingApplicabilityStatus.APPLICABLE_WITH_WARNING
    assert "test-standard provenance" in " ".join(result.reasons)


def test_uncertainty_is_reported_only_with_explicit_uncertainties_and_independence():
    incomplete = calculate_fitting_loss(fitting())
    assert incomplete.uncertainty_status is UncertaintyStatus.UNAVAILABLE
    assert incomplete.pressure_loss_standard_uncertainty_inwg is None

    explicit = calculate_fitting_loss(fitting(
        coefficient=coefficient(standard_uncertainty_k=0.05),
        air_density_standard_uncertainty_kg_m3=0.02,
        reference_velocity_standard_uncertainty_fpm=10,
        uncertainties_independent=True,
    ))
    expected_pa = math.sqrt(
        (15.48384 * 0.05) ** 2
        + (0.5 * 0.5 * 5.08**2 * 0.02) ** 2
        + (0.5 * 1.2 * 5.08 * (10 * 0.00508)) ** 2
    )
    assert explicit.uncertainty_status is UncertaintyStatus.AVAILABLE
    assert explicit.pressure_loss_standard_uncertainty_inwg == pytest.approx(
        expected_pa / 249.08891
    )


def test_close_coupling_warns_below_six_hydraulic_diameters_without_correction():
    geometry = FittingGeometry(inlet_width_in=12, inlet_height_in=12)
    close = calculate_fitting_losses((
        fitting(fitting_id="F1", geometry=geometry, distance_along_segment_in=0),
        fitting(fitting_id="F2", geometry=geometry, distance_along_segment_in=60),
    ))
    distant = calculate_fitting_losses((
        fitting(fitting_id="F1", geometry=geometry, distance_along_segment_in=0),
        fitting(fitting_id="F2", geometry=geometry, distance_along_segment_in=84),
    ))

    assert all(
        item.close_coupling_status is FittingInteractionStatus.WARNING
        for item in close
    )
    assert all("interaction correction is unresolved" in " ".join(
        item.close_coupling_reasons
    ) for item in close)
    assert all(
        item.close_coupling_status is FittingInteractionStatus.INSUFFICIENT_DATA
        for item in distant
    )
    assert all(
        item.pressure_loss_inwg == pytest.approx(
            calculate_fitting_loss(fitting(fitting_id=item.fitting_id)).pressure_loss_inwg
        )
        for item in close
    )


def test_multiple_fittings_are_sorted_and_duplicate_ids_are_rejected():
    second = fitting(fitting_id="F2", coefficient=coefficient(k=1.0))
    results = calculate_fitting_losses([second, fitting()])
    assert [result.fitting_id for result in results] == ["F1", "F2"]
    assert sum(result.pressure_loss_inwg for result in results) == pytest.approx(
        results[0].pressure_loss_inwg + results[1].pressure_loss_inwg
    )
    with pytest.raises(FittingCalculationError, match="Duplicate"):
        calculate_fitting_losses([fitting(), fitting()])


def test_integration_requires_one_segment_and_prevents_double_counting():
    result = calculate_fitting_loss(fitting())
    integrated = integrate_fitting_losses(
        [fitting()], segment_id="S1", existing_segment_fitting_loss_inwg=result.pressure_loss_inwg
    )
    assert integrated.aggregate_fitting_loss_inwg == pytest.approx(result.pressure_loss_inwg)
    assert integrated.already_included_in_segment_total
    assert integrated.double_counting_prevented
    with pytest.raises(FittingCalculationError, match="does not match"):
        integrate_fitting_losses([fitting()], segment_id="S1", existing_segment_fitting_loss_inwg=0.0)
    with pytest.raises(FittingCalculationError, match="Every fitting"):
        integrate_fitting_losses([fitting(segment_id="OTHER")], segment_id="S1")


def test_typed_categories_are_metadata_only_without_fabricated_coefficients():
    tee = fitting(
        fitting_type=FittingType.TEE_BRANCH,
        coefficient=coefficient(
            FittingType.TEE_BRANCH, reference=ReferenceVelocity.BRANCH,
        ),
        geometry=FittingGeometry(
            branch_width_in=6, branch_height_in=10, flow_direction="DIVERGING",
        ),
        reference_velocity_fpm=None,
    )
    result = calculate_fitting_loss(tee)
    assert result.fitting_type is FittingType.TEE_BRANCH
    assert result.coefficient_source is CoefficientSource.USER_SUPPLIED


def test_calculation_rejects_insufficient_applicability_evidence():
    limited = coefficient(
        reference=ReferenceVelocity.INLET,
        reynolds_min=10_000,
        reynolds_max=100_000,
    )
    item = fitting(
        coefficient=limited,
        reference_velocity_fpm=None,
        geometry=FittingGeometry(inlet_width_in=12, inlet_height_in=12),
        air_dynamic_viscosity_pa_s=None,
    )
    with pytest.raises(FittingCalculationError, match="applicability cannot be established"):
        calculate_fitting_loss(item)


def test_provisional_catalog_coefficient_never_becomes_verified_by_calculation():
    catalog = coefficient(
        source=CoefficientSource.CATALOG_REFERENCE,
        validity=CoefficientValidity.PROVISIONAL,
        reference=ReferenceVelocity.USER_DEFINED,
    )
    result = calculate_fitting_loss(fitting(coefficient=catalog))
    assert result.applicability_status is FittingApplicabilityStatus.PROVISIONAL
    assert result.status is FittingCalculationStatus.COMPLETE


def test_explicit_velocity_cannot_override_a_named_reference_basis():
    item = fitting(
        coefficient=coefficient(reference=ReferenceVelocity.INLET),
        reference_velocity_fpm=900,
        geometry=FittingGeometry(inlet_width_in=12, inlet_height_in=12),
    )
    with pytest.raises(FittingCalculationError, match="only valid when.*USER_DEFINED"):
        calculate_fitting_loss(item)


@pytest.mark.parametrize(
    "density",
    [0, -1, math.nan, math.inf, -math.inf, True],
)
def test_air_density_must_be_finite_and_positive(density):
    with pytest.raises(FittingCalculationError, match="Air density"):
        calculate_fitting_loss(fitting(air_density_kg_m3=density))
