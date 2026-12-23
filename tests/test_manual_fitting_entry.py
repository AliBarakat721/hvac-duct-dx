from dataclasses import asdict, replace

import pytest

from duct_design.fitting.manual_entry import (
    CFM_PER_M3_S,
    FPM_PER_M_S,
    IN_PER_MM,
    ManualFittingEntryError,
    build_manual_fitting_input,
)
from duct_design.fitting.engine import FittingCalculationError, validate_coefficient
from duct_design.fitting.models import (
    CoefficientValidity,
    FittingGeometry,
    FittingType,
    ReferenceVelocity,
)
from integration.cad_p4_application import _fitting_input_from_dict


@pytest.fixture
def network():
    return {
        "segments": [
            {
                "segment_id": "SEG-01",
                "airflow_cfm": 500.0,
                "fitting_k": 0.0,
            }
        ]
    }


def build(network, **overrides):
    values = {
        "fitting_id": "FIT-MAN-01",
        "segment_id": "SEG-01",
        "fitting_type": FittingType.ELBOW_90_RECTANGULAR,
        "reference_velocity": ReferenceVelocity.INLET,
        "coefficient_k": 0.5,
        "air_density_kg_m3": 1.204,
        "geometry": FittingGeometry(
            inlet_width_in=12.0,
            inlet_height_in=12.0,
            angle_deg=90.0,
            radius_in=2.0,
            transition_length_in=6.0,
        ),
        "manufacturer": "Example Manufacturer",
        "model_number": "ELB-900",
        "source_document": "Technical Catalog 2026",
        "source_page": "Page 42, Table 7",
        "unit_system": "IP",
    }
    values.update(overrides)
    return build_manual_fitting_input(network, **values)


def test_manual_manufacturer_entry_is_provisional_and_traceable(network):
    fitting = build(network)
    coefficient = fitting.coefficient

    assert coefficient.k == pytest.approx(0.5)
    assert coefficient.source.value == "MANUFACTURER"
    assert coefficient.validity.value == "PROVISIONAL"
    assert coefficient.manufacturer == "Example Manufacturer"
    assert coefficient.model_number == "ELB-900"
    assert coefficient.source_document == "Technical Catalog 2026"
    assert coefficient.source_page == "Page 42, Table 7"
    assert coefficient.source_reference == (
        "Example Manufacturer ELB-900; Technical Catalog 2026, Page 42, Table 7"
    )
    assert coefficient.source_unit_system == "IP"


def test_si_applicability_ranges_are_normalized_to_engine_units(network):
    fitting = build(
        network,
        unit_system="SI",
        airflow_min=0.1,
        airflow_max=0.8,
        velocity_min=1.0,
        velocity_max=10.0,
        aspect_ratio_min=1.0,
        aspect_ratio_max=2.0,
        angle_min_deg=0.0,
        angle_max_deg=120.0,
        radius_min=25.4,
        radius_max=76.2,
        transition_length_min=50.8,
        transition_length_max=203.2,
    )
    coefficient = fitting.coefficient

    assert coefficient.source_unit_system == "SI"
    assert coefficient.k == pytest.approx(0.5)  # K is dimensionless and unit-invariant.
    assert coefficient.airflow_min_cfm == pytest.approx(0.1 * CFM_PER_M3_S)
    assert coefficient.airflow_max_cfm == pytest.approx(0.8 * CFM_PER_M3_S)
    assert coefficient.velocity_min_fpm == pytest.approx(1.0 * FPM_PER_M_S)
    assert coefficient.velocity_max_fpm == pytest.approx(10.0 * FPM_PER_M_S)
    assert coefficient.radius_min_in == pytest.approx(25.4 * IN_PER_MM)
    assert coefficient.radius_max_in == pytest.approx(76.2 * IN_PER_MM)
    assert coefficient.transition_length_min_in == pytest.approx(50.8 * IN_PER_MM)
    assert coefficient.transition_length_max_in == pytest.approx(203.2 * IN_PER_MM)
    assert coefficient.angle_min_deg == 0.0


def test_manual_entry_round_trips_all_new_provenance_fields(network):
    fitting = build(network, unit_system="SI")
    restored = _fitting_input_from_dict(asdict(fitting))

    assert restored == fitting
    assert restored.coefficient.manufacturer == "Example Manufacturer"
    assert restored.coefficient.model_number == "ELB-900"
    assert restored.coefficient.source_unit_system == "SI"
    assert restored.coefficient.evaluation_unit_system is None
    assert restored.coefficient.validity.value == "PROVISIONAL"


def test_manual_entry_rejects_nonzero_legacy_aggregate_k(network):
    network["segments"][0]["fitting_k"] = 0.2
    with pytest.raises(ManualFittingEntryError, match="non-zero legacy"):
        build(network)


def test_manual_entry_requires_document_and_page_citation(network):
    with pytest.raises(ManualFittingEntryError, match="Source [Dd]ocument"):
        build(network, source_document="")
    with pytest.raises(ManualFittingEntryError, match="Source [Pp]age"):
        build(network, source_page="")


def test_manual_entry_rejects_applicability_outside_source_limits(network):
    with pytest.raises(ManualFittingEntryError, match="outside the source limits"):
        build(
            network,
            angle_min_deg=0.0,
            angle_max_deg=45.0,
        )


def test_manual_entry_requires_geometry_for_derived_reference_velocity(network):
    with pytest.raises(ManualFittingEntryError, match="INSUFFICIENT_DATA|cannot be checked"):
        build(
            network,
            geometry=FittingGeometry(),
            aspect_ratio_min=1.0,
            aspect_ratio_max=2.0,
        )



def test_manufacturer_coefficients_cannot_be_promoted_to_verified(network):
    fitting = build(network)
    forged = replace(
        fitting.coefficient,
        validity=CoefficientValidity.VERIFIED,
    )

    with pytest.raises(FittingCalculationError, match="must remain PROVISIONAL"):
        validate_coefficient(forged)


def test_manufacturer_coefficients_require_complete_source_provenance(network):
    fitting = build(network)
    forged = replace(fitting.coefficient, source_page=None)

    with pytest.raises(FittingCalculationError, match="source page/table"):
        validate_coefficient(forged)
