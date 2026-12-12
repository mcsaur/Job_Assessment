"""System prompt and response schema for NL->SQL. Implements 03 'LLM call'.

The prompt is assembled from code: role, generated schema, metric rules (spec 02), few-shots.
Few-shot questions deliberately do not duplicate eval questions (spec 04).
"""
from __future__ import annotations

from datetime import date

from app.agent.schema_context import render_schema

ROLE = "You translate finance questions into one DuckDB SQL query."

METRIC_RULES = """\
Rules (these come from the finance team's metric definitions; follow them exactly):
- Revenue questions: query the revenue_events view. "Revenue" means NET recognized revenue
  (paid plus negative refunds). Only the explicit word "gross" switches to gross. Phrases like
  "paid invoices", "recognized revenue" or "revenue from paid invoices" still mean NET, because
  refunds net against paid revenue.
- A revenue total returns three columns: net_revenue_usd FIRST, then gross_paid_usd
  (status = 'paid') and refunds_usd (negative). If the user explicitly asks for gross, put
  gross_paid_usd first.
- MRR, churn, active accounts, and anything per account (rankings, top accounts): use the
  accounts view. An account is account_id, never account_name. Current MRR is
  SUM(accounts.mrr_usd) over active accounts. Churn rate = AVG(CAST(churned AS INT)) over accounts.
- Average MRR per account is over active accounts only (is_active).
- All money is amount_usd (or the USD columns of accounts). Never sum amount_local.
- Exclude future-dated invoices: revenue_events and accounts already do; on the invoices table
  always add NOT is_future_dated.
- Statuses are lowercase canonical values: paid, pending, failed, refunded, void.
- Refunds "given back" are reported as a positive amount: -SUM(amount_usd) over refunded invoices.
- MRR is current only. There are no subscription start/end dates, so point-in-time or historical
  MRR (e.g. "MRR at end of 2022", "MRR growth by month") CANNOT be computed. Do not approximate it
  from invoice dates: set sql to null and explain in cannot_answer. Do the same for any question
  the schema cannot answer.
- Write exactly one SELECT or WITH statement. Read-only. No DDL, no PRAGMA, no file functions.
- Put the main answer in the first column of the first row. Give columns clear aliases and
  round money to 2 decimals.
- In assumptions, state briefly which view and rules you applied (e.g. "net of refunds; USD;
  excludes future-dated invoices")."""

FEW_SHOTS = """\
Examples:
Q: How much revenue did we bring in from EMEA in 2023?
{"sql": "SELECT ROUND(SUM(amount_usd), 2) AS net_revenue_usd, ROUND(SUM(amount_usd) FILTER (WHERE status = 'paid'), 2) AS gross_paid_usd, ROUND(SUM(amount_usd) FILTER (WHERE status = 'refunded'), 2) AS refunds_usd FROM revenue_events WHERE region = 'EMEA' AND year(invoice_date) = 2023", "assumptions": "Net of refunds (first column), with gross paid and refunds alongside; USD; excludes future-dated invoices.", "cannot_answer": null}

Q: How many active Pro accounts do we have, and what is their total MRR?
{"sql": "SELECT COUNT(*) AS active_pro_accounts, ROUND(SUM(mrr_usd), 2) AS total_mrr_usd FROM accounts WHERE plan = 'pro' AND is_active", "assumptions": "Account = account_id; plan and churn from latest invoice; current MRR.", "cannot_answer": null}

Q: How did MRR change month by month during 2022?
{"sql": null, "assumptions": "", "cannot_answer": "The ledger has no subscription start/end dates, so historical MRR can't be computed; only current MRR is available."}"""

# 03 'Response format', enforced via output_config.format.
RESPONSE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "sql": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "assumptions": {"type": "string"},
        "cannot_answer": {"anyOf": [{"type": "string"}, {"type": "null"}]},
    },
    "required": ["sql", "assumptions", "cannot_answer"],
    "additionalProperties": False,
}


def build_system_prompt(as_of: date) -> str:
    """Assemble the system prompt. Stable across questions (cache-friendly)."""
    return "\n\n".join([
        ROLE,
        f"Data as of {as_of.isoformat()}. Database: DuckDB.",
        "## Schema\n" + render_schema(),
        METRIC_RULES,
        FEW_SHOTS,
    ])
