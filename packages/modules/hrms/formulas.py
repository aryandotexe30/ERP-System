from __future__ import annotations

import ast
from decimal import Decimal, DivisionByZero, InvalidOperation
from typing import Any, Callable, Dict, Iterable, Set

"""Salary formulas such as "BASIC * 0.4" or "500 if LOP_DAYS == 0 else 0". Only arithmetic is allowed, never Python code."""

_BINARY: Dict[type, Callable[[Any, Any], Any]] = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
}
_COMPARE: Dict[type, Callable[[Any, Any], bool]] = {
    ast.Lt: lambda a, b: a < b,
    ast.LtE: lambda a, b: a <= b,
    ast.Gt: lambda a, b: a > b,
    ast.GtE: lambda a, b: a >= b,
    ast.Eq: lambda a, b: a == b,
    ast.NotEq: lambda a, b: a != b,
}
_FUNCTIONS: Dict[str, Callable[..., Any]] = {
    "min": min,
    "max": max,
    "round": lambda v: v.quantize(Decimal(1), rounding="ROUND_HALF_UP"),
}
MAX_LENGTH = 300


def _parse(formula: str) -> ast.AST:
    text = str(formula or "").strip()
    if not text or len(text) > MAX_LENGTH:
        raise ValueError(f"A formula must have 1 to {MAX_LENGTH} characters")
    try:
        return ast.parse(text, mode="eval").body
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise ValueError(f"This formula cannot be read: {text}") from None


def _eval(node: ast.AST, names: Dict[str, Decimal]) -> Any:
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return Decimal(str(node.value))
    if isinstance(node, ast.Name):
        if node.id not in names:
            raise ValueError(f"The formula uses {node.id}, which is not available here. Available: {', '.join(sorted(names))}")
        return names[node.id]
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        return _BINARY[type(node.op)](_eval(node.left, names), _eval(node.right, names))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_eval(node.operand, names)
    if isinstance(node, ast.IfExp):
        return _eval(node.body if _eval(node.test, names) else node.orelse, names)
    if isinstance(node, ast.BoolOp):
        results = (bool(_eval(v, names)) for v in node.values)
        return all(results) if isinstance(node.op, ast.And) else any(results)
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _COMPARE:
        return _COMPARE[type(node.ops[0])](_eval(node.left, names), _eval(node.comparators[0], names))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCTIONS and node.args and not node.keywords:
        args = [_eval(a, names) for a in node.args]
        if node.func.id == "round" and len(args) != 1:
            raise ValueError("round() takes one value")
        return _FUNCTIONS[node.func.id](*args) if len(args) > 1 or node.func.id == "round" else args[0]
    raise ValueError("Formulas may use + - * /, comparisons, if/else, min(), max() and round() only")


def evaluate(formula: str, names: Dict[str, Decimal]) -> Decimal:
    try:
        result = _eval(_parse(formula), names)
    except (DivisionByZero, InvalidOperation):
        raise ValueError(f"The formula cannot be worked out: {formula}") from None
    if not isinstance(result, Decimal) or not result.is_finite():
        raise ValueError(f"The formula must give an amount: {formula}")
    return result


def check(formula: str, known: Iterable[str]) -> None:
    """Refuse a formula with a mistake in any branch, before it is saved."""
    tree = _parse(formula)
    known_names: Set[str] = set(known)
    functions = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and id(node) not in functions and node.id not in known_names:
            raise ValueError(f"The formula uses {node.id}, which is not available here. Available: {', '.join(sorted(known_names))}")
    evaluate(formula, {name: Decimal(1) for name in known_names})
