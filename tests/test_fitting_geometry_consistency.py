import pytest

from duct_design.fitting.geometry_consistency import (
    GeometryBinding,
    GeometryConsistencyError,
    validate_geometry_consistency,
)
from duct_design.fitting.models import (
    CoefficientValidity,
    FittingGeometry,
)


def test_explicit_derived_or_operating_input_is_classified_but_not_geometry_verified():
    result = validate_geometry_consistency(
        {"W": 304.8, "Q": 500.0},
        {"W": "mm", "Q": "CFM"},
        FittingGeometry(inlet_width_in=12.0),
        (
            GeometryBinding("W", "inlet_width_in", "mm"),
            GeometryBinding("Q", "__non_geometry__", "CFM"),
        ),
    )
    assert result.checked_variables == ("Q", "W")
    assert dict(result.normalized_values) == pytest.approx({"W": 12.0})


def test_explicit_bindings_prove_equation_inputs_match_network_geometry():
    result = validate_geometry_consistency(
        {"W": 304.8, "H": 254.0},
        {"W": "mm", "H": "mm"},
        FittingGeometry(inlet_width_in=12.0, inlet_height_in=10.0),
        (
            GeometryBinding("W", "inlet_width_in", "mm"),
            GeometryBinding("H", "inlet_height_in", "mm"),
        ),
    )
    assert result.checked_variables == ("H", "W")
    assert dict(result.normalized_values) == pytest.approx({"W": 12.0, "H": 10.0})


@pytest.mark.parametrize(
    ("inputs", "units", "geometry", "bindings", "message"),
    [
        (
            {"W": 12.0}, {"W": "in"}, FittingGeometry(inlet_width_in=12.0),
            (), "unbound equation inputs",
        ),
        (
            {"W": 12.0}, {"W": "in"}, FittingGeometry(inlet_width_in=11.0),
            (GeometryBinding("W", "inlet_width_in", "in"),), "Geometry mismatch",
        ),
        (
            {"W": 12.0}, {"W": "mm"}, FittingGeometry(inlet_width_in=12.0),
            (GeometryBinding("W", "inlet_width_in", "in"),), "Source unit",
        ),
        (
            {"W": 12.0}, {"W": "unknown"}, FittingGeometry(inlet_width_in=12.0),
            (GeometryBinding("W", "inlet_width_in", "unknown"),), "Unsupported unit",
        ),
        (
            {"W": 12.0}, {"W": "in"}, FittingGeometry(),
            (GeometryBinding("W", "inlet_width_in", "in"),), "missing or invalid",
        ),
    ],
)
def test_validator_fails_closed_for_unprovable_geometry(
    inputs, units, geometry, bindings, message
):
    with pytest.raises(GeometryConsistencyError, match=message):
        validate_geometry_consistency(inputs, units, geometry, bindings)


def test_validator_rejects_binding_for_nonexistent_equation_input():
    with pytest.raises(GeometryConsistencyError, match="bindings for absent"):
        validate_geometry_consistency(
            {"W": 12.0}, {"W": "in"},
            FittingGeometry(inlet_width_in=12.0),
            (GeometryBinding("WIDTH", "inlet_width_in", "in"),),
        )


def test_provisional_validity_is_not_promoted_by_geometry_validation():
    validity = CoefficientValidity.PROVISIONAL
    validate_geometry_consistency(
        {"W": 12.0}, {"W": "in"},
        FittingGeometry(inlet_width_in=12.0),
        (GeometryBinding("W", "inlet_width_in", "in"),),
    )
    assert validity is CoefficientValidity.PROVISIONAL
    assert validity is not CoefficientValidity.VERIFIED


def test_ashrae_bridge_rejects_missing_bindings():
    from duct_design.fitting.ashrae_database.bridge import fitting_input_from_evaluation
    from duct_design.fitting.ashrae_database.models import (
        AshraeEvaluation, AshraeFitting,
    )
    from duct_design.fitting.models import FittingType, ReferenceVelocity

    evaluation = AshraeEvaluation(
        fitting=AshraeFitting("ELBOW", "Elbow", None, None, ("Elbows",)),
        inputs={"W": 12.0}, outputs={"Co": 0.5}, units={"Co": "(Co)"},
        coefficient_variable="Co", coefficient_value=0.5,
        pressure_loss_variable=None, pressure_loss_value=None,
        source_version="test", input_units={"W": "in"}, unit_system="IP",
    )
    with pytest.raises(GeometryConsistencyError, match="unbound equation inputs"):
        fitting_input_from_evaluation(
            evaluation, fitting_id="F1", segment_id="S1", airflow_cfm=500,
            air_density_kg_m3=1.2, fitting_type=FittingType.ELBOW_90_RECTANGULAR,
            reference_velocity=ReferenceVelocity.INLET,
            geometry=FittingGeometry(inlet_width_in=12.0, inlet_height_in=10.0),
        )



def test_engine_rejects_unbound_ashrae_inputs_even_when_fitting_is_constructed_directly():
    from duct_design.fitting.engine import (
        FittingCalculationError,
        evaluate_fitting_applicability,
    )
    from duct_design.fitting.models import (
        CoefficientSource,
        FittingCoefficient,
        FittingInput,
        FittingType,
        ReferenceVelocity,
    )

    fitting_type = FittingType.ELBOW_90_RECTANGULAR
    fitting = FittingInput(
        fitting_id="F-UNBOUND",
        segment_id="S-01",
        fitting_type=fitting_type,
        airflow_cfm=500.0,
        air_density_kg_m3=1.2,
        coefficient=FittingCoefficient(
            coefficient_id="ASHRAE-UNBOUND",
            fitting_type=fitting_type,
            k=0.5,
            reference_velocity=ReferenceVelocity.INLET,
            source=CoefficientSource.CATALOG_REFERENCE,
            source_reference="ASHRAE test source",
            validity=CoefficientValidity.PROVISIONAL,
            evaluation_inputs=(("W", 12.0),),
            evaluation_input_units=(("W", "in"),),
        ),
        geometry=FittingGeometry(inlet_width_in=12.0, inlet_height_in=10.0),
    )
    with pytest.raises(FittingCalculationError, match="not proven equivalent"):
        evaluate_fitting_applicability(fitting)
