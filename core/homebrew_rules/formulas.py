"""Safe evaluation of the arithmetic expressions stored in the rules data.

Mechanics such as ``(8 + mod(constitution)) * vitality`` are kept as text in ``mechanics.json``.
They are parsed with :mod:`ast` and only numbers, named inputs, ``+ - * / //``, unary minus and a
small set of functions are accepted. Python's ``eval`` is never used.
"""
from __future__ import annotations

import ast
import math
import operator
from typing import Callable, Mapping

_BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
}
_UNARY = {ast.USub: operator.neg, ast.UAdd: operator.pos}

BASE_FUNCTIONS: dict[str, Callable] = {
    "floor": math.floor,
    "ceil": math.ceil,
    "round": round,
    "sqrt": math.sqrt,
    "min": min,
    "max": max,
}


class FormulaError(ValueError):
    """The expression is malformed, uses a forbidden construct, or misses an input."""


class Formula:
    """A parsed expression that can be evaluated many times with different inputs."""

    def __init__(self, expression: str | int | float):
        self.expression = str(expression)
        try:
            self._tree = ast.parse(self.expression, mode="eval")
        except SyntaxError as exc:
            raise FormulaError(f"invalid expression '{self.expression}': {exc.msg}") from None
        self._check(self._tree)
        self.names = self._collect_names(self._tree)

    def __repr__(self) -> str:
        return f"Formula({self.expression!r})"

    @staticmethod
    def _collect_names(tree) -> set[str]:
        calls = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
        return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and id(n) not in calls}

    def _check(self, node) -> None:
        allowed = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name, ast.Call, ast.Load,
                   *_BINARY, *_UNARY)
        for n in ast.walk(node):
            if not isinstance(n, allowed):
                raise FormulaError(f"'{type(n).__name__}' is not allowed in '{self.expression}'")
            if isinstance(n, ast.Constant) and (isinstance(n.value, bool) or not isinstance(n.value, (int, float))):
                raise FormulaError(f"only numbers are allowed as constants in '{self.expression}'")
            if isinstance(n, ast.Call) and (not isinstance(n.func, ast.Name) or n.keywords):
                raise FormulaError(f"only plain function calls are allowed in '{self.expression}'")

    def evaluate(self, inputs: Mapping[str, float] | None = None,
                 functions: Mapping[str, Callable] | None = None) -> float:
        env = dict(inputs or {})
        funcs = {**BASE_FUNCTIONS, **(functions or {})}

        def ev(n):
            if isinstance(n, ast.Expression):
                return ev(n.body)
            if isinstance(n, ast.Constant):
                return n.value
            if isinstance(n, ast.Name):
                if n.id not in env:
                    raise FormulaError(f"missing input '{n.id}' for '{self.expression}'")
                return env[n.id]
            if isinstance(n, ast.BinOp):
                return _BINARY[type(n.op)](ev(n.left), ev(n.right))
            if isinstance(n, ast.UnaryOp):
                return _UNARY[type(n.op)](ev(n.operand))
            if isinstance(n, ast.Call):
                if n.func.id not in funcs:
                    raise FormulaError(f"unknown function '{n.func.id}' in '{self.expression}'")
                return funcs[n.func.id](*[ev(a) for a in n.args])
            raise FormulaError(f"cannot evaluate '{self.expression}'")  # pragma: no cover

        return as_int(ev(self._tree))


def as_int(value):
    """Turns whole-number floats back into ``int`` (``/`` always produces floats)."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value
