import ast

import pytest

from duct_design.fitting.ashrae_database.expression import _ExpressionEvaluator
from duct_design.fitting.ashrae_database.models import AshraeEvaluationError


class _TableSpy:
    def _table_value(self, *_args, **_kwargs):
        return 0.25


@pytest.mark.parametrize(
    "expression",
    (
        "fcn(X,1.5)",
        "fcn(X,Y,1.5)",
        "fcn(X,Y,Y,1.5)",
        "fcn(X,0)",
        "fcn(X,-1)",
    ),
)
def test_fcn_rejects_non_integer_or_non_positive_table_selector(expression):
    evaluator = _ExpressionEvaluator(
        variables={"X": 5.0, "Y": 5.0},
        database=_TableSpy(),
        fitting_key="TST-1",
        imperial=True,
    )
    with pytest.raises(AshraeEvaluationError, match="table segment.*positive integer"):
        evaluator.visit(ast.parse(expression, mode="eval").body)
