# 00 — Assumptions & Decisions Log

The clarifying questions below were sent to the hiring team on 2026-12-11 and got no reply.
Each was sent with a default, and we build on these. Two defaults were **revised after we
profiled the data** (marked REVISED). The evidence is recorded here so a reviewer can disagree with the
decision without having to rediscover the facts.

Profiling facts quoted below come from the raw file `data/cloudnova_invoices.csv` (5,125 rows).

| # | Question | Decision | Status |
|---|----------|----------|--------|
| A1 | FX direction | Divide: `amount_usd = amount_local / rate` | Confirmed by data |
| A2 | Account identity | `account_id` is the account key | **REVISED** (was account_name) |
| A3 | MRR "active", as-of date, future dates | As of `AS_OF_DATE` (default 2026-12-11); future-dated invoices excluded from metrics | As sent |
| A4 | Near-duplicate winner | Status precedence `refunded > paid > void > failed > pending` | As sent |
| A5 | Ambiguous `DD-MM-YYYY` vs `MM-DD-YYYY` | Day-first | **REVISED** (was month-first) |
| A6 | API key required to run | Yes; `.env.example` provided; DQ tests run offline | As sent |
| A7 | "Recognized revenue" in Q1: net or gross? | Net of refunds (per business rules); gross paid reported alongside | New |

## A1 — FX direction (divide)

BUSINESS_CONTEXT says "EUR→USD 1.08, GBP→USD 1.27", which reads as *multiply local by rate*.
The data says otherwise. We compared each invoice's amount to the price implied by the pricing rules
(`list_price × seats × months × (1 − discount)`), and the ratio is:

- USD rows: 1.000 (n=3,559) · EUR rows: 1.080 (n=1,080) · GBP rows: 1.270 (n=486), std ≈ 0.0005

So local amounts were produced as `USD × rate`. Multiplying again would overstate EUR revenue by
~17% (1.08²) and GBP by ~61% (1.27²). **Decision:** divide. The pipeline keeps an
`amount_mismatch` flag that re-checks this rule on every row (see spec 01 §6).

## A2 — Account key: account_id (REVISED)

We first proposed `account_name`. Profiling showed:

- 200 distinct names across 3,815 distinct IDs; each name appears with 13–37 different IDs.
- 1,049 IDs have more than one invoice (max 6); IDs carry up to 5 different names.
- Neither key is internally consistent: region, plan, industry, signup_date and churned vary
  across invoices for 199/200 names and for most multi-invoice IDs.

Names look like reused display labels (generic company names such as "Hooli Co"). IDs are the system key.
**Decision:** `account_id` is the account. Per-account attributes (name, region, plan, seats,
discount, churned) come from the account's **latest invoice** on or before `AS_OF_DATE`
(tie-break: highest `invoice_id`). Latest non-null `csat_score` is used for CSAT.
**Consequence:** most accounts have one invoice, so "top 5 accounts" ranks by large single
invoices. This is a known limitation and is listed in the README.

## A3 — MRR, active, as-of date

- `AS_OF_DATE` is configurable and defaults to `2026-12-11` (pinned so evals are reproducible).
- Invoice dates run 2021–2027. Rows with `invoice_date > AS_OF_DATE` stay in the cleaned table
  with `is_future_dated = true` and are **excluded from every metric**.
- **Active account** = churned flag on its latest invoice is false. We do not require a recent
  invoice: the ledger has no subscription start/end records, so recency rules would be arbitrary.
- **MRR** for an active account comes from its latest invoice:
  `list_price[plan] × seats × (1 − discount_pct/100)` in USD. Annual invoices are not divided
  into lump sums. MRR is computed from list price, so annual billing's 10-month rule doesn't matter here.
- Historical / point-in-time MRR ("MRR at end of 2023") is **out of scope**: there are no
  subscription periods to compute it from. This is our deliberate expected-fail eval.

## A4 — Duplicates

- 82 rows are exact duplicates. They are dropped.
- 43 `invoice_id`s remain duplicated. In all of them **only `status` differs** (amounts match, even
  though the briefing says otherwise). After status normalization, 27 agree; 16 conflict:
  paid/pending 7 · paid/void 5 · failed/paid 2 · paid/refunded 2.
- **Rule:** keep the row whose normalized status ranks highest in
  `refunded > paid > void > failed > pending`. Rationale: a refund implies a prior payment, so it is
  the latest lifecycle state. Evidence of payment beats states recorded before settlement.
- Every collapsed invoice is written to a `dedup_audit` table, and the kept row gets `dedup_conflict = true`
  where statuses disagreed.

## A5 — Ambiguous dates: day-first (REVISED)

We first proposed month-first. In the 239 `NN-NN-YYYY` invoice dates, the first number is > 12
in 151 rows and the second number is never > 12. That format is clearly day-first. **Decision:**
parse every `NN-NN-YYYY` value as `DD-MM-YYYY`, including the 88 that would parse either way. Flag those
with `invoice_date_ambiguous` / `signup_date_ambiguous`. Slash dates `NN/NN/YYYY` are month-first
(US); in that format the second number exceeds 12, which confirms it.

## A6 — Running requires an API key

The NL→SQL agent calls the Anthropic API (`ANTHROPIC_API_KEY` in `.env`; model configurable).
The pipeline build and `pytest` data-quality suite need no key.

## A7 — Q1 net vs gross

The question says "recognized revenue … for paid invoices". BUSINESS_CONTEXT defines recognized revenue
as paid **netted against refunds**. **Decision:** answer with net revenue (paid + refunded
negatives) and show gross paid and refunds alongside, so the reader can see both.

*2026-12-12:* The first live eval run showed the agent answering E1 with gross paid only. Spec 03's
metric rules now make this decision explicit for the agent: only the word "gross" means gross,
and revenue totals return net, gross paid and refunds together. The decision itself is unchanged.
