""""Safe AST evaluator for the documented ASHRAE equation language."""
from __future__ import annotations
import ast
import math
from typing import Any, Mapping
from .models import AshraeEvaluationError


def _table_segment(value: float) -> int:
    """Validate the 1-based ASHRAE FCN table selector without truncation."""
    if not math.isfinite(value) or value < 1 or not value.is_integer():
        raise AshraeEvaluationError(
            "fcn() table segment must be a finite positive integer (1-based)"
        )
    return int(value)


class _ExpressionEvaluator:
    def __init__(self, *, variables: Mapping[str, float], database: Any,
                 fitting_key: str, imperial: bool):
        self.variables = variables
        self.database = database
        self.fitting_key = fitting_key
        self.imperial = imperial

    def visit(self, node: ast.AST) -> float:
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id not in self.variables:
                raise AshraeEvaluationError(f"Unknown equation variable {node.id} in {self.fitting_key}")
            return float(self.variables[node.id])
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            return _BINARY[type(node.op)](self.visit(node.left), self.visit(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
            return _UNARY[type(node.op)](self.visit(node.operand))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            name = node.func.id.upper()
            if name in {"IFLE0", "IFLT0"}:
                if len(node.args) != 3:
                    raise AshraeEvaluationError(f"{name}() requires three arguments")
                condition = self.visit(node.args[0])
                choose_first = condition <= 0 if name == "IFLE0" else condition < 0
                return self.visit(node.args[1] if choose_first else node.args[2])
            if name == "IFIP":
                if len(node.args) != 2:
                    raise AshraeEvaluationError("IFIP() requires two arguments")
                return self.visit(node.args[0] if self.imperial else node.args[1])
            args = [self.visit(arg) for arg in node.args]
            return self._call(name, args)
        raise AshraeEvaluationError(
            f"Unsupported expression syntax in {self.fitting_key}: {ast.dump(node, include_attributes=False)}"
        )

    def _call(self, name: str, args: list[float]) -> float:
        if name == "FCN":
            if len(args) == 2:
                return self.database._table_value(
                    self.fitting_key, _table_segment(args[1]), args[0], None,
                    imperial=self.imperial,
                )
            if len(args) == 3:
                return self.database._table_value(
                    self.fitting_key, _table_segment(args[2]), args[0], args[1],
                    imperial=self.imperial,
                )
            if len(args) == 4:
                return self.database._table_value(
                    self.fitting_key, _table_segment(args[3]), args[0], args[2], args[1],
                    imperial=self.imperial,
                )
            raise AshraeEvaluationError("fcn() requires 2, 3, or 4 arguments")
        if name in {"ABS", "SQR", "SQRT", "ATN", "TAN", "MAX", "MIN"}:
            if name in {"ABS", "SQR", "SQRT", "ATN", "TAN"} and len(args) != 1:
                raise AshraeEvaluationError(f"{name}() requires one argument")
            if name == "ABS":
                return abs(args[0])
            if name in {"SQR", "SQRT"}:
                return math.sqrt(args[0])
            if name == "ATN":
                return math.atan(args[0])
            if name == "TAN":
                return math.tan(args[0])
            if name == "MAX":
                return max(args)
            if name == "MIN":
                return min(args)
        if name == "FRICTION":
            if len(args) != 3:
                raise AshraeEvaluationError("FRICTION() requires roughness, diameter, Reynolds number")
            roughness, diameter, reynolds = args
            if diameter <= 0 or reynolds <= 0 or roughness < 0:
                raise AshraeEvaluationError("FRICTION() received invalid hydraulic inputs")
            relative_roughness = roughness / diameter
            factor = 0.02
            for _ in range(100):
                denominator = -2.0 * math.log10(relative_roughness / 3.7 + 2.51 / (reynolds * math.sqrt(factor)))
                next_factor = 1.0 / (denominator * denominator)
                if abs(next_factor - factor) <= 1e-12:
                    return next_factor
                factor = next_factor
            raise AshraeEvaluationError("Colebrook-White iteration did not converge")
        raise AshraeEvaluationError(f"Unsupported ASHRAE function: {name}")


_BINARY = {
    ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b,
    ast.Pow: lambda a, b: a ** b, ast.BitXor: lambda a, b: a ** b, ast.Mod: lambda a, b: a % b,
}
_UNARY = {ast.UAdd: lambda a: a, ast.USub: lambda a: -a}
