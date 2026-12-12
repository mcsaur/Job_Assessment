"""Eval comparison rules. Implements 04-evals 'Comparison rules'.

Interpretations (documented in README):
- `column:` is a case-insensitive regex matched against result column names, because the agent
  chooses its own aliases (e.g. E7 may return `exposed_usd` or `total_amount_usd`).
- `accept_percent: true` passes if the value matches expected or expected x 100 (E4/E5).
"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

Result = tuple[list[str], list[tuple]]


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float, Decimal)) and not isinstance(v, bool)


def _pick_column(columns: list[str], pattern: str | None) -> int | None:
    if pattern is None:
        return None
    rx = re.compile(pattern, re.IGNORECASE)
    for i, c in enumerate(columns):
        if rx.search(c) or rx.fullmatch(c):
            return i
    return None


def number_close(actual: float, expected: float) -> bool:
    """abs(actual - expected) <= max(1.00, 0.5% x |expected|)."""
    return abs(actual - expected) <= max(1.00, 0.005 * abs(expected))


def extract_number(result: Result, column: str | None) -> float | None:
    cols, rows = result
    if not rows:
        return None
    idx = _pick_column(cols, column)
    if column is not None:
        if idx is None or not _is_num(rows[0][idx]):
            return None
        return float(rows[0][idx])
    for v in rows[0]:
        if _is_num(v):
            return float(v)
    return None


def compare(case: dict, sql_null: bool, result: Result | None) -> tuple[bool, str]:
    """Return (passed, actual-as-text) for one case."""
    kind, expected = case["type"], case.get("expected")
    if kind == "cannot_answer":
        return sql_null, "sql: null" if sql_null else "wrote SQL"
    if sql_null or result is None:
        return False, "no SQL"
    cols, rows = result
    if kind == "number":
        actual = extract_number(result, case.get("column"))
        if actual is None:
            return False, f"no numeric value (cols={cols})"
        ok = number_close(actual, float(expected))
        if not ok and case.get("accept_percent"):
            ok = number_close(actual, float(expected) * 100)
        return ok, f"{actual:,.4f}" if abs(actual) < 10 else f"{actual:,.2f}"
    if kind == "label":
        idx = _pick_column(cols, case["column"])
        if idx is None or not rows:
            return False, f"no '{case['column']}' column (cols={cols})"
        actual = str(rows[0][idx])
        return actual.lower() == str(expected).lower(), actual
    if kind == "ranking":
        idx = _pick_column(cols, case["column"])
        n = case.get("n", len(expected))
        if idx is None:
            return False, f"no '{case['column']}' column (cols={cols})"
        actual = [str(r[idx]) for r in rows[:n]]
        return actual == list(expected)[:n], ",".join(actual)
    raise ValueError(f"Unknown case type {kind!r}")


def status(passed: bool, expected_fail: bool) -> str:
    if expected_fail:
        return "XPASS" if passed else "XFAIL"
    return "PASS" if passed else "FAIL"
