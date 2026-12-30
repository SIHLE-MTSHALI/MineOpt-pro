"""Safe AST arithmetic evaluator for derived multi-commodity quality formulas.

Supports ratios and indices such as LSF, SiM, AM, Cr:Fe, Mn:Fe, A/S, and MER
without ``eval()`` or arbitrary code execution.

Security & safety guarantees:
- Allows strictly numeric constants, variable names, unary ``+``/``-``,
  binary ``+``/``-``/``*``/``/``/``**``, and ``min``, ``max``, ``abs``,
  ``sqrt``, ``round`` calls with positional arguments.
- Rejects attribute access, subscripting, imports, lambdas, comprehensions,
  comparisons, string/bytes literals, keyword arguments, and unknown calls
  with ``ValueError``.
- Caps exponent magnitude at ``|exp| <= 12`` to prevent CPU/memory DoS.
- Returns ``None`` cleanly on division by zero, negative ``sqrt``, overflow,
  non-finite intermediate/final values, or missing required variables during
  evaluation.
"""

from __future__ import annotations

import ast
from collections import deque
import math
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple


MAX_FORMULA_LENGTH = 512
MAX_AST_NODES = 128
MAX_EXPONENT_ABS = 12.0

_ALLOWED_FUNCS = {"min", "max", "abs", "sqrt", "round"}


def _check_finite_number(val: object) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError("Formula constants and variables must be real numbers")
    fv = float(val)
    if not math.isfinite(fv):
        raise ValueError("Formula value must be finite")
    return fv


def _validate_ast(node: ast.AST) -> Tuple[int, Set[str]]:
    """Validate AST recursively, returning ``(node_count, referenced_variables)``."""
    count = 1
    refs: Set[str] = set()

    if isinstance(node, ast.Expression):
        sub_c, sub_r = _validate_ast(node.body)
        return count + sub_c, sub_r

    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ValueError(f"Unsupported literal in formula: {node.value!r}")
        if not math.isfinite(float(node.value)):
            raise ValueError("Non-finite literal in formula")
        return count, refs

    if isinstance(node, ast.Name):
        if node.id.startswith("_"):
            raise ValueError(f"Disallowed identifier '{node.id}' in formula")
        refs.add(node.id)
        return count, refs

    if isinstance(node, ast.UnaryOp):
        if not isinstance(node.op, (ast.UAdd, ast.USub)):
            raise ValueError(f"Unsupported unary operator: {type(node.op).__name__}")
        sub_c, sub_r = _validate_ast(node.operand)
        return count + sub_c, sub_r

    if isinstance(node, ast.BinOp):
        if not isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)):
            raise ValueError(f"Unsupported operator: {type(node.op).__name__}")
        lc, lr = _validate_ast(node.left)
        rc, rr = _validate_ast(node.right)
        if isinstance(node.op, ast.Pow) and isinstance(node.right, ast.Constant):
            exp_val = float(node.right.value)
            if abs(exp_val) > MAX_EXPONENT_ABS:
                raise ValueError(
                    f"Exponent {exp_val} exceeds safe limit |exp| <= {int(MAX_EXPONENT_ABS)}"
                )
        return count + lc + rc, lr | rr

    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _ALLOWED_FUNCS:
            raise ValueError(
                f"Disallowed function call in formula; allowed: {sorted(_ALLOWED_FUNCS)}"
            )
        if node.keywords:
            raise ValueError("Keyword arguments are not allowed in formulas")
        fn = node.func.id
        n_args = len(node.args)
        if fn in {"abs", "sqrt"} and n_args != 1:
            raise ValueError(f"{fn}() expects exactly 1 argument")
        if fn == "round" and n_args not in (1, 2):
            raise ValueError("round() expects 1 or 2 arguments")
        if fn in {"min", "max"} and n_args < 2:
            raise ValueError(f"{fn}() expects at least 2 arguments")
        for arg in node.args:
            ac, ar = _validate_ast(arg)
            count += ac
            refs |= ar
        return count, refs

    raise ValueError(f"Disallowed syntax in formula: {type(node).__name__}")


def parse_formula(expression: str) -> Tuple[ast.Expression, Set[str]]:
    """Parse and statically validate a formula expression.

    Raises ``ValueError`` if empty, too complex, or contains disallowed syntax.
    """
    if not isinstance(expression, str):
        raise ValueError("Formula expression must be a string")
    expr = expression.strip()
    if not expr:
        raise ValueError("Formula expression cannot be empty")
    if len(expr) > MAX_FORMULA_LENGTH:
        raise ValueError(f"Formula expression exceeds maximum length ({MAX_FORMULA_LENGTH})")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Invalid formula syntax: {exc.msg}") from exc
    node_count, refs = _validate_ast(tree)
    if node_count > MAX_AST_NODES:
        raise ValueError(f"Formula expression exceeds complexity limit ({MAX_AST_NODES} nodes)")
    return tree, refs


def extract_variables(expression: str) -> Set[str]:
    """Return all variable names referenced by a valid formula expression."""
    _tree, refs = parse_formula(expression)
    return refs


def validate_formula(
    expression: str,
    available_fields: Optional[Iterable[str]] = None,
) -> Dict[str, object]:
    """Validate formula syntax and (optionally) verify all referenced fields exist."""
    _tree, refs = parse_formula(expression)
    missing: List[str] = []
    if available_fields is not None:
        avail_lower = {str(f).strip().lower() for f in available_fields if f}
        missing = sorted(v for v in refs if v.lower() not in avail_lower)
        if missing:
            raise ValueError(f"Formula references unknown quality field(s): {', '.join(missing)}")
    return {"valid": True, "variables": sorted(refs), "missing": missing}


def _eval_node(node: ast.AST, env: Mapping[str, float]) -> Optional[float]:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, env)

    if isinstance(node, ast.Constant):
        return _check_finite_number(node.value)

    if isinstance(node, ast.Name):
        key_exact = node.id
        if key_exact in env:
            val = env[key_exact]
        else:
            key_lower = key_exact.lower()
            if key_lower in env:
                val = env[key_lower]
            else:
                return None
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return None
        fv = float(val)
        return fv if math.isfinite(fv) else None

    if isinstance(node, ast.UnaryOp):
        v = _eval_node(node.operand, env)
        if v is None:
            return None
        return v if isinstance(node.op, ast.UAdd) else -v

    if isinstance(node, ast.BinOp):
        lv = _eval_node(node.left, env)
        rv = _eval_node(node.right, env)
        if lv is None or rv is None:
            return None
        try:
            if isinstance(node.op, ast.Add):
                out = lv + rv
            elif isinstance(node.op, ast.Sub):
                out = lv - rv
            elif isinstance(node.op, ast.Mult):
                out = lv * rv
            elif isinstance(node.op, ast.Div):
                if abs(rv) <= 1e-15:
                    return None
                out = lv / rv
            elif isinstance(node.op, ast.Pow):
                if abs(rv) > MAX_EXPONENT_ABS:
                    return None
                if lv < 0.0 and abs(rv - round(rv)) > 1e-12:
                    return None
                if lv == 0.0 and rv < 0.0:
                    return None
                out = lv ** rv
            else:
                return None
        except (ZeroDivisionError, OverflowError, ValueError):
            return None
        return float(out) if isinstance(out, (int, float)) and math.isfinite(float(out)) else None

    if isinstance(node, ast.Call):
        fn = node.func.id  # type: ignore[union-attr]
        args: List[Optional[float]] = [_eval_node(a, env) for a in node.args]
        if any(a is None for a in args):
            return None
        fargs = [float(a) for a in args if a is not None]
        try:
            if fn == "abs":
                out = abs(fargs[0])
            elif fn == "sqrt":
                if fargs[0] < 0.0:
                    return None
                out = math.sqrt(fargs[0])
            elif fn == "min":
                out = min(fargs)
            elif fn == "max":
                out = max(fargs)
            elif fn == "round":
                if len(fargs) == 2:
                    nd = int(round(fargs[1]))
                    if abs(nd) > 12:
                        return None
                    out = round(fargs[0], nd)
                else:
                    out = round(fargs[0])
            else:
                return None
        except (ValueError, OverflowError):
            return None
        return float(out) if math.isfinite(float(out)) else None

    return None


def evaluate_formula(
    expression: str,
    values: Mapping[str, object],
) -> Optional[float]:
    """Safely evaluate ``expression`` against ``values``.

    Unsafe syntax raises ``ValueError``. Missing operands, division by zero,
    negative ``sqrt``, and overflow return ``None``.
    """
    tree, _refs = parse_formula(expression)
    env: Dict[str, float] = {}
    for k, v in (values or {}).items():
        if v is None or isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        fv = float(v)
        if not math.isfinite(fv):
            continue
        sk = str(k)
        env[sk] = fv
        env.setdefault(sk.lower(), fv)
    return _eval_node(tree, env)


def topological_sort_derived_fields(
    derived_fields: Sequence[Tuple[str, str]],
) -> List[Tuple[str, str, Set[str]]]:
    """Topologically sort ``(field_name, formula_expression)`` pairs.

    Raises ``ValueError`` if any formula is invalid or if derived fields form
    a dependency cycle (including self-reference).
    """
    name_map: Dict[str, str] = {}
    expr_map: Dict[str, str] = {}
    deps_map: Dict[str, Set[str]] = {}

    for raw_name, expr in derived_fields:
        name = str(raw_name).strip()
        lower = name.lower()
        name_map[lower] = name
        expr_map[lower] = expr
        refs = extract_variables(expr)
        deps_map[lower] = {r.lower() for r in refs}

    derived_keys = set(name_map.keys())
    in_degree: Dict[str, int] = {k: 0 for k in derived_keys}
    dependents: Dict[str, List[str]] = {k: [] for k in derived_keys}

    for k, refs in deps_map.items():
        if k in refs:
            raise ValueError(f"Circular dependency detected: derived field '{name_map[k]}' references itself")
        internal = refs & derived_keys
        in_degree[k] = len(internal)
        for dep in internal:
            dependents[dep].append(k)

    queue = deque(sorted(k for k, deg in in_degree.items() if deg == 0))
    ordered: List[Tuple[str, str, Set[str]]] = []
    while queue:
        cur = queue.popleft()
        ordered.append((name_map[cur], expr_map[cur], deps_map[cur]))
        for nxt in dependents[cur]:
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                queue.append(nxt)

    if len(ordered) != len(derived_keys):
        cycle_nodes = sorted(name_map[k] for k in derived_keys if in_degree[k] > 0)
        raise ValueError(
            f"Circular dependency detected among derived quality fields: {', '.join(cycle_nodes)}"
        )
    return ordered
