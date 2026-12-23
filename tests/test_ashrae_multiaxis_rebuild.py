"""Regression tests for source-faithful ASHRAE multi-axis table reconstruction."""

import math

import pytest

from duct_design.fitting.ashrae_database.models import AshraeEvaluationError
from duct_design.fitting.ashrae_database.repository import AshraeFittingDatabase
from duct_design.fitting.ashrae_database.multiaxis_rebuild import MULTI_AXIS_IMPORT_REVISION
from duct_design.fitting.ashrae_database.bridge import fitting_input_from_evaluation
from duct_design.fitting.models import FittingGeometry, FittingType, ReferenceVelocity
from integration.cad_p4_application import _fitting_input_from_dict


def test_packaged_database_reconstructs_safe_source_multi_axis_blocks():
    with AshraeFittingDatabase() as database:
        audit = database.audit_summary()
        report = audit["multi_axis_rebuild"]

        assert database.import_revision == MULTI_AXIS_IMPORT_REVISION
        assert report["source_blocks"] == 38
        assert report["reparsed_blocks"] == 36
        assert report["unresolved_blocks"] == 2
        assert report["points_restored"] == 21217
        assert audit["incomplete_multi_axis_table_blocks"] == 4
        assert audit["sparse_multi_axis_table_blocks"] == 13
        assert audit["full_grid_multi_axis_table_blocks"] == 25
        assert audit["declared_foreign_key_violations"] == 163
        assert audit["declared_foreign_key_violation_breakdown"] == {
            "total": 163,
            "case_only_menu_key_references": 9,
            "malformed_key_references": 3,
            "unresolved_menu_key_references": 151,
        }
        assert audit["menu_key_orphan_exact_case_count"] == 194
        assert audit["menu_key_orphan_count"] == 179
        assert audit["case_only_menu_key_references_by_table"]["TblBlock"] == 6
        assert {item["key"] for item in report["unresolved"]} == {
            "ED5-2", "ED5-3"
        }

        # These source blocks previously failed because row labels were aligned
        # by token start and ED5-9 uses tab-separated columns.
        for key in ("CD6-3", "CR6-4"):
            result = database.evaluate(key, {})
            assert math.isfinite(result.outputs["Co"])
        wye = database.evaluate("ED5-9", {})
        assert math.isfinite(wye.outputs["Cb1"])
        assert math.isfinite(wye.outputs["Cb2"])


def test_wye_uses_reconstructed_3d_source_grid_and_keeps_path_coefficients_distinct():
    with AshraeFittingDatabase() as database:
        result = database.evaluate(
            "ED5-1",
            {"Ds": 11.0, "Db": 6.0, "Dc": 12.0, "Qs": 1200.0, "Qb": 300.0},
        )

        assert result.outputs["Cb"] == pytest.approx(-0.4299326599, abs=1e-5)
        assert result.outputs["Cs"] == pytest.approx(-0.0211111, abs=1e-5)
        assert result.source_import_revision == MULTI_AXIS_IMPORT_REVISION

        with pytest.raises((ValueError, AshraeEvaluationError)):
            fitting_input_from_evaluation(
                result,
                fitting_id="DOUBLE-WYE",
                segment_id="BRANCH-1",
                airflow_cfm=300.0,
                air_density_kg_m3=1.204,
                fitting_type=FittingType.OTHER,
                reference_velocity=ReferenceVelocity.BRANCH,
                geometry=FittingGeometry(),
                coefficient_variable="Cb",
            )



def test_case_only_menu_key_references_are_resolved_without_mutating_source():
    with AshraeFittingDatabase() as database:
        inputs = database.fitting_inputs("SR5-13")
        assert len(inputs) == 8
        assert {item.variable for item in inputs} == {
            "H", "W", "Hs", "Ws", "Hb", "Wb", "Qc", "Qb"
        }
        result = database.evaluate("SR5-13", {})
        assert {"Cb", "Cs"} <= set(result.outputs)
        assert all(math.isfinite(value) for value in result.outputs.values())

        # These Menu records have TblBlock/TblFile keys with different casing.
        # The source rows remain unchanged; repository lookups are case-insensitive.
        assert database.evaluate("ER2-2", {}).outputs
        assert database.evaluate("CD3-21", {}).outputs
        assert database.evaluate("CR9-3", {}).outputs
        assert database.evaluate("CR9-4", {}).outputs

def test_import_revision_survives_typed_fitting_snapshot_reconstruction():
    payload = {
        "fitting_id": "FIT-IMPORT-REVISION",
        "segment_id": "SEG-1",
        "fitting_type": FittingType.OTHER.value,
        "airflow_cfm": 500.0,
        "air_density_kg_m3": 1.204,
        "coefficient": {
            "coefficient_id": "K-IMPORT-REVISION",
            "fitting_type": FittingType.OTHER.value,
            "k": 0.5,
            "reference_velocity": ReferenceVelocity.INLET.value,
            "source": "CATALOG_REFERENCE",
            "source_reference": "ASHRAE source import revision test",
            "validity": "PROVISIONAL",
            "source_version": "4.0.0",
            "source_database_sha256": "b27461a5757f9a8ef72dbf6c69ccb6399fa7e7bddb6fdd810d77080c9ad3879d",
            "source_import_revision": MULTI_AXIS_IMPORT_REVISION,
        },
        "geometry": {"inlet_width_in": 12.0, "inlet_height_in": 12.0},
    }
    restored = _fitting_input_from_dict(payload)
    assert restored.coefficient.source_import_revision == MULTI_AXIS_IMPORT_REVISION
