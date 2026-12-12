"""The single schema dict the agent's prompt is generated from. Implements 03 'LLM call' item 2.

A pytest check (tests/test_agent_offline.py) asserts these columns match the built DuckDB,
so the prompt cannot drift from the real schema.
"""
from __future__ import annotations

# column name -> (DuckDB type, one-line description)
_INVOICE_COLUMNS: dict[str, tuple[str, str]] = {
    "invoice_id": ("VARCHAR", "Invoice key, e.g. 'INV-104380'. Unique."),
    "account_id": ("VARCHAR", "Customer account key, e.g. 'ACC-8389'. The account identity."),
    "account_name": ("VARCHAR", "Display name; NOT unique per account (names are reused). Never group by it."),
    "contact_email": ("VARCHAR", "Billing contact, nullable. Not used in metrics."),
    "email_repaired": ("BOOLEAN", "True if '_at_' was repaired to '@'."),
    "email_invalid": ("BOOLEAN", "True if the email failed validation (nulled)."),
    "region": ("VARCHAR", "Sales region: 'NA' (North America), 'EMEA', 'APAC', 'LATAM'. Never null."),
    "industry": ("VARCHAR", "Industry, title case, nullable."),
    "plan": ("VARCHAR", "'starter' | 'pro' | 'enterprise' (lowercase)."),
    "billing_cycle": ("VARCHAR", "'monthly' | 'annual'. Annual invoices bill 10 months."),
    "seats": ("INTEGER", "Licensed seats on the invoice."),
    "currency": ("VARCHAR", "'USD' | 'EUR' | 'GBP': currency of amount_local."),
    "amount_local": ("DECIMAL(12,2)", "Amount in local currency. NEVER sum across currencies; use amount_usd."),
    "amount_usd": ("DECIMAL(12,2)", "Amount in USD, signed: refunds are negative. Use for all money."),
    "discount_pct": ("INTEGER", "Discount percent: 0, 10, 15, 20 or 25."),
    "status": ("VARCHAR", "'paid' | 'pending' | 'failed' | 'refunded' | 'void' (lowercase)."),
    "payment_method": ("VARCHAR", "'credit_card' | 'ach' | 'wire' | 'invoice' | NULL."),
    "signup_date": ("DATE", "When the account signed up."),
    "signup_date_ambiguous": ("BOOLEAN", "Date was DD-MM-YYYY with both parts <= 12 (parsed day-first)."),
    "invoice_date": ("DATE", "When the invoice was issued."),
    "invoice_date_ambiguous": ("BOOLEAN", "Date was DD-MM-YYYY with both parts <= 12 (parsed day-first)."),
    "churned": ("BOOLEAN", "Churn flag as recorded on this invoice."),
    "csat_score": ("INTEGER", "CSAT 1-5, nullable."),
    "support_tickets": ("INTEGER", "Support tickets opened."),
    "list_price_usd": ("INTEGER", "Per-seat monthly list price: starter 49, pro 99, enterprise 299."),
    "billed_months": ("INTEGER", "1 for monthly, 10 for annual."),
    "expected_amount_usd": ("DOUBLE", "Price implied by pricing rules (data-quality check)."),
    "amount_mismatch": ("BOOLEAN", "amount_usd disagrees with expected_amount_usd."),
    "amount_sign_anomaly": ("BOOLEAN", "Negative amount on a non-refunded invoice."),
    "mrr_usd": ("DOUBLE", "Row-level MRR implied by this invoice. For account MRR use accounts.mrr_usd."),
    "is_future_dated": ("BOOLEAN", "invoice_date is after the as-of date. Exclude from every metric."),
    "is_revenue": ("BOOLEAN", "status in (paid, refunded) and not future-dated."),
    "dedup_conflict": ("BOOLEAN", "Source systems disagreed on this invoice's status."),
}

SCHEMA: dict[str, dict] = {
    "revenue_events": {
        "kind": "view",
        "description": ("Recognized-revenue invoices only: status paid or refunded, not future-dated. "
                        "SUM(amount_usd) = NET recognized revenue (refunds already negative). "
                        "Use for every revenue question."),
        "columns": _INVOICE_COLUMNS,
    },
    "accounts": {
        "kind": "view",
        "description": ("One row per account_id. Attributes from the account's latest non-future invoice. "
                        "Use for MRR, churn, active accounts, and per-account revenue/rankings."),
        "columns": {
            "account_id": ("VARCHAR", "Account key."),
            "account_name": ("VARCHAR", "Name from latest invoice (not unique)."),
            "region": ("VARCHAR", "'NA' | 'EMEA' | 'APAC' | 'LATAM'."),
            "industry": ("VARCHAR", "Nullable."),
            "plan": ("VARCHAR", "'starter' | 'pro' | 'enterprise'."),
            "billing_cycle": ("VARCHAR", "'monthly' | 'annual'."),
            "seats": ("INTEGER", "Seats on latest invoice."),
            "discount_pct": ("INTEGER", "Discount on latest invoice."),
            "churned": ("BOOLEAN", "Churn flag on latest invoice."),
            "latest_csat": ("INTEGER", "Latest non-null CSAT 1-5, nullable."),
            "mrr_usd": ("DOUBLE", "Current MRR in USD; 0 if churned."),
            "is_active": ("BOOLEAN", "NOT churned."),
            "net_revenue_usd": ("DECIMAL(18,2)", "Net recognized revenue over all time (sum of revenue_events)."),
            "invoice_count": ("BIGINT", "Non-future invoices."),
            "first_invoice_date": ("DATE", "Earliest non-future invoice."),
            "last_invoice_date": ("DATE", "Latest non-future invoice."),
        },
    },
    "invoices": {
        "kind": "table",
        "description": ("Every cleaned invoice (one row per invoice_id), all statuses, including "
                        "future-dated rows. Use only for non-revenue questions (pending/failed/void, "
                        "data quality), and always add NOT is_future_dated."),
        "columns": _INVOICE_COLUMNS,
    },
}


def render_schema() -> str:
    """Render SCHEMA as compact text for the system prompt."""
    lines: list[str] = []
    for name, spec in SCHEMA.items():
        lines.append(f"### {name} ({spec['kind']})")
        lines.append(spec["description"])
        if name == "invoices":
            lines.append("Columns: same as revenue_events.")
        else:
            for col, (typ, desc) in spec["columns"].items():
                lines.append(f"- {col} {typ}: {desc}")
        lines.append("")
    return "\n".join(lines).rstrip()
