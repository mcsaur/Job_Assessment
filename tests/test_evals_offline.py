"""Offline checks for the eval layer (spec 04): comparison rules, and that the independent
pandas reference agrees with the SQL views (catches view bugs without an API key)."""
from __future__ import annotations

from decimal import Decimal

import pytest
import yaml

from evals.compare import compare, number_close, status
from evals.reference import CASES_PATH, compute


@pytest.fixture(scope="module")
def ref(invoices):
    return compute(invoices)


def test_cases_yaml_matches_reference(ref):
    """reference.py --check, as a test: committed golden values have not drifted."""
    for case in yaml.safe_load(CASES_PATH.read_text())["cases"]:
        if case["id"] in ref:
            exp, now = case["expected"], ref[case["id"]]
            if isinstance(now, float):
                assert abs(exp - now) < 0.005, case["id"]
            else:
                assert exp == now, case["id"]


def test_reference_agrees_with_views(ref, con):
    q = lambda sql: con.execute(sql).fetchall()  # noqa: E731
    assert float(q("SELECT SUM(amount_usd) FROM revenue_events WHERE year(invoice_date)=2024")[0][0]) == pytest.approx(ref["E1"], abs=0.01)
    assert q("SELECT region FROM accounts WHERE is_active GROUP BY 1 ORDER BY AVG(mrr_usd) DESC LIMIT 1")[0][0] == ref["E2"]
    assert float(q("SELECT -SUM(amount_usd) FROM invoices WHERE status='refunded' AND NOT is_future_dated")[0][0]) == pytest.approx(ref["E3"], abs=0.01)
    churn = dict(q("SELECT plan, AVG(CAST(churned AS INT)) FROM accounts GROUP BY 1"))
    assert churn["enterprise"] == pytest.approx(ref["E4"], abs=1e-6)
    assert churn["starter"] == pytest.approx(ref["E5"], abs=1e-6)
    top = [r[0] for r in q("SELECT account_id FROM accounts ORDER BY net_revenue_usd DESC, account_id LIMIT 5")]
    assert top == ref["E6"]
    assert float(q("SELECT SUM(amount_usd) FROM invoices WHERE status IN ('pending','failed') AND NOT is_future_dated")[0][0]) == pytest.approx(ref["E7"], abs=0.01)
    assert q("SELECT SUM(mrr_usd) FROM accounts WHERE is_active")[0][0] == pytest.approx(ref["_M7_current_mrr"], abs=0.01)


def test_number_tolerance():
    assert number_close(1000.9, 1000)          # within $1
    assert number_close(100_400, 100_000)      # within 0.5%
    assert not number_close(100_600, 100_000)


def test_compare_rules():
    num = {"type": "number", "expected": 0.2192, "accept_percent": True}
    assert compare(num, False, (["rate"], [(Decimal("21.92"),)]))[0]
    assert compare(num, False, (["rate"], [(0.2192,)]))[0]
    e7 = {"type": "number", "expected": 26181060.98, "column": "exposed|amount|usd|dollar"}
    assert compare(e7, False, (["invoice_count", "exposed_usd"], [(875, 26181060.98)]))[0]
    assert not compare(e7, False, (["invoice_count"], [(875,)]))[0]
    lab = {"type": "label", "column": "region", "expected": "APAC"}
    assert compare(lab, False, (["region", "avg"], [("apac", 1.0)]))[0]
    rk = {"type": "ranking", "column": "account_id", "n": 2, "expected": ["A", "B"]}
    assert compare(rk, False, (["account_id"], [("A",), ("B",), ("C",)]))[0]
    assert not compare(rk, False, (["account_id"], [("B",), ("A",)]))[0]
    ca = {"type": "cannot_answer"}
    assert compare(ca, True, None)[0] and not compare(ca, False, (["x"], [(1,)]))[0]


def test_status_labels():
    assert status(True, False) == "PASS" and status(False, False) == "FAIL"
    assert status(False, True) == "XFAIL" and status(True, True) == "XPASS"
