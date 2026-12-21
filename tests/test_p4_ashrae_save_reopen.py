"""End-to-end P4 persistence coverage for evaluated ASHRAE fitting inputs."""

from dataclasses import replace
from types import SimpleNamespace
import copy

import pytest

from duct_design.fitting.database import (
    AshraeFittingDatabase,
    fitting_input_from_evaluation,
)
from duct_design.fitting.models import (
    FittingGeometry,
    FittingType,
    ReferenceVelocity,
)
from duct_design.orchestrator import FanBoundaryInput
from integration.cad_p4_application import recalculate_p4_network
from project_persistence import create_project_document, load_project, restore_p4_state, save_project
from test_ashrae_fitting_database import make_database
from test_p44_invalidation_and_persistence import _build_full_project, _settings


def test_p4_ashrae_fitting_inputs_survive_project_save_reopen_and_recalculation(tmp_path):
    database_path = tmp_path / "ashrae_duct.sqlite"
    make_database(database_path)
    with AshraeFittingDatabase(database_path) as database:
        evaluation = database.evaluate("TST-1", {"X": 5.0, "Y": 5.0})
        fitting = fitting_input_from_evaluation(
            evaluation,
            fitting_id="FIT-ASHRAE-ROUNDTRIP",
            segment_id="SUP-MAIN",
            airflow_cfm=0.0,
            air_density_kg_m3=1.204,
            fitting_type=FittingType.ELBOW_90_RECTANGULAR,
            reference_velocity=ReferenceVelocity.INLET,
            geometry=FittingGeometry(inlet_width_in=12.0, inlet_height_in=12.0),
        )

    service, ctx, p4_state, _, _, _ = _build_full_project()
    segment_id = p4_state["networks"]["SUP-1"]["network"]["segments"][0]["segment_id"]
    fitting = replace(fitting, segment_id=segment_id, air_density_kg_m3=(1.204 / 16.01846), air_density_unit="lb/ft³")
    calculated = recalculate_p4_network(
        ctx,
        p4_state,
        network_id="SUP-1",
        fittings=(fitting,),
        fan_boundary=FanBoundaryInput(air_density_kg_m3=(1.204 / 16.01846), air_density_unit="lb/ft³"),
    )
    snapshot = calculated.p4_state["networks"]["SUP-1"]["result_snapshot"]
    saved_inputs = snapshot["provenance"]["calculation_inputs"]["fittings"]
    assert len(saved_inputs) == 1
    saved_boundary = snapshot["provenance"]["calculation_inputs"]["fan_boundary"]
    assert saved_inputs[0]["air_density_kg_m3"] == (1.204 / 16.01846)
    assert saved_inputs[0]["air_density_unit"] == "lb/ft³"
    assert saved_boundary["air_density_kg_m3"] == (1.204 / 16.01846)
    assert saved_boundary["air_density_unit"] == "lb/ft³"
    calculated.p4_state["system_fan_budgets"] = {
        "SYS-1": {
            "system_id": "SYS-1",
            "fan_id": "FAN-1",
            "supply_network_id": "SUP-1",
            "return_network_id": "RET-1",
            "supply_input_fingerprint": "supply-fingerprint",
            "return_input_fingerprint": "return-fingerprint",
            "dependency_status": "STALE",
            "fan_result": {
                "fan_id": "FAN-1",
                "fesp_is_authoritative": False,
            },
        },
    }
    assert saved_inputs[0]["coefficient"]["source"] == "CATALOG_REFERENCE"
    assert saved_inputs[0]["coefficient"]["validity"] == "PROVISIONAL"
    assert saved_inputs[0]["coefficient"]["source_version"] == "test-1"

    document = create_project_document(
        ctx.cart,
        _settings(),
        systems=[
            {"system_id": "SYS-1", "name": "SYS-1", "total_btu": 36000.0, "sensible_btu": 28000.0, "cfm": 896.0, "heating_btu": 0.0, "esp": 0.25, "status": "Added", "model": "53QDMT60-518"},
            {"system_id": "SYS-2", "name": "SYS-2", "total_btu": 24000.0, "sensible_btu": 18000.0, "cfm": 500.0, "heating_btu": 0.0, "esp": 0.25, "status": "Added", "model": "53QDMT60-518"},
        ],
        project_name="P4 ASHRAE round trip",
        selections=list(ctx.confirmed_selections.values()),
        engineering_data={
            "unified_dependencies": ctx.unified_dependencies,
            "unified_room_registry": service.to_dict(),
            "project_components": ctx.project_components,
            "project_relationships": ctx.project_relationships.to_dict(),
            "p4_state": calculated.p4_state,
        },
    )
    project_path = tmp_path / "p4-ashrae-roundtrip.ductdx"
    save_project(project_path, document)

    reopened = load_project(project_path)
    restored = restore_p4_state(reopened)
    restored_snapshot = restored["networks"]["SUP-1"]["result_snapshot"]
    restored_inputs = restored_snapshot["provenance"]["calculation_inputs"]["fittings"]
    restored_boundary = restored_snapshot["provenance"]["calculation_inputs"]["fan_boundary"]
    assert restored_inputs == saved_inputs
    assert restored_boundary == saved_boundary
    assert restored_boundary["air_density_unit"] == "lb/ft³"
    assert restored["system_fan_budgets"]["SYS-1"]["dependency_status"] == "STALE"
    assert restored["system_fan_budgets"]["SYS-1"]["fan_result"]["fesp_is_authoritative"] is False
    assert restored_inputs[0]["air_density_kg_m3"] == (1.204 / 16.01846)
    assert restored_inputs[0]["air_density_unit"] == "lb/ft³"

    recalculated = recalculate_p4_network(
        ctx,
        restored,
        network_id="SUP-1",
    )
    recalculated_snapshot = recalculated.p4_state["networks"]["SUP-1"]["result_snapshot"]
    recalculated_input = recalculated_snapshot["provenance"]["calculation_inputs"]["fittings"][0]
    assert recalculated_input["air_density_kg_m3"] == (1.204 / 16.01846)
    assert recalculated_input["air_density_unit"] == "lb/ft³"
    assert recalculated_input["coefficient"]["source_version"] == "test-1"
    assert recalculated_input["coefficient"]["evaluation_unit_system"] == "IP"
    assert recalculated_input["coefficient"]["evaluation_inputs"] == [["X", 5.0], ["Y", 5.0]]
    assert recalculated_input["coefficient"]["evaluation_input_units"] == [["X", "(X)"], ["Y", "(Y)"]]
    assert recalculated_input["coefficient"]["evaluation_outputs"] == [["Co", 7.5]]
    assert recalculated_input["coefficient"]["evaluation_output_units"] == [["Co", "(Co)"]]
    assert recalculated_snapshot["input_fingerprint"] == restored_snapshot["input_fingerprint"]
    assert recalculated_snapshot["fitting_results"][0]["fitting_id"] == "FIT-ASHRAE-ROUNDTRIP"


def test_p4_recalculation_applies_routed_package_as_one_complete_fitting_set(tmp_path):
    database_path = tmp_path / "ashrae_duct.sqlite"
    make_database(database_path)
    with AshraeFittingDatabase(database_path) as database:
        evaluation = database.evaluate("TST-1", {"X": 5.0, "Y": 5.0})
        fitting = fitting_input_from_evaluation(
            evaluation,
            fitting_id="FIT-ROUTED-PACKAGE",
            segment_id="SUP-MAIN",
            airflow_cfm=0.0,
            air_density_kg_m3=1.204,
            fitting_type=FittingType.ELBOW_90_RECTANGULAR,
            reference_velocity=ReferenceVelocity.INLET,
            geometry=FittingGeometry(inlet_width_in=12.0, inlet_height_in=12.0),
        )

    _, ctx, p4_state, _, _, _ = _build_full_project()
    segment_id = p4_state["networks"]["SUP-1"]["network"]["segments"][0]["segment_id"]
    fitting = replace(fitting, segment_id=segment_id)
    first = recalculate_p4_network(
        ctx, p4_state, network_id="SUP-1", fittings=(fitting,),
    )
    routed_package = SimpleNamespace(
        fitting_inputs_for_network=lambda network_id: (fitting,),
    )
    applied = recalculate_p4_network(
        ctx,
        first.p4_state,
        network_id="SUP-1",
        fittings=(),
        routed_cad_package=routed_package,
    )
    saved = applied.p4_state["networks"]["SUP-1"]["result_snapshot"]
    saved_fittings = saved["provenance"]["calculation_inputs"]["fittings"]
    assert len(saved_fittings) == 1
    assert saved_fittings[0]["fitting_id"] == "FIT-ROUTED-PACKAGE"
    assert saved["fitting_results"][0]["fitting_id"] == "FIT-ROUTED-PACKAGE"


def test_p4_recalculation_rejects_unresolved_routed_package_without_mutating_state():
    from integration.cad_p4_application import CadP4ApplicationError

    _, ctx, p4_state, _, _, _ = _build_full_project()
    original = copy.deepcopy(p4_state)

    def unresolved(_network_id):
        raise ValueError("N:S:TEE:1: INSUFFICIENT_DATA - main and branch paths are separate")

    package = SimpleNamespace(fitting_inputs_for_network=unresolved)
    with pytest.raises(CadP4ApplicationError, match="not fully resolved"):
        recalculate_p4_network(
            ctx, p4_state, network_id="SUP-1", fittings=(), routed_cad_package=package,
        )
    assert p4_state == original


def test_p4_recalculation_rejects_density_mismatch_without_mutating_saved_state():
    from duct_design.fitting.models import (
        CoefficientSource,
        CoefficientValidity,
        FittingCoefficient,
        FittingInput,
    )
    from integration.cad_p4_application import CadP4ApplicationError

    _, ctx, p4_state, _, _, _ = _build_full_project()
    segment_id = p4_state["networks"]["SUP-1"]["network"]["segments"][0]["segment_id"]
    fitting = FittingInput(
        fitting_id="FIT-DENSITY-MISMATCH",
        segment_id=segment_id,
        fitting_type=FittingType.OTHER,
        airflow_cfm=0.0,
        air_density_kg_m3=1.25,
        coefficient=FittingCoefficient(
            coefficient_id="DENSITY-MISMATCH-K",
            fitting_type=FittingType.OTHER,
            k=0.3,
            reference_velocity=ReferenceVelocity.USER_DEFINED,
            source=CoefficientSource.USER_SUPPLIED,
            source_reference="P4 density mismatch regression",
            validity=CoefficientValidity.PROVISIONAL,
        ),
        reference_velocity_fpm=0.0,
    )
    original_state = copy.deepcopy(p4_state)
    with pytest.raises(CadP4ApplicationError, match="does not match Fan Boundary air density"):
        recalculate_p4_network(
            ctx, p4_state, network_id="SUP-1", fittings=(fitting,),
        )
    assert p4_state == original_state

    matching_fitting = replace(fitting, air_density_kg_m3=1.204)
    with pytest.raises(CadP4ApplicationError, match="does not match Fan Boundary air density"):
        recalculate_p4_network(
            ctx,
            p4_state,
            network_id="SUP-1",
            fittings=(matching_fitting,),
            fan_boundary=FanBoundaryInput(air_density_kg_m3=1.30),
        )
    assert p4_state == original_state
