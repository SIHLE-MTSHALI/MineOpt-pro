"""Shared strict Pydantic v2 base models rejecting non-finite numbers (NaN / Inf / -Inf)."""

from __future__ import annotations

from decimal import Decimal
import math
import numbers
from typing import Any, Optional, Set

from pydantic import BaseModel, ConfigDict, model_validator

_MAX_RECURSION_DEPTH = 64


def _assert_finite_recursive(
    value: Any,
    path: str = "$",
    _seen: Optional[Set[int]] = None,
    _depth: int = 0,
) -> None:
    """Recursively reject NaN, +Inf, -Inf, Decimal non-finites, and cyclic payloads."""
    if _depth > _MAX_RECURSION_DEPTH:
        raise ValueError(f"Payload nesting depth exceeded {_MAX_RECURSION_DEPTH} at '{path}'")
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"Non-finite Decimal value at '{path}' is not allowed")
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite floating-point value at '{path}' is not allowed")
        return
    if isinstance(value, numbers.Real) and not isinstance(value, int):
        try:
            fval = float(value)
        except (OverflowError, TypeError, ValueError) as exc:
            raise ValueError(f"Non-finite numeric value at '{path}' is not allowed") from exc
        if not math.isfinite(fval):
            raise ValueError(f"Non-finite floating-point value at '{path}' is not allowed")
        return
    if isinstance(value, (dict, list, tuple, set, frozenset)):
        seen = _seen if _seen is not None else set()
        oid = id(value)
        if oid in seen:
            raise ValueError(f"Cyclic payload detected at '{path}'")
        seen.add(oid)
        try:
            if isinstance(value, dict):
                for k, v in value.items():
                    _assert_finite_recursive(k, f"{path}.<key>", seen, _depth + 1)
                    _assert_finite_recursive(v, f"{path}.{k}", seen, _depth + 1)
            else:
                for i, item in enumerate(value):
                    _assert_finite_recursive(item, f"{path}[{i}]", seen, _depth + 1)
        finally:
            seen.discard(oid)


class FiniteBaseModel(BaseModel):
    """BaseModel that enforces `allow_inf_nan=False` on typed fields AND nested Any payloads."""

    model_config = ConfigDict(allow_inf_nan=False)

    @model_validator(mode="before")
    @classmethod
    def _reject_non_finite_values(cls, data: Any) -> Any:
        _assert_finite_recursive(data)
        return data
