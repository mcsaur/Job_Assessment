"""FX, derived columns, and the DuckDB write (table + views).

Implements 01-cleaned-schema §5-§7 and 02-metrics 'Views'.
"""
from __future__ import annotations

import logging
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import duckdb
import pandas as pd

from app.config import Settings
from app.pipeline import clean, dedup, load

log = logging.getLogger(__name__)

LIST_PRICE_USD: dict[str, int] = {"starter": 49, "pro": 99, "enterprise": 299}  # 01 §6
BILLED_MONTHS: dict[str, int] = {"monthly": 1, "annual": 10}  # annual bills 10 months

# 01 §7: output column order for table `invoices`.
INVOICE_COLUMNS: list[str] = [
    "invoice_id", "account_id", "account_name", "contact_email", "email_repaired",
    "email_invalid", "region", "industry", "plan", "billing_cycle", "seats", "currency",
    "amount_local", "amount_usd", "discount_pct", "status", "payment_method", "signup_date",
    "signup_date_ambiguous", "invoice_date", "invoice_date_ambiguous", "churned", "csat_score",
    "support_tickets", "list_price_usd", "billed_months", "expected_amount_usd",
    "amount_mismatch", "amount_sign_anomaly", "mrr_usd", "is_future_dated", "is_revenue",
    "dedup_conflict",
]

# 02 'Views'. Business rules are written once, here.
REVENUE_EVENTS_SQL = """
CREATE OR REPLACE VIEW revenue_events AS
SELECT * FROM invoices WHERE is_revenue
"""

ACCOUNTS_SQL = """
CREATE OR REPLACE VIEW accounts AS
WITH base AS (
    SELECT *, CAST(substr(invoice_id, 5) AS BIGINT) AS _inv_num
    FROM invoices WHERE NOT is_future_dated
),
ranked AS (
    SELECT *, row_number() OVER (
        PARTITION BY account_id ORDER BY invoice_date DESC, _inv_num DESC) AS _rn
    FROM base
),
csat AS (
    SELECT account_id, csat_score AS latest_csat FROM (
        SELECT account_id, csat_score, row_number() OVER (
            PARTITION BY account_id ORDER BY invoice_date DESC, _inv_num DESC) AS _rn
        FROM base WHERE csat_score IS NOT NULL
    ) WHERE _rn = 1
),
stats AS (
    SELECT account_id, count(*) AS invoice_count,
           min(invoice_date) AS first_invoice_date, max(invoice_date) AS last_invoice_date
    FROM base GROUP BY account_id
),
rev AS (
    SELECT account_id, sum(amount_usd) AS net_revenue_usd FROM revenue_events GROUP BY account_id
)
SELECT r.account_id, r.account_name, r.region, r.industry, r.plan, r.billing_cycle,
       r.seats, r.discount_pct, r.churned,
       c.latest_csat,
       CASE WHEN r.churned THEN 0 ELSE r.mrr_usd END AS mrr_usd,
       NOT r.churned AS is_active,
       CAST(coalesce(v.net_revenue_usd, 0) AS DECIMAL(18,2)) AS net_revenue_usd,
       s.invoice_count, s.first_invoice_date, s.last_invoice_date
FROM ranked r
JOIN stats s USING (account_id)
LEFT JOIN csat c USING (account_id)
LEFT JOIN rev v USING (account_id)
WHERE r._rn = 1
"""


def to_usd(amount_local: Decimal, currency: str, local_per_usd: dict[str, Decimal]) -> Decimal:
    """amount_usd = round(amount_local / LOCAL_PER_USD[currency], 2). Implements 01 §5 (00-A1)."""
    return (amount_local / local_per_usd[currency]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def derive(df: pd.DataFrame, as_of: date, local_per_usd: dict[str, Decimal]) -> pd.DataFrame:
    """Add FX and derived columns. Implements 01 §5 and §6."""
    out = df.copy()
    out["amount_usd"] = [to_usd(a, c, local_per_usd) for a, c in zip(out["amount_local"], out["currency"])]
    out["list_price_usd"] = out["plan"].map(LIST_PRICE_USD).astype(int)
    out["billed_months"] = out["billing_cycle"].map(BILLED_MONTHS).astype(int)
    disc = 1 - out["discount_pct"].astype(float) / 100
    seats = out["seats"].astype(float)
    out["expected_amount_usd"] = (out["list_price_usd"] * seats * out["billed_months"] * disc).round(2)
    abs_usd = out["amount_usd"].map(lambda d: abs(float(d)))
    tol = (out["expected_amount_usd"] * 0.01).clip(lower=1.00)
    out["amount_mismatch"] = ((abs_usd - out["expected_amount_usd"]).abs() > tol).astype(bool)
    out["mrr_usd"] = (out["list_price_usd"] * seats * disc).round(2)
    out["is_future_dated"] = (out["invoice_date"] > as_of).astype(bool)
    out["is_revenue"] = (out["status"].isin(["paid", "refunded"]) & ~out["is_future_dated"]).astype(bool)
    return out


def build_frames(settings: Settings) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Run load -> exact dedup -> normalize -> validate -> near-dup resolve -> derive.

    Returns (invoices, dedup_audit) DataFrames. Pure of I/O except reading the CSV."""
    raw = load.load_raw(settings.data_path)
    raw = dedup.drop_exact_duplicates(raw)
    norm = clean.validate(clean.normalize(raw))
    deduped, audit = dedup.resolve_near_duplicates(norm)
    invoices = derive(deduped, settings.as_of_date, settings.local_per_usd)
    return invoices[INVOICE_COLUMNS], audit


def write_db(invoices: pd.DataFrame, audit: pd.DataFrame, db_path: Path) -> None:
    """Write table `invoices`, table `dedup_audit` and the spec-02 views. Implements 01 §7."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = db_path.with_suffix(".duckdb.tmp")
    tmp.unlink(missing_ok=True)
    staged = invoices.copy()
    for col in ("amount_local", "amount_usd"):
        staged[col] = staged[col].map(str)
    for col in ("signup_date", "invoice_date"):
        staged[col] = staged[col].map(lambda d: d.isoformat())

    con = duckdb.connect(str(tmp))
    try:
        con.register("staged", staged)
        con.execute("""
            CREATE TABLE invoices AS
            SELECT * REPLACE (
                CAST(amount_local AS DECIMAL(12,2)) AS amount_local,
                CAST(amount_usd   AS DECIMAL(12,2)) AS amount_usd,
                CAST(signup_date  AS DATE) AS signup_date,
                CAST(invoice_date AS DATE) AS invoice_date,
                CAST(seats AS INTEGER) AS seats,
                CAST(discount_pct AS INTEGER) AS discount_pct,
                CAST(csat_score AS INTEGER) AS csat_score,
                CAST(support_tickets AS INTEGER) AS support_tickets,
                CAST(list_price_usd AS INTEGER) AS list_price_usd,
                CAST(billed_months AS INTEGER) AS billed_months
            ) FROM staged
        """)
        con.execute("ALTER TABLE invoices ADD PRIMARY KEY (invoice_id)")
        con.register("audit_df", audit)
        con.execute("CREATE TABLE dedup_audit AS SELECT * FROM audit_df")
        con.execute(REVENUE_EVENTS_SQL)
        con.execute(ACCOUNTS_SQL)
    finally:
        con.close()
    db_path.unlink(missing_ok=True)
    Path(str(db_path) + ".wal").unlink(missing_ok=True)
    tmp.replace(db_path)
    log.info("Wrote %d invoices, %d audit rows to %s", len(invoices), len(audit), db_path)


def build(settings: Settings) -> None:
    """Full pipeline: raw CSV -> DuckDB. Entry point for `python -m app build`."""
    invoices, audit = build_frames(settings)
    write_db(invoices, audit, settings.db_path)
