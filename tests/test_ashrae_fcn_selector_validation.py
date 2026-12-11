import sqlite3

import pytest

from duct_design.fitting.database import AshraeEvaluationError, AshraeFittingDatabase

from tests.test_ashrae_fitting_database import make_database


@pytest.mark.parametrize(
    "expression",
    (
        "Co=fcn(X,1.5)",
        "Co=fcn(X,Y,1.5)",
        "Co=fcn(X,Y,Y,1.5)",
        "Co=fcn(X,0)",
        "Co=fcn(X,-1)",
    ),
)
def test_fcn_rejects_non_integer_or_non_positive_table_selector(tmp_path, expression):
    path = tmp_path / "ashrae_duct.sqlite"
    make_database(path)
    with AshraeFittingDatabase(path) as database:
        connection = sqlite3.connect(path)
        connection.execute(
            "UPDATE Equation SET Equation=? WHERE Key='TST-1'", (expression,)
        )
        connection.commit()
        connection.close()
        with pytest.raises(AshraeEvaluationError, match="table segment.*positive integer"):
            database.evaluate("TST-1", {"X": 5, "Y": 5})
