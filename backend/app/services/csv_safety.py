"""Helpers to neutralize spreadsheet formula injection in exported CSV cells."""

from typing import Any

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_csv_cell(value: Any) -> Any:
    """Prefix potentially executable spreadsheet formula strings with a leading apostrophe.

    Numeric types (int/float/bool) and None are returned unchanged so spreadsheets
    continue to treat numbers as numbers.
    """
    if value is None or isinstance(value, (int, float, bool)):
        return value
    s = str(value)
    if not s:
        return s
    stripped = s.lstrip()
    if s[0] in _FORMULA_PREFIXES or (stripped and stripped[0] in _FORMULA_PREFIXES):
        return f"'{s}"
    return s
