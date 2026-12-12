"""Load the raw invoice CSV. Implements 01-cleaned-schema §1."""
from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

log = logging.getLogger(__name__)

RAW_COLUMNS: list[str] = [
    "invoice_id", "account_id", "account_name", "contact_email", "region", "industry",
    "plan", "billing_cycle", "seats", "currency", "amount", "discount_pct", "status",
    "payment_method", "signup_date", "invoice_date", "churned", "csat_score", "support_tickets",
]


def load_raw(path: Path) -> pd.DataFrame:
    """Read the CSV as strings with NA parsing OFF (region 'NA' = North America), strip cells,
    then turn blanks into nulls explicitly. Raises if the column set is not exactly RAW_COLUMNS.
    Implements 01 §1."""
    df = pd.read_csv(path, dtype=str, keep_default_na=False, na_filter=False)
    if list(df.columns) != RAW_COLUMNS:
        missing = set(RAW_COLUMNS) - set(df.columns)
        extra = set(df.columns) - set(RAW_COLUMNS)
        raise ValueError(f"Unexpected columns. missing={sorted(missing)} extra={sorted(extra)}")
    df = df.apply(lambda s: s.str.strip())
    df = df.astype(object).where(df != "", None)
    log.info("Loaded %d rows x %d cols from %s", len(df), df.shape[1], path)
    return df
