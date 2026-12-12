"""Independent pandas computation of golden answers. Implements 04-evals 'Golden answers'.

Computes each metric from the cleaned `invoices` frame, following spec 02 directly, without
the SQL views and without the LLM, so it catches view bugs as well as agent mistakes.

    python -m evals.reference            # print golden values
    python -m evals.reference --check    # recompute and compare with cases.yaml (exit 1 on drift)
    python -m evals.reference --write    # write golden values into cases.yaml
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd
import yaml

from app.config import get_settings
from app.pipeline.model import build_frames

CASES_PATH = Path(__file__).resolve().parent / "cases.yaml"


def accounts_frame(inv: pd.DataFrame) -> pd.DataFrame:
    """Spec 02 `accounts`, in pandas: latest non-future invoice per account_id."""
    base = inv[~inv["is_future_dated"]].copy()
    base["_n"] = base["invoice_id"].str[4:].astype(int)
    base = base.sort_values(["invoice_date", "_n"])
    latest = base.groupby("account_id").tail(1).set_index("account_id")
    rev = inv[inv["is_revenue"]].groupby("account_id")["amount_usd"].sum().map(float)
    csat = base.dropna(subset=["csat_score"]).groupby("account_id").tail(1).set_index("account_id")["csat_score"]
    acc = pd.DataFrame({
        "region": latest["region"],
        "plan": latest["plan"],
        "churned": latest["churned"].astype(bool),
        "mrr_usd": latest["mrr_usd"].where(~latest["churned"].astype(bool), 0.0),
        "net_revenue_usd": rev.reindex(latest.index).fillna(0.0),
        "latest_csat": csat.reindex(latest.index),
    })
    acc["is_active"] = ~acc["churned"]
    return acc


def compute(inv: pd.DataFrame) -> dict[str, object]:
    """Golden values keyed by eval case ID (spec 04 'Cases'; metric IDs from spec 02)."""
    usd = inv["amount_usd"].map(float)
    not_future = ~inv["is_future_dated"]
    acc = accounts_frame(inv)

    # M1: net recognized revenue 2024
    in_2024 = inv["invoice_date"].map(lambda d: d.year == 2024)
    m1 = usd[inv["is_revenue"] & in_2024].sum()
    # M2: region with highest avg MRR per active account
    m2 = acc[acc["is_active"]].groupby("region")["mrr_usd"].mean().sort_values(ascending=False)
    # M3: refunds given back (positive)
    m3 = -usd[(inv["status"] == "refunded") & not_future].sum()
    # M4: churn rate by plan
    m4 = acc.groupby("plan")["churned"].mean()
    # M5: top 5 accounts by net revenue (tie-break account_id for determinism)
    top5 = (acc.reset_index().sort_values(["net_revenue_usd", "account_id"], ascending=[False, True])
               .head(5)["account_id"].tolist())
    # M6: pending/failed exposure
    stuck = inv["status"].isin(["pending", "failed"]) & not_future

    return {
        "E1": round(float(m1), 2),
        "E2": str(m2.index[0]),
        "E3": round(float(m3), 2),
        "E4": round(float(m4["enterprise"]), 6),
        "E5": round(float(m4["starter"]), 6),
        "E6": [str(a) for a in top5],
        "E7": round(float(usd[stuck].sum()), 2),
        # supporting values (not compared directly; shown for reviewers)
        "_E7_count": int(stuck.sum()),
        "_M7_current_mrr": round(float(acc.loc[acc["is_active"], "mrr_usd"].sum()), 2),
    }


def golden() -> dict[str, object]:
    invoices, _ = build_frames(get_settings())
    return compute(invoices)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m evals.reference")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--check", action="store_true")
    g.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    values = golden()
    doc = yaml.safe_load(CASES_PATH.read_text(encoding="utf-8"))

    if args.write:
        for case in doc["cases"]:
            if case["id"] in values:
                case["expected"] = values[case["id"]]
        CASES_PATH.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
        print(f"Wrote golden values to {CASES_PATH}")
        return 0

    drift = 0
    for case in doc["cases"]:
        if case["id"] not in values:
            continue
        stored, now = case.get("expected"), values[case["id"]]
        if isinstance(now, float) and stored is not None:
            same = abs(float(stored) - now) < 0.005
        else:
            same = stored == now
        drift += not same
        print(f"{case['id']}: stored={stored!r} recomputed={now!r} {'OK' if same else 'DRIFT'}")
    for k, v in values.items():
        if k.startswith("_"):
            print(f"{k}: {v!r}")
    if args.check and drift:
        print(f"{drift} case(s) drifted.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
