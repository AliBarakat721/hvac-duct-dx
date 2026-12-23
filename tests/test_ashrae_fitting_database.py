import sqlite3

import pytest

from duct_design.fitting.database import (
    AshraeDatabaseError,
    AshraeEvaluationError,
    AshraeFittingDatabase,
    fitting_input_from_evaluation,
)


@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def make_database(path):
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE Version(Version TEXT);
        INSERT INTO Version VALUES ('test-1');
        CREATE TABLE Menu(Key TEXT PRIMARY KEY, Parent TEXT, Label TEXT, Title1 TEXT, Title2 TEXT, "Order" REAL);
        CREATE TABLE Input(
            InputID INTEGER PRIMARY KEY, Key TEXT, Variable TEXT, "Order" REAL,
            Prompt TEXT, IPUnitID TEXT, IPDecimals INTEGER, IPMinimum REAL,
            IPMaximum REAL, IPDefault REAL, SIUnitID TEXT, SIDecimals INTEGER,
            SIMinimum REAL, SIMaximum REAL, SIDefault REAL
        );
        CREATE TABLE Output(
            OutputID INTEGER PRIMARY KEY, Key TEXT, Variable TEXT, "Order" REAL,
            Prompt TEXT, IPUnitID TEXT, IPDecimals REAL, SIUnitID TEXT, SIDecimals REAL
        );
        CREATE TABLE Equation(
            EquationID INTEGER PRIMARY KEY, Key TEXT, "Order" REAL,
            Equation TEXT, Input REAL, Value REAL
        );
        CREATE TABLE Constants(Variable TEXT PRIMARY KEY, IPValue REAL, SIValue REAL, Description TEXT, Calculated INTEGER);
        CREATE TABLE TblFile(Key TEXT PRIMARY KEY, Title TEXT, Rev TEXT, Date TEXT, By TEXT, NoTable INTEGER, RawText TEXT);
        CREATE TABLE TblBlock(BlockID INTEGER PRIMARY KEY, Key TEXT, Segment INTEGER, OutputVariable TEXT, ColVar TEXT, RowVar1 TEXT, RowVar2 TEXT, Kind TEXT);
        CREATE TABLE TblDataPoint(BlockID INTEGER, RowKey1 TEXT, RowKey2 TEXT, ColKey TEXT, Value REAL);
        """
    )
    connection.execute("INSERT INTO Menu VALUES ('TST',NULL,'Test','Test',NULL,0)")
    connection.execute("INSERT INTO Menu VALUES ('TST-1','TST','Test fitting','Test fitting',NULL,1)")
    connection.execute(
        """INSERT INTO Input VALUES
           (1,'TST-1','X',1,'Column input','(X)',2,0,100,5,'(X)',2,0,100,5),
           (2,'TST-1','Y',2,'Row input','(Y)',2,0,10,5,'(Y)',2,0,10,5)"""
    )
    connection.execute(
        "INSERT INTO Output VALUES (1,'TST-1','Co',1,'Loss coefficient','(Co)',3,'(Co)',3)"
    )
    connection.execute(
        "INSERT INTO Equation VALUES (1,'TST-1',1,'Co=fcn(X,Y,1)',NULL,NULL)"
    )
    connection.execute(
        "INSERT INTO TblBlock VALUES (1,'TST-1',0,'Co','X','Y',NULL,'table')"
    )
    for y, row in ((0, (0, 0)), (10, (10, 20))):
        for x, value in ((0, row[0]), (10, row[1])):
            connection.execute(
                "INSERT INTO TblDataPoint VALUES (1,?,?,?,?)",
                (str(y), None, str(x), value),
            )
    connection.commit()
    connection.close()


@pytest.fixture
def fitting_db(tmp_path):
    path = tmp_path / "ashrae_duct.sqlite"
    make_database(path)
    with AshraeFittingDatabase(path) as database:
        yield database


def test_casefold_duplicate_menu_keys_are_rejected_as_ambiguous(tmp_path):
    path = tmp_path / "ambiguous-menu.sqlite"
    make_database(path)
    connection = sqlite3.connect(path)
    connection.execute("INSERT INTO Menu VALUES ('tst-1','TST','Duplicate test fitting','Duplicate',NULL,2)")
    connection.commit()
    connection.close()
    with AshraeFittingDatabase(path) as database:
        with pytest.raises(AshraeDatabaseError, match="Ambiguous ASHRAE Menu key"):
            database.get_fitting("Tst-1")
        assert database.get_fitting("TST-1").key == "TST-1"
        assert len(database.fitting_inputs("TST-1")) == 2

def test_database_tree_and_search(fitting_db):
    assert fitting_db.categories()[0]["Key"] == "TST"
    assert fitting_db.search("Test")[0].key == "TST-1"
    assert fitting_db.get_fitting("TST-1").path == ("Test", "Test fitting")


def test_safe_equation_and_bilinear_table_interpolation(fitting_db):
    result = fitting_db.evaluate("TST-1", {"X": 5, "Y": 5})
    assert result.coefficient_variable == "Co"
    assert result.coefficient_value == pytest.approx(7.5)
    assert result.outputs["Co"] == pytest.approx(7.5)
    assert result.source_version == "test-1"


def test_table_extrapolation_is_rejected(fitting_db):
    with pytest.raises(AshraeEvaluationError, match="outside"):
        fitting_db.evaluate("TST-1", {"X": 11, "Y": 5})


def test_unknown_fitting_is_rejected(fitting_db):
    with pytest.raises(KeyError):
        fitting_db.evaluate("NO-SUCH-FITTING", {})


def test_missing_database_is_actionable(tmp_path, monkeypatch):
    monkeypatch.setenv("HVAC_DX_ASHRAE_FITTING_DB", str(tmp_path / "missing.sqlite"))
    with pytest.raises(AshraeDatabaseError, match="HVAC_DX_ASHRAE_FITTING_DB"):
        AshraeFittingDatabase()


def test_unknown_python_expression_is_not_executed(fitting_db):
    connection = sqlite3.connect(fitting_db.path)
    connection.execute("UPDATE Equation SET Equation=? WHERE Key='TST-1'", ("Co=__import__('os').system('id')",))
    connection.commit()
    connection.close()
    with pytest.raises(AshraeEvaluationError, match="Unsupported expression"):
        fitting_db.evaluate("TST-1", {"X": 5, "Y": 5})


def test_three_axis_table_uses_ashrae_fcn_argument_order(fitting_db):
    connection = sqlite3.connect(fitting_db.path)
    connection.execute(
        "INSERT INTO Input VALUES (3,'TST-1','Z',3,'Third axis','(Z)',2,0,10,5,'(Z)',2,0,10,5)"
    )
    connection.execute("UPDATE Equation SET Equation='Co=fcn(X,Z,Y,1)' WHERE Key='TST-1'")
    connection.execute("UPDATE TblBlock SET RowVar2='Z' WHERE Key='TST-1'")
    connection.execute("DELETE FROM TblDataPoint WHERE BlockID=1")
    for z in (0, 10):
        for y in (0, 10):
            for x in (0, 10):
                connection.execute(
                    "INSERT INTO TblDataPoint VALUES (1,?,?,?,?)",
                    (str(y), str(z), str(x), float(x + 10 * y + 100 * z)),
                )
    connection.commit()
    connection.close()
    result = fitting_db.evaluate("TST-1", {"X": 5, "Y": 2, "Z": 8})
    assert result.coefficient_value == pytest.approx(825)


def test_audit_summary_separates_declared_fk_violations_from_logical_orphans(fitting_db):
    connection = sqlite3.connect(fitting_db.path)
    connection.execute(
        "CREATE TABLE FKProbe (ParentKey TEXT REFERENCES Menu(Key))"
    )
    connection.execute("INSERT INTO FKProbe VALUES ('MISSING-PARENT')")
    connection.execute(
        "INSERT INTO Menu VALUES ('ORPHAN-CHILD','MISSING-PARENT','Orphan','Orphan',NULL,2)"
    )
    connection.commit()
    connection.close()

    audit = fitting_db.audit_summary()
    assert audit["declared_foreign_key_violations"] == 1
    assert audit["declared_foreign_key_violation_details"][0]["table"] == "FKProbe"
    assert audit["menu_parent_orphans"] == 1
    # The existing source-key audit is distinct from SQLite's declared FK check.
    assert audit["menu_key_orphan_count"] == 0


def test_get_fitting_rejects_broken_menu_parent_instead_of_returning_partial_path(fitting_db):
    connection = sqlite3.connect(fitting_db.path)
    connection.execute(
        "UPDATE Menu SET Parent='MISSING-PARENT' WHERE Key='TST-1'"
    )
    connection.commit()
    connection.close()

    with pytest.raises(AshraeDatabaseError, match="Broken ASHRAE Menu hierarchy"):
        fitting_db.get_fitting("TST-1")


def test_audit_summary_reports_catalog_completeness(fitting_db):
    audit = fitting_db.audit_summary()
    assert audit["version"] == "test-1"
    assert audit["fitting_leaves"] == 1
    assert audit["fittings_missing_outputs"] == 0
    assert audit["fittings_missing_equations"] == 0
    assert audit["incomplete_multi_axis_table_blocks"] == 0
    assert audit["sparse_multi_axis_table_blocks"] == 0
    assert audit["source_import_revision"] == fitting_db.import_revision


def test_evaluation_bridges_into_existing_typed_network_input(fitting_db):
    from duct_design.fitting.models import FittingGeometry, FittingType, ReferenceVelocity

    result = fitting_db.evaluate("TST-1", {"X": 5, "Y": 5})
    network_input = fitting_input_from_evaluation(
        result,
        fitting_id="F-01",
        segment_id="S-01",
        airflow_cfm=500,
        air_density_kg_m3=1.2,
        fitting_type=FittingType.ELBOW_90_RECTANGULAR,
        reference_velocity=ReferenceVelocity.INLET,
        geometry=FittingGeometry(inlet_width_in=12, inlet_height_in=12),
    )
    assert network_input.coefficient.k == pytest.approx(7.5)
    assert network_input.coefficient.source.value == "CATALOG_REFERENCE"
    assert network_input.coefficient.validity.value == "PROVISIONAL"
    assert network_input.coefficient.source_version == "test-1"
    assert network_input.coefficient.source_import_revision == fitting_db.import_revision
    assert network_input.coefficient.evaluation_unit_system == "IP"
    assert dict(network_input.coefficient.evaluation_inputs) == {"X": 5.0, "Y": 5.0}
    assert dict(network_input.coefficient.evaluation_input_units) == {
        "X": "(X)", "Y": "(Y)"
    }
    assert dict(network_input.coefficient.evaluation_outputs) == {"Co": 7.5}


def test_incomplete_interpolation_grid_is_rejected(fitting_db):
    connection = sqlite3.connect(fitting_db.path)
    connection.execute(
        "DELETE FROM TblDataPoint WHERE BlockID=1 AND RowKey1='10' AND ColKey='10'"
    )
    connection.commit()
    connection.close()
    with pytest.raises(AshraeEvaluationError, match="grid is incomplete"):
        fitting_db.evaluate("TST-1", {"X": 5, "Y": 5})


def test_qt_fitting_dialog_requires_explicit_output_and_uses_only_zero_legacy_k_segments(
    monkeypatch, qapp
):
    from duct_design.fitting.ashrae_database.models import (
        AshraeEvaluation,
        AshraeFitting,
        AshraeInput,
        AshraeOutput,
    )
    import duct_design.fitting.qt_dialog as qt_dialog

    fitting = AshraeFitting(
        key="TST-1",
        label="Test elbow",
        title="Test elbow",
        description=None,
        path=("Duct fittings", "Elbows", "Test elbow"),
    )
    evaluation = AshraeEvaluation(
        fitting=fitting,
        inputs={"W": 12.0, "H": 10.0},
        outputs={"Co": 0.5, "Po": 0.08},
        units={"Co": "(Co)", "Po": "(in.w.g.)"},
        coefficient_variable=None,
        coefficient_value=None,
        pressure_loss_variable="Po",
        pressure_loss_value=0.08,
        source_version="test-1",
        input_units={"W": "in", "H": "in"},
        unit_system="IP",
    )

    class FakeDatabase:
        version = "test-1"

        def __init__(self):
            self.closed = False

        def search(self, _query, limit=100):
            return [fitting]

        def get_fitting(self, _key):
            return fitting

        def fitting_inputs(self, _key):
            return [
                AshraeInput("W", "Inlet width", "in", "mm", 12.0, 304.8, 1.0, 60.0, 25.4, 1524.0),
                AshraeInput("H", "Inlet height", "in", "mm", 10.0, 254.0, 1.0, 60.0, 25.4, 1524.0),
            ]

        def fitting_outputs(self, _key):
            return [
                AshraeOutput("Co", "Loss coefficient", "(Co)", "(Co)"),
                AshraeOutput("Po", "Pressure loss", "(in.w.g.)", "(Pa)"),
            ]

        def evaluate(self, _key, values, imperial=True):
            self.last_values = dict(values)
            return AshraeEvaluation(
                fitting=fitting,
                inputs=dict(values),
                outputs=dict(evaluation.outputs),
                units=dict(evaluation.units),
                coefficient_variable=None,
                coefficient_value=None,
                pressure_loss_variable="Po",
                pressure_loss_value=0.08,
                source_version="test-1",
                input_units={"W": "in", "H": "in"},
                unit_system="IP",
            )

        def close(self):
            self.closed = True

    fake_database = FakeDatabase()
    monkeypatch.setattr(qt_dialog, "AshraeFittingDatabase", lambda: fake_database)
    dialog = qt_dialog.AddFittingInputDialog({
        "segments": [
            {"segment_id": "S1", "airflow_cfm": 500.0, "fitting_k": 0.0},
            {"segment_id": "S2", "airflow_cfm": 600.0, "fitting_k": 0.25},
        ],
    })
    try:
        assert dialog.segment_combo.findData("S1") >= 0
        assert dialog.segment_combo.findData("S2") == -1
        dialog._input_edits["W"].setText("12.5")
        dialog._evaluate()
        assert fake_database.last_values == {"W": 12.5, "H": 10.0}
        assert not dialog.output_combo.currentData()

        dialog.output_combo.setCurrentIndex(dialog.output_combo.findData("Co"))
        dialog.fitting_id_edit.setText("FIT-01")
        dialog.segment_combo.setCurrentIndex(dialog.segment_combo.findData("S1"))
        dialog.fitting_type_combo.setCurrentIndex(
            dialog.fitting_type_combo.findData("ELBOW_90_RECTANGULAR")
        )
        dialog.reference_combo.setCurrentIndex(dialog.reference_combo.findData("INLET"))
        dialog.density_edit.setText("1.204")
        dialog._geometry_edits["inlet_width_in"].setText("12.5")
        dialog._geometry_edits["inlet_height_in"].setText("10")
        dialog.turning_vane_count_edit.setText("2")
        dialog.flow_direction_combo.setCurrentIndex(
            dialog.flow_direction_combo.findData("STRAIGHT")
        )
        dialog.viscosity_edit.setText("1.81e-5")
        dialog.distance_edit.setText("10")
        dialog.k_uncertainty_edit.setText("0.02")
        dialog.density_uncertainty_edit.setText("0.01")
        dialog.velocity_uncertainty_edit.setText("5")
        dialog.uncertainties_independent_checkbox.setChecked(True)
        dialog.geometry_consistency_checkbox.setChecked(True)
        dialog._accept_input()

        assert dialog.result_input is not None
        assert dialog.result_input.segment_id == "S1"
        assert dialog.result_input.airflow_cfm == 500.0
        assert dialog.result_input.coefficient.k == 0.5
        assert dialog.result_input.coefficient.validity.value == "PROVISIONAL"
        assert dialog.result_input.geometry.inlet_width_in == 12.5
        assert dict(dialog.result_input.coefficient.evaluation_inputs) == {
            "W": 12.5, "H": 10.0
        }
        assert dict(dialog.result_input.coefficient.evaluation_input_units) == {
            "W": "in", "H": "in"
        }
        assert dialog.result_input.coefficient.evaluation_unit_system == "IP"
        assert dialog.result_input.geometry.turning_vane_count == 2
        assert dialog.result_input.geometry.flow_direction == "STRAIGHT"
        assert dialog.result_input.air_dynamic_viscosity_pa_s == 1.81e-5
        assert dialog.result_input.distance_along_segment_in == 10.0
        assert dialog.result_input.coefficient.standard_uncertainty_k == 0.02
        assert dialog.result_input.air_density_standard_uncertainty_kg_m3 == 0.01
        assert dialog.result_input.reference_velocity_standard_uncertainty_fpm == 5.0
        assert dialog.result_input.uncertainties_independent is True
    finally:
        dialog.reject()
    assert fake_database.closed


def test_bridge_rejects_dimensional_output_as_loss_coefficient(fitting_db):
    from duct_design.fitting.ashrae_database.bridge import coefficient_from_evaluation
    from duct_design.fitting.ashrae_database.models import AshraeEvaluation
    from duct_design.fitting.models import FittingType, ReferenceVelocity

    fitting = fitting_db.get_fitting("TST-1")
    dimensional = AshraeEvaluation(
        fitting=fitting,
        inputs={"X": 5.0},
        outputs={"Velocity": 900.0},
        units={"Velocity": "(fpm)"},
        coefficient_variable=None,
        coefficient_value=None,
        pressure_loss_variable=None,
        pressure_loss_value=None,
        source_version="test-1",
    )
    with pytest.raises(AshraeEvaluationError, match="not verified as dimensionless"):
        coefficient_from_evaluation(
            dimensional,
            fitting_type=FittingType.ELBOW_90_RECTANGULAR,
            reference_velocity=ReferenceVelocity.INLET,
            coefficient_variable="Velocity",
        )


def test_bridge_accepts_explicit_dimensionless_nonstandard_output(fitting_db):
    from duct_design.fitting.ashrae_database.bridge import coefficient_from_evaluation
    from duct_design.fitting.ashrae_database.models import AshraeEvaluation
    from duct_design.fitting.models import FittingType, ReferenceVelocity

    evaluation = AshraeEvaluation(
        fitting=fitting_db.get_fitting("TST-1"),
        inputs={"X": 5.0},
        outputs={"LossCoeff": 0.42},
        units={"LossCoeff": "dimensionless"},
        coefficient_variable=None,
        coefficient_value=None,
        pressure_loss_variable=None,
        pressure_loss_value=None,
        source_version="test-1",
    )
    coefficient = coefficient_from_evaluation(
        evaluation,
        fitting_type=FittingType.ELBOW_90_RECTANGULAR,
        reference_velocity=ReferenceVelocity.INLET,
        coefficient_variable="LossCoeff",
    )
    assert coefficient.k == pytest.approx(0.42)


def test_evaluation_rejects_unknown_input_names(fitting_db):
    with pytest.raises(AshraeEvaluationError, match="Unknown ASHRAE input"):
        fitting_db.evaluate("TST-1", {"X": 5, "Y": 5, "TYPO": 1})


def test_evaluation_rejects_missing_declared_outputs(fitting_db):
    connection = sqlite3.connect(fitting_db.path)
    connection.execute(
        "UPDATE Equation SET Equation='Other=fcn(X,Y,1)' WHERE Key='TST-1'"
    )
    connection.commit()
    connection.close()
    with pytest.raises(AshraeEvaluationError, match="did not produce required output"):
        fitting_db.evaluate("TST-1", {"X": 5, "Y": 5})


def test_evaluation_rejects_malformed_equation_rows(fitting_db):
    connection = sqlite3.connect(fitting_db.path)
    connection.execute(
        "UPDATE Equation SET Equation='this is not an assignment' WHERE Key='TST-1'"
    )
    connection.commit()
    connection.close()
    with pytest.raises(AshraeEvaluationError, match="Malformed equation"):
        fitting_db.evaluate("TST-1", {"X": 5, "Y": 5})


def test_database_exposes_sha256_and_runs_integrity_check(fitting_db):
    import hashlib

    expected = hashlib.sha256(fitting_db.path.read_bytes()).hexdigest()
    assert fitting_db.sha256 == expected
    assert fitting_db.version == "test-1"


def test_database_rejects_checksum_manifest_mismatch(fitting_db):
    from duct_design.fitting.database import AshraeFittingDatabase

    checksum = fitting_db.path.with_suffix(fitting_db.path.suffix + ".sha256")
    checksum.write_text("0" * 64 + "  ashrae_duct.sqlite\n", encoding="ascii")
    with pytest.raises(AshraeDatabaseError, match="SHA-256"):
        AshraeFittingDatabase(fitting_db.path)


def test_database_rejects_malformed_checksum_manifest(fitting_db):
    from duct_design.fitting.database import AshraeFittingDatabase

    checksum = fitting_db.path.with_suffix(fitting_db.path.suffix + ".sha256")
    checksum.write_text("not-a-sha256\n", encoding="ascii")
    with pytest.raises(AshraeDatabaseError, match="manifest is malformed"):
        AshraeFittingDatabase(fitting_db.path)
