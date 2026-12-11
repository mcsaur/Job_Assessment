# 02 — Metrics & Semantic Layer

The business rules are written **once**, as DuckDB views. The NL agent queries these views.
That keeps "only paid counts as revenue" out of the LLM's hands.

All money is USD. Every metric excludes `is_future_dated` invoices (00-A3).

## Views

### `revenue_events`
```sql
SELECT * FROM invoices WHERE is_revenue  -- status in (paid, refunded), not future-dated
```
`amount_usd` is signed: paid is positive, refunded is negative. A sum gives **net recognized revenue**.

### `accounts` — one row per `account_id` (00-A2)
Built from each account's latest invoice where `invoice_date <= AS_OF_DATE`
(tie-break highest `invoice_id`):

| Column | Rule |
|---|---|
| `account_id` | key |
| `account_name`, `region`, `industry`, `plan`, `billing_cycle`, `seats`, `discount_pct`, `churned` | from latest invoice |
| `latest_csat` | latest non-null `csat_score` across the account's invoices |
| `mrr_usd` | latest invoice's `mrr_usd` if `NOT churned`, else 0 |
| `is_active` | `NOT churned` |
| `net_revenue_usd` | `SUM(amount_usd)` over the account's `revenue_events` (0 if none) |
| `invoice_count`, `first_invoice_date`, `last_invoice_date` | over non-future invoices |

Accounts whose only invoices are future-dated do not appear.

## Metric definitions (stakeholder questions → canonical query)

| ID | Stakeholder question | Definition |
|---|---|---|
| M1 | Total recognized revenue in 2024 | `SUM(amount_usd) FROM revenue_events WHERE year(invoice_date)=2024`. Also report gross paid (`status='paid'`) and refunds for the same period (00-A7). |
| M2 | Region with highest average MRR per account | `AVG(mrr_usd) FROM accounts WHERE is_active GROUP BY region ORDER BY 1 DESC` |
| M3 | Refunds given back | `-SUM(amount_usd), COUNT(*) FROM invoices WHERE status='refunded' AND NOT is_future_dated`. Reported as a positive amount. |
| M4 | Churn rate Enterprise vs Starter | `AVG(CAST(churned AS INT)) FROM accounts GROUP BY plan` (plan from latest invoice) |
| M5 | Top 5 accounts by revenue, flag CSAT ≤ 2 | `accounts ORDER BY net_revenue_usd DESC LIMIT 5`, `csat_flag = latest_csat <= 2` (null → not flagged, shown as null) |
| M6 | Invoices stuck in pending/failed and exposed $ | `COUNT(*), SUM(amount_usd) FROM invoices WHERE status IN ('pending','failed') AND NOT is_future_dated`, total and by status |
| M7 | Total current MRR | `SUM(mrr_usd) FROM accounts WHERE is_active` |

## Known metric limitations (go into README)
- Account attributes come from the latest invoice because the source systems disagree (00-A2).
  Churn rate by plan depends on that choice.
- Most accounts have one invoice, so "top accounts" mostly reflects big single invoices.
- MRR is current only; there is no history (00-A3).
- 88 dates were parsed day-first by inference. A revenue figure for one month can shift if that
  inference is wrong. Yearly totals are barely affected.
