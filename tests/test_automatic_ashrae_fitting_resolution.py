from __future__ import annotations

from types import SimpleNamespace

import pytest

from duct_design.fitting.ashrae_database.multiaxis_rebuild import MULTI_AXIS_IMPORT_REVISION
from duct_design.fitting.ashrae_database.auto_resolver import (
    FittingResolutionRule,
    resolve_fitting_schedule,
    reviewed_rectangular_90_elbow_rule,
    reviewed_rectangular_90_mitered_elbow_rule,
)
from duct_design.fitting.ashrae_database.models import (
    AshraeEvaluation,
    AshraeFitting,
    AshraeInput,
)
from duct_design.fitting.ashrae_database.repository import AshraeFittingDatabase
from duct_design.fitting.models import FittingType, ReferenceVelocity
from duct_design.routing.cad_package import FittingScheduleEntry, RoutedCadPackage


class _FakeDatabase(AshraeFittingDatabase):
    def __init__(
        self, *, version: str = "4.0.0", pressure: float | None = None,
        label: str = "Without Vanes",
    ):
        self.version = version
        self.sha256 = "b27461a5757f9a8ef72dbf6c69ccb6399fa7e7bddb6fdd810d77080c9ad3879d"
        self.import_revision = MULTI_AXIS_IMPORT_REVISION
        self._pressure = pressure
        self._label = label

    def fitting_inputs(self, key: str):
        assert key == "CR3-1"
        return [
            AshraeInput("W", "Width", "(W, in.)", None, 12, None, 1, 100, None, None),
            AshraeInput("H", "Height", "(H, in.)", None, 12, None, 1, 100, None, None),
            AshraeInput("RR", "Radius Ratio", "(r/W)", None, 1.5, None, 1, 2, None, None),
            AshraeInput("Theta", "Angle", "(Theta, deg.)", None, 90, None, 0, 180, None, None),
            AshraeInput("Q", "Flow Rate", "(Q, cfm)", None, 1500, None, 10, 9999999, None, None),
        ]

    def evaluate(self, key: str, values, *, imperial: bool = True):
        assert key == "CR3-1"
        assert set(values) == {"W", "H", "RR", "Theta", "Q"}
        return AshraeEvaluation(
            fitting=AshraeFitting("CR3-1", self._label, "Smooth Radius Elbow", None, ("Rectangular", "Elbow")),
            inputs=dict(values),
            outputs={"Co": 0.5, **({"Po": self._pressure} if self._pressure is not None else {})},
            units={"Co": "(Co)", **({"Po": "(in. wg)"} if self._pressure is not None else {})},
            coefficient_variable="Co",
            coefficient_value=0.5,
            pressure_loss_variable="Po" if self._pressure is not None else None,
            pressure_loss_value=self._pressure,
            source_version=self.version,
            input_units={
                "W": "(W, in.)", "H": "(H, in.)", "RR": "(r/W)",
                "Theta": "(Theta, deg.)", "Q": "(Q, cfm)",
            },
            unit_system="IP",
            source_sha256=self.sha256,
        )


def _schedule(*, fitting_type: str = "ELBOW_90_RECTANGULAR", segment_id: str | None = "S"):
    return SimpleNamespace(
        fitting_id="N:S:ELBOW:1",
        network_id="N",
        fitting_type=fitting_type,
        segment_id=segment_id,
        connected_segment_ids=("S", "S2") if segment_id is None else ("S",),
        inlet_width_in=12.0,
        inlet_height_in=12.0,
        outlet_width_in=12.0,
        outlet_height_in=12.0,
        location_m=(1.0, 2.0),
        angle_deg=90.0,
        construction_type="SMOOTH_RADIUS_NO_VANES",
    )


def _network():
    return SimpleNamespace(
        network_id="N",
        segments=(
            SimpleNamespace(segment_id="S", airflow_cfm=1500.0, width_in=12.0, height_in=12.0),
            SimpleNamespace(segment_id="S2", airflow_cfm=750.0, width_in=8.0, height_in=8.0),
        ),
    )


def _rule(**overrides):
    values = {
        "fitting_type": "ELBOW_90_RECTANGULAR",
        "ashrae_key": "CR3-1",
        "coefficient_variable": "Co",
        "engine_fitting_type": FittingType.ELBOW_90_RECTANGULAR,
        "reference_velocity": ReferenceVelocity.INLET,
        "source_sha256": "b27461a5757f9a8ef72dbf6c69ccb6399fa7e7bddb6fdd810d77080c9ad3879d",
        "input_bindings": {
            "W": "inlet_width_in", "H": "inlet_height_in",
            "RR": 1.5, "Theta": 90.0, "Q": "airflow_cfm",
        },
        "geometry_bindings": {
            "inlet_width_in": "inlet_width_in",
            "inlet_height_in": "inlet_height_in",
            "angle_deg": 90.0,
            "radius_in": 18.0,
        },
        "geometry_literals": {"turning_vane_count": 0},
    }
    values.update(overrides)
    return FittingResolutionRule(**values)


def test_reviewed_elbow_rule_calculates_radius_ratio_from_measured_geometry():
    rule = reviewed_rectangular_90_elbow_rule(radius_in=18.0)
    assert rule.ashrae_key == "CR3-1"
    assert rule.source_sha256 == _FakeDatabase().sha256
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"N:S:ELBOW:1": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "RESOLVED_PROVISIONAL"
    assert dict(result.input_values)["RR"] == pytest.approx(1.5)
    assert result.fitting_input is not None
    assert result.fitting_input.geometry.radius_in == pytest.approx(18.0)
    assert result.fitting_input.geometry.turning_vane_count == 0
    assert result.fitting_input.geometry.construction_type == "SMOOTH_RADIUS_NO_VANES"


def test_reviewed_elbow_rule_rejects_missing_measured_radius():
    rule = reviewed_rectangular_90_elbow_rule(radius_in=None)
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"N:S:ELBOW:1": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "INSUFFICIENT_DATA"
    assert "explicit numeric input" in result.message
    assert result.fitting_input is None


def test_resolver_supports_distinct_reviewed_rules_per_fitting_identity():
    second = _schedule()
    second.fitting_id = "N:S:ELBOW:2"
    second.location_m = (3.0, 4.0)
    rules = {
        "N:S:ELBOW:1": reviewed_rectangular_90_elbow_rule(radius_in=18.0),
        "N:S:ELBOW:2": reviewed_rectangular_90_elbow_rule(radius_in=24.0),
    }
    results = resolve_fitting_schedule(
        (_schedule(), second), (_network(),), _FakeDatabase(),
        rules, air_density_kg_m3=1.2,
    )
    assert [item.status for item in results] == [
        "RESOLVED_PROVISIONAL", "RESOLVED_PROVISIONAL",
    ]
    assert results[0].fitting_input.geometry.radius_in == pytest.approx(18.0)
    assert results[1].fitting_input.geometry.radius_in == pytest.approx(24.0)
    assert dict(results[0].input_values)["RR"] == pytest.approx(1.5)
    assert dict(results[1].input_values)["RR"] == pytest.approx(2.0)



def test_junction_elbow_resolves_reference_velocity_from_scheduled_inlet_segment():
    item = _schedule(segment_id=None)
    item.inlet_segment_id = "S"
    item.outlet_segment_id = "S2"
    result = resolve_fitting_schedule(
        (item,), (_network(),), _FakeDatabase(),
        {"N:S:ELBOW:1": reviewed_rectangular_90_elbow_rule(radius_in=18.0)},
        air_density_kg_m3=1.2,
    )[0]

    assert result.status == "RESOLVED_PROVISIONAL"
    assert result.fitting_input is not None
    assert result.fitting_input.segment_id == "S"
    assert result.fitting_input.coefficient.reference_velocity is ReferenceVelocity.INLET
    assert result.fitting_input.airflow_cfm == pytest.approx(1500.0)


def test_junction_resolver_cannot_override_scheduled_inlet_reference_segment():
    item = _schedule(segment_id=None)
    item.inlet_segment_id = "S"
    item.outlet_segment_id = "S2"
    rule = reviewed_rectangular_90_elbow_rule(radius_in=18.0)
    rule = FittingResolutionRule(**{
        **rule.__dict__,
        "flow_segment_id": "S2",
    })
    result = resolve_fitting_schedule(
        (item,), (_network(),), _FakeDatabase(),
        {"N:S:ELBOW:1": rule}, air_density_kg_m3=1.2,
    )[0]

    assert result.status == "INSUFFICIENT_DATA"
    assert "conflicts with the scheduled INLET segment 'S'" in result.message
    assert result.fitting_input is None


def test_resolver_uses_distinct_air_density_per_p4_network_and_blocks_missing_density():
    first = _schedule()
    second = _schedule()
    second.fitting_id = "M:S:ELBOW:1"
    second.network_id = "M"
    networks = (_network(), SimpleNamespace(network_id="M", segments=_network().segments))
    rules = {
        first.fitting_id: reviewed_rectangular_90_elbow_rule(radius_in=18.0),
        second.fitting_id: reviewed_rectangular_90_elbow_rule(radius_in=18.0),
    }
    resolved = resolve_fitting_schedule(
        (first, second), networks, _FakeDatabase(), rules,
        air_density_kg_m3={"N": 1.2, "M": 1.0},
    )
    assert resolved[0].fitting_input.air_density_kg_m3 == pytest.approx(1.2)
    assert resolved[1].fitting_input.air_density_kg_m3 == pytest.approx(1.0)

    partial = resolve_fitting_schedule(
        (first, second), networks, _FakeDatabase(), rules,
        air_density_kg_m3={"N": 1.2},
    )
    assert partial[0].status == "RESOLVED_PROVISIONAL"
    assert partial[1].status == "INSUFFICIENT_DATA"
    assert "No explicit air density" in partial[1].message


def test_resolver_evaluates_explicit_inputs_and_calculates_loss():
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"ELBOW_90_RECTANGULAR": _rule()}, air_density_kg_m3=1.2,
    )[0]

    assert result.status == "RESOLVED_PROVISIONAL"
    assert result.coefficient_k == 0.5
    assert result.pressure_loss_pa is not None and result.pressure_loss_pa > 0
    assert dict(result.input_values) == {
        "H": 12.0, "Q": 1500.0, "RR": 1.5, "Theta": 90.0, "W": 12.0,
    }
    assert result.fitting_input is not None
    assert result.fitting_input.coefficient.source_database_sha256 == _FakeDatabase().sha256


def test_resolver_blocks_legacy_aggregate_fitting_k_to_prevent_double_counting():
    network = SimpleNamespace(
        network_id="N",
        segments=(
            SimpleNamespace(
                segment_id="S", airflow_cfm=1500.0, width_in=12.0,
                height_in=12.0, fitting_k=0.75,
            ),
        ),
    )
    result = resolve_fitting_schedule(
        (_schedule(),), (network,), _FakeDatabase(),
        {"N:S:ELBOW:1": reviewed_rectangular_90_elbow_rule(radius_in=18.0)},
        air_density_kg_m3=1.2,
    )[0]
    assert result.status == "INSUFFICIENT_DATA"
    assert "legacy aggregate fitting_k" in result.message
    assert result.fitting_input is None


def test_resolver_rejects_missing_required_database_input_instead_of_using_default():
    rule = _rule(input_bindings={
        "W": "inlet_width_in", "H": "inlet_height_in",
        "RR": 1.5, "Theta": 90.0,
    })
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]

    assert result.status == "INSUFFICIENT_DATA"
    assert "Q" in result.message
    assert result.fitting_input is None


def test_resolver_rejects_tee_until_main_and_branch_losses_are_separate():
    item = _schedule(fitting_type="RECTANGULAR_TEE", segment_id=None)
    result = resolve_fitting_schedule(
        (item,), (_network(),), _FakeDatabase(),
        {"RECTANGULAR_TEE": _rule(fitting_type="RECTANGULAR_TEE")},
        air_density_kg_m3=1.2,
    )[0]

    assert result.status == "INSUFFICIENT_DATA"
    assert "main-path and branch-path" in result.message


def test_resolver_rejects_database_version_mismatch():
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(version="5.0.0"),
        {"ELBOW_90_RECTANGULAR": _rule()}, air_density_kg_m3=1.2,
    )[0]

    assert result.status == "SOURCE_VERSION_MISMATCH"
    assert result.fitting_input is None


def test_resolver_rejects_ashrae_pressure_output_mismatch():
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(pressure=999.0),
        {"ELBOW_90_RECTANGULAR": _rule()}, air_density_kg_m3=1.2,
    )[0]

    assert result.status == "INSUFFICIENT_DATA"
    assert "does not reproduce the density-normalized ASHRAE Po output" in result.message
    assert result.fitting_input is None



def test_resolver_rejects_flow_input_that_disagrees_with_segment_airflow():
    rule = _rule(input_bindings={
        "W": "inlet_width_in", "H": "inlet_height_in",
        "RR": 1.5, "Theta": 90.0, "Q": 1499.0,
    })
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "INSUFFICIENT_DATA"
    assert "does not match physical value" in result.message
    assert result.fitting_input is None


def test_resolver_rejects_width_input_that_disagrees_with_fitting_geometry():
    rule = _rule(input_bindings={
        "W": 10.0, "H": "inlet_height_in",
        "RR": 1.5, "Theta": 90.0, "Q": "airflow_cfm",
    })
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "INSUFFICIENT_DATA"
    assert "inlet_width_in" in result.message
    assert result.fitting_input is None


def test_resolver_rejects_radius_ratio_that_disagrees_with_radius_and_width():
    rule = _rule(
        input_bindings={
            "W": "inlet_width_in", "H": "inlet_height_in",
            "RR": 1.25, "Theta": 90.0, "Q": "airflow_cfm",
        },
        geometry_bindings={
            "inlet_width_in": "inlet_width_in",
            "inlet_height_in": "inlet_height_in",
            "angle_deg": 90.0,
            "radius_in": 18.0,
        },
    )
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "INSUFFICIENT_DATA"
    assert "radius_in / inlet_width_in" in result.message
    assert result.fitting_input is None


def test_resolver_requires_complete_rectangular_elbow_geometry():
    rule = _rule(geometry_bindings={
        "inlet_width_in": "inlet_width_in",
        "inlet_height_in": "inlet_height_in",
        "angle_deg": 90.0,
    })
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "INSUFFICIENT_DATA"
    assert "radius_in" in result.message
    assert result.fitting_input is None


def test_resolver_rejects_non_90_degree_geometry_for_90_degree_topology():
    rule = _rule(
        input_bindings={
            "W": "inlet_width_in", "H": "inlet_height_in",
            "RR": 1.5, "Theta": 45.0, "Q": "airflow_cfm",
        },
        geometry_bindings={
            "inlet_width_in": "inlet_width_in",
            "inlet_height_in": "inlet_height_in",
            "angle_deg": 45.0,
            "radius_in": 18.0,
        },
    )
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "INSUFFICIENT_DATA"
    assert "actual 90-degree" in result.message
    assert result.fitting_input is None


def test_resolver_rejects_elbow_geometry_that_disagrees_with_reference_segment():
    rule = _rule(
        input_bindings={
            "W": 10.0, "H": "inlet_height_in",
            "RR": 1.8, "Theta": 90.0, "Q": "airflow_cfm",
        },
        geometry_bindings={
            "inlet_width_in": 10.0,
            "inlet_height_in": "inlet_height_in",
            "angle_deg": 90.0,
            "radius_in": 18.0,
        },
    )
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "INSUFFICIENT_DATA"
    assert "does not match reference segment width_in" in result.message
    assert result.fitting_input is None


def test_resolver_rejects_elbow_geometry_that_disagrees_with_routed_schedule():
    item = _schedule()
    item.inlet_width_in = 10.0
    rule = _rule(geometry_bindings={
        "inlet_width_in": 12.0,
        "inlet_height_in": "inlet_height_in",
        "angle_deg": 90.0,
        "radius_in": 18.0,
    })
    result = resolve_fitting_schedule(
        (item,), (_network(),), _FakeDatabase(),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "INSUFFICIENT_DATA"
    assert "does not match the routed fitting schedule" in result.message
    assert result.fitting_input is None


def test_resolver_rejects_numeric_binding_for_integer_geometry_field():
    rule = _rule(geometry_bindings={
        "inlet_width_in": "inlet_width_in",
        "inlet_height_in": "inlet_height_in",
        "angle_deg": 90.0,
        "radius_in": 18.0,
        "turning_vane_count": 2,
    })
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "INSUFFICIENT_DATA"
    assert "geometry_literals" in result.message
    assert result.fitting_input is None


def test_packaged_cr3_1_matches_the_reviewed_input_and_output_contract():
    with AshraeFittingDatabase() as database:
        fitting = database.get_fitting("CR3-1")
        inputs = database.fitting_inputs("CR3-1")
        outputs = database.fitting_outputs("CR3-1")
    description = " ".join(
        str(value or "") for value in (fitting.label, fitting.title, fitting.description)
    ).casefold()
    assert "without vanes" in description
    assert {item.variable for item in inputs} == {"W", "H", "RR", "Theta", "Q"}
    assert "Co" in {item.variable for item in outputs}
    assert database.sha256 == "b27461a5757f9a8ef72dbf6c69ccb6399fa7e7bddb6fdd810d77080c9ad3879d"


def test_reviewed_elbow_rule_resolves_against_the_packaged_ashrae_database():
    rule = reviewed_rectangular_90_elbow_rule(radius_in=18.0)
    with AshraeFittingDatabase() as database:
        result = resolve_fitting_schedule(
            (_schedule(),), (_network(),), database,
            {"N:S:ELBOW:1": rule}, air_density_kg_m3=1.2,
        )[0]
    assert result.status == "RESOLVED_PROVISIONAL", result.message
    assert result.ashrae_key == "CR3-1"
    assert result.coefficient_k is not None and result.coefficient_k > 0
    assert result.pressure_loss_pa is not None and result.pressure_loss_pa > 0
    assert result.fitting_input is not None
    assert result.fitting_input.coefficient.source_database_sha256 == rule.source_sha256


def test_packaged_po_is_normalized_from_ashrae_standard_density_to_project_density():
    rule = reviewed_rectangular_90_elbow_rule(radius_in=18.0)
    with AshraeFittingDatabase() as database:
        project_density = resolve_fitting_schedule(
            (_schedule(),), (_network(),), database,
            {"N:S:ELBOW:1": rule}, air_density_kg_m3=1.2,
        )[0]
        source_density = resolve_fitting_schedule(
            (_schedule(),), (_network(),), database,
            {"N:S:ELBOW:1": rule}, air_density_kg_m3=1.2013,
        )[0]

    assert project_density.status == "RESOLVED_PROVISIONAL", project_density.message
    assert source_density.status == "RESOLVED_PROVISIONAL", source_density.message
    assert project_density.pressure_loss_pa == pytest.approx(
        source_density.pressure_loss_pa * (1.2 / 1.2013), rel=1e-5,
    )


def test_packaged_cr3_1_source_record_explicitly_identifies_without_vanes():
    with AshraeFittingDatabase() as database:
        fitting = database.get_fitting("CR3-1")
    construction_text = " ".join(
        str(value or "") for value in (fitting.label, fitting.title, fitting.description)
    ).casefold()
    assert "without vanes" in construction_text


def test_resolver_accepts_typed_geometry_literals_compatible_with_ashrae_construction():
    # CR3-1 is explicitly described as "Without Vanes"; zero is compatible.
    rule = _rule(geometry_literals={"turning_vane_count": 0})
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "RESOLVED_PROVISIONAL"
    assert result.fitting_input is not None
    assert result.fitting_input.geometry.turning_vane_count == 0
    assert type(result.fitting_input.geometry.turning_vane_count) is int


def test_resolver_rejects_turning_vanes_for_ashrae_record_without_vanes():
    rule = _rule(geometry_literals={"turning_vane_count": 2})
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "INSUFFICIENT_DATA"
    assert "Without Vanes" in result.message
    assert result.fitting_input is None


def test_resolver_requires_explicit_vane_count_for_rectangular_elbow():
    rule = _rule(geometry_literals={})
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "INSUFFICIENT_DATA"
    assert "explicit turning_vane_count" in result.message
    assert result.fitting_input is None


def test_resolver_rejects_ambiguous_ashrae_vane_construction_description():
    rule = _rule(geometry_literals={"turning_vane_count": 0})
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(label="Rectangular Elbow"),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "INSUFFICIENT_DATA"
    assert "does not explicitly identify its turning-vane construction" in result.message
    assert result.fitting_input is None


def test_resolver_accepts_positive_vane_count_only_for_with_vanes_record():
    rule = _rule(geometry_literals={"turning_vane_count": 2})
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(label="With 2 Vanes"),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "RESOLVED_PROVISIONAL"
    assert result.fitting_input is not None
    assert result.fitting_input.geometry.turning_vane_count == 2


def test_resolver_rejects_vane_count_that_disagrees_with_ashrae_description():
    rule = _rule(geometry_literals={"turning_vane_count": 2})
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(label="With 3 Vanes"),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "INSUFFICIENT_DATA"
    assert "ASHRAE specifies 3 vanes" in result.message
    assert result.fitting_input is None


def test_resolver_rejects_with_vanes_record_without_exact_source_count():
    rule = _rule(geometry_literals={"turning_vane_count": 2})
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(label="With Vanes"),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "INSUFFICIENT_DATA"
    assert "does not specify an exact vane count" in result.message
    assert result.fitting_input is None


def test_resolver_rejects_flow_direction_for_single_path_elbow():
    rule = _rule(geometry_literals={"turning_vane_count": 0, "flow_direction": "STRAIGHT"})
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "INSUFFICIENT_DATA"
    assert "not applicable to ELBOW_90_RECTANGULAR" in result.message
    assert result.fitting_input is None


def test_resolver_rejects_unknown_flow_direction_value():
    rule = _rule(geometry_literals={"turning_vane_count": 0, "flow_direction": "SIDEWAYS"})
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "INSUFFICIENT_DATA"
    assert "flow_direction must be" in result.message
    assert result.fitting_input is None


def test_resolver_rejects_engine_fitting_type_mismatch():
    rule = _rule(engine_fitting_type=FittingType.TEE_BRANCH)
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "INSUFFICIENT_DATA"
    assert "matching engine fitting type" in result.message
    assert result.fitting_input is None


def test_resolver_rejects_invalid_rule_object_without_crashing():
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"ELBOW_90_RECTANGULAR": {"not": "a rule"}}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "RULE_INVALID"
    assert result.fitting_input is None


def test_resolver_rejects_non_mapping_rule_bindings_without_crashing():
    rule = _rule(input_bindings=None)
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "INSUFFICIENT_DATA"
    assert "input_bindings must be a mapping" in result.message
    assert result.fitting_input is None


def test_resolver_requires_exact_source_checksum_pin():
    rule = _rule(source_sha256=None)
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "RULE_SOURCE_CHECKSUM_REQUIRED"
    assert result.fitting_input is None


def test_resolver_rejects_same_version_database_with_different_checksum():
    rule = _rule(source_sha256="0" * 64)
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(version="4.0.0"),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "SOURCE_CHECKSUM_MISMATCH"
    assert result.fitting_input is None



def test_resolver_rejects_height_input_that_disagrees_with_fitting_geometry():
    rule = _rule(input_bindings={
        "W": "inlet_width_in", "H": 10.0,
        "RR": 1.5, "Theta": 90.0, "Q": "airflow_cfm",
    })
    result = resolve_fitting_schedule(
        (_schedule(),), (_network(),), _FakeDatabase(),
        {"ELBOW_90_RECTANGULAR": rule}, air_density_kg_m3=1.2,
    )[0]
    assert result.status == "INSUFFICIENT_DATA"
    assert "inlet_height_in" in result.message
    assert result.fitting_input is None


def _package_schedule_entry(fitting_id: str, network_id: str = "N"):
    return FittingScheduleEntry(
        fitting_id=fitting_id,
        network_id=network_id,
        fitting_type="ELBOW_90_RECTANGULAR",
        node_id=None,
        segment_id="S",
        connected_segment_ids=("S",),
        location_m=(0.0, 0.0),
        inlet_width_in=12.0,
        inlet_height_in=12.0,
        outlet_width_in=12.0,
        outlet_height_in=12.0,
    )


def _typed_package_fitting_input(fitting_id: str):
    from duct_design.fitting.models import (
        CoefficientSource, CoefficientValidity, FittingCoefficient,
        FittingGeometry, FittingInput, FittingType, ReferenceVelocity,
    )

    coefficient = FittingCoefficient(
        coefficient_id=f"{fitting_id}:K",
        fitting_type=FittingType.ELBOW_90_RECTANGULAR,
        k=0.5,
        reference_velocity=ReferenceVelocity.INLET,
        source=CoefficientSource.USER_SUPPLIED,
        source_reference="unit-test typed fitting",
        validity=CoefficientValidity.PROVISIONAL,
    )
    return FittingInput(
        fitting_id=fitting_id,
        segment_id="S",
        fitting_type=FittingType.ELBOW_90_RECTANGULAR,
        airflow_cfm=500.0,
        air_density_kg_m3=1.2,
        coefficient=coefficient,
        geometry=FittingGeometry(
            inlet_width_in=12.0, inlet_height_in=12.0,
            outlet_width_in=12.0, outlet_height_in=12.0,
            angle_deg=90.0, radius_in=18.0,
        ),
    )


def test_routed_package_exposes_only_complete_network_fitting_sets():
    fitting_n = _typed_package_fitting_input("N:F1")
    fitting_m = _typed_package_fitting_input("M:F1")
    package = RoutedCadPackage(
        geometry=SimpleNamespace(entities=(object(),)),
        fitting_schedule=(
            _package_schedule_entry("N:F1", "N"),
            _package_schedule_entry("M:F1", "M"),
        ),
        fitting_resolutions=(
            SimpleNamespace(fitting_id="N:F1", fitting_input=fitting_n, status="RESOLVED"),
            SimpleNamespace(fitting_id="M:F1", fitting_input=fitting_m, status="RESOLVED"),
        ),
    )
    assert package.fitting_inputs_for_network("N") == (fitting_n,)
    assert package.fitting_inputs_for_network("M") == (fitting_m,)
    assert package.fitting_inputs == (fitting_n, fitting_m)


def test_routed_package_rejects_missing_or_partial_resolution_sets():
    entry = _package_schedule_entry("N:F1")
    unresolved_package = RoutedCadPackage(
        geometry=SimpleNamespace(entities=(object(),)),
        fitting_schedule=(entry,),
    )
    with pytest.raises(ValueError, match="has not been resolved"):
        unresolved_package.fitting_inputs_for_network("N")

    partial_package = RoutedCadPackage(
        geometry=SimpleNamespace(entities=(object(),)),
        fitting_schedule=(entry, _package_schedule_entry("N:F2")),
        fitting_resolutions=(
            SimpleNamespace(fitting_id="N:F1", fitting_input=object(), status="RESOLVED"),
        ),
    )
    with pytest.raises(ValueError, match="has not been resolved"):
        partial_package.fitting_inputs_for_network("N")


def test_routed_package_rejects_any_unresolved_fitting_in_network():
    package = RoutedCadPackage(
        geometry=SimpleNamespace(entities=(object(),)),
        fitting_schedule=(_package_schedule_entry("N:F1"),),
        fitting_resolutions=(
            SimpleNamespace(
                fitting_id="N:F1",
                fitting_input=None,
                status="INSUFFICIENT_DATA",
                message="missing tee path",
            ),
        ),
    )
    with pytest.raises(ValueError, match="not fully calculable"):
        package.fitting_inputs_for_network("N")


def test_routed_package_rejects_duplicate_or_mismatched_resolution_identities():
    entries = (_package_schedule_entry("N:F1"), _package_schedule_entry("N:F2"))
    duplicate = RoutedCadPackage(
        geometry=SimpleNamespace(entities=(object(),)),
        fitting_schedule=entries,
        fitting_resolutions=(
            SimpleNamespace(fitting_id="N:F1", fitting_input=object(), status="RESOLVED"),
            SimpleNamespace(fitting_id="N:F1", fitting_input=object(), status="RESOLVED"),
        ),
    )
    with pytest.raises(ValueError, match="duplicate fitting identities"):
        duplicate.fitting_inputs_for_network("N")

    mismatched = RoutedCadPackage(
        geometry=SimpleNamespace(entities=(object(),)),
        fitting_schedule=entries,
        fitting_resolutions=(
            SimpleNamespace(fitting_id="N:F1", fitting_input=object(), status="RESOLVED"),
            SimpleNamespace(fitting_id="N:OTHER", fitting_input=object(), status="RESOLVED"),
        ),
    )
    with pytest.raises(ValueError, match="do not match the fitting schedule"):
        mismatched.fitting_inputs_for_network("N")


def test_routed_package_returns_empty_for_network_without_fitting_schedule():
    package = RoutedCadPackage(
        geometry=SimpleNamespace(entities=(object(),)),
        fitting_schedule=(),
    )
    assert package.fitting_inputs_for_network("N") == ()
    assert package.fitting_inputs == ()

def test_reviewed_mitered_rectangular_elbow_resolves_from_cr3_6_with_inlet_velocity():
    schedule = _schedule()
    schedule.construction_type = "MITERED_NO_VANES"
    rule = reviewed_rectangular_90_mitered_elbow_rule()
    with AshraeFittingDatabase() as database:
        result = resolve_fitting_schedule(
            (schedule,), (_network(),), database,
            {schedule.fitting_id: rule}, air_density_kg_m3=1.2,
        )[0]
    assert result.status == "RESOLVED_PROVISIONAL"
    assert result.ashrae_key == "CR3-6"
    assert result.coefficient_k is not None and result.coefficient_k > 0
    assert result.fitting_input is not None
    assert result.fitting_input.reference_velocity is ReferenceVelocity.INLET
    assert result.fitting_input.geometry.angle_deg == pytest.approx(90.0)
    assert result.fitting_input.geometry.radius_in is None
    assert result.fitting_input.geometry.turning_vane_count == 0
    assert result.fitting_input.geometry.construction_type == "MITERED_NO_VANES"
    assert result.fitting_input.coefficient.validity.value == "PROVISIONAL"


def test_mitered_rule_rejects_a_schedule_with_a_different_construction():
    schedule = _schedule()
    schedule.construction_type = "SMOOTH_RADIUS_NO_VANES"
    result = resolve_fitting_schedule(
        (schedule,), (_network(),), _FakeDatabase(),
        {schedule.fitting_id: reviewed_rectangular_90_mitered_elbow_rule()},
        air_density_kg_m3=1.2,
    )[0]
    assert result.status == "CONSTRUCTION_TYPE_MISMATCH"

