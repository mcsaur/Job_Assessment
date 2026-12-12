"""Duplicate handling. Implements 01-cleaned-schema §4 and 00-assumptions A4."""
from __future__ import annotations

import logging

import pandas as pd

from app.pipeline.load import RAW_COLUMNS

log = logging.getLogger(__name__)

# 01 §4.2: higher rank wins. A refund implies prior payment, so it is the latest state.
STATUS_RANK: dict[str, int] = {"refunded": 5, "paid": 4, "void": 3, "failed": 2, "pending": 1}

AUDIT_COLUMNS = ["invoice_id", "source_rows", "statuses_seen", "status_kept", "conflict"]


def drop_exact_duplicates(raw: pd.DataFrame) -> pd.DataFrame:
    """Drop rows where all 19 raw columns are equal. Implements 01 §4.1.

    Runs on the raw frame (before normalization) because the rule is defined on raw columns."""
    out = raw.drop_duplicates(subset=RAW_COLUMNS, keep="first").reset_index(drop=True)
    log.info("Exact dedup: %d -> %d rows (%d dropped)", len(raw), len(out), len(raw) - len(out))
    return out


def resolve_near_duplicates(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Collapse remaining duplicate invoice_ids by status precedence. Implements 01 §4.2-4.4.

    Expects normalized `status`. Returns (deduped invoices with `dedup_conflict`, dedup_audit)."""
    unknown = set(df["status"].unique()) - set(STATUS_RANK)
    if unknown:
        raise ValueError(f"No dedup rank for statuses {sorted(unknown)}")

    work = df.assign(_rank=df["status"].map(STATUS_RANK), _pos=range(len(df)))
    sizes = work.groupby("invoice_id")["invoice_id"].transform("size")
    dupes = work[sizes > 1]

    audit_rows = []
    for inv, grp in dupes.groupby("invoice_id", sort=True):
        seen = sorted(set(grp["status"]), key=lambda s: -STATUS_RANK[s])
        kept = grp.sort_values(["_rank", "_pos"], ascending=[False, True]).iloc[0]["status"]
        audit_rows.append({
            "invoice_id": inv,
            "source_rows": len(grp),
            "statuses_seen": ",".join(seen),
            "status_kept": kept,
            "conflict": len(seen) > 1,
        })
    audit = pd.DataFrame(audit_rows, columns=AUDIT_COLUMNS)

    kept = (work.sort_values(["_rank", "_pos"], ascending=[False, True])
                .drop_duplicates("invoice_id", keep="first")
                .sort_values("_pos")
                .drop(columns=["_rank", "_pos"])
                .reset_index(drop=True))
    conflict_ids = set(audit.loc[audit["conflict"], "invoice_id"])
    kept["dedup_conflict"] = kept["invoice_id"].isin(conflict_ids)

    if not kept["invoice_id"].is_unique:
        raise AssertionError("invoice_id not unique after dedup")
    log.info("Near-dup resolution: %d -> %d rows; %d invoices collapsed, %d conflicts",
             len(df), len(kept), len(audit), int(audit["conflict"].sum()))
    return kept, audit
