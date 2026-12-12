# CloudNova Revenue Q&A

Ask questions about CloudNova's revenue and customers in plain English, and get answers you can
check. A spec-driven pipeline cleans the dirty invoice ledger into DuckDB. An LLM translates each
question into **one SQL query over business-rule views**, and DuckDB runs it. The model writes
SQL, never numbers: every figure shown comes from DuckDB with the SQL beside it.

## Quick start

```bash
pip install -r requirements.txt
cp .env.example .env            # then set ANTHROPIC_API_KEY
python -m app build             # raw CSV -> data/cloudnova.duckdb
python -m pytest                # 97 offline data-quality / guardrail tests (no key needed)
python -m app ask "How much have we given back in refunds?"
python -m app                   # interactive
python -m evals                 # NL->SQL evals vs golden answers (needs key)
```

## How it works

```
data/cloudnova_invoices.csv
  └─ app/pipeline: load → exact dedup → normalize → validate → near-dup resolve → derive
       └─ data/cloudnova.duckdb: invoices (5,000 rows), dedup_audit, views revenue_events + accounts
            └─ app/agent: schema dict + metric rules → Claude (structured JSON) → SQL guard
                 → read-only DuckDB (external access off) → result table + SQL + assumptions
```

- **Specs are the source of truth:** `specs/00`–`04`. Each judgment call, with its evidence, is in
  `specs/00-assumptions.md`.
- **Business rules live in DuckDB views**, not in the prompt. `revenue_events` = paid + refunded
  (negative), excluding future-dated invoices. `accounts` = one row per `account_id`, with
  attributes, MRR and churn from the latest invoice.
- **Guardrails:** a single SELECT/WITH statement, a keyword and file-function blocklist,
  a read-only connection with `enable_external_access=false`, a 200-row cap, one retry on a SQL
  error, and every question logged to `logs/queries.jsonl` with latency and tokens.

## Answers to the stakeholder questions (as of 2026-12-11)

Golden values computed independently in pandas (`evals/reference.py`). An offline test checks
that they agree with the SQL views.

| # | Question | Answer |
|---|---|---|
| 1 | Recognized revenue, 2024 (net of refunds) | **$27,823,962.36** |
| 2 | Region with highest avg MRR per active account | **APAC** ($6,160) |
| 3 | Refunds given back | **$7,770,663.37** (288 invoices) |
| 4 | Churn rate: Enterprise vs Starter | **21.9%** vs **18.8%** |
| 5 | Top 5 accounts by revenue | ACC-9893, ACC-3142 (**CSAT 2, flagged**), ACC-1214, ACC-6728, ACC-7509 |
| 6 | Stuck in pending/failed | **875 invoices, $26,181,060.98** exposed |
| – | Current MRR (active accounts) | $16,738,147.70 |

## Decisions a reviewer may disagree with

Full evidence is in `specs/00-assumptions.md`.

- **FX divides** (`amount_usd = local / 1.08 or 1.27`). The briefing's wording suggests
  multiplying, but every row's amount matches `USD price × rate`. Multiplying would overstate
  GBP revenue by about 61%.
- **Account = `account_id`.** There are 200 reused names across 3,815 IDs.
- **`DD-MM-YYYY` is day-first.** 151 of these dates have a day over 12; none has a month over 12.
  88 dates could parse either way. They are flagged, and a single month's total could shift if
  this guess is wrong.
- **Near-duplicates:** keep the highest status in `refunded > paid > void > failed > pending`.
  All 43 collapsed invoices are in `dedup_audit` (16 of them conflicted).
- **Future-dated invoices** (87, dated after 2026-12-11) stay in the table but are excluded from
  every metric.

## Known limitations (where answers could be wrong)

- **Historical MRR is not answerable.** There are no subscription start/end dates. Eval E8 checks
  that the agent refuses; it is marked as expected-fail because models often write a plausible
  but wrong query instead.
- **Account attributes come from the latest invoice** because the source systems disagree, so
  churn-by-plan depends on that choice.
- **Most accounts have one invoice**, so "top accounts" mostly reflects large single invoices.
- **Shared input for golden answers and views.** Both read the same cleaned table, so a cleaning
  bug would affect both. The pytest DQ suite guards against that.
- **Eval comparison interpretations:** `column:` is a regex over result column names, because the
  model picks its own aliases. Churn accepts a fraction or a percentage.

## Spec changes made during the build

- **Spec 03:** `temperature 0` replaced by structured outputs (`output_config.format`). The
  configured model rejects non-default sampling parameters. Also: effort `medium`, max tokens
  4096 (thinking tokens count against it), and server-side refusal fallback.

## Next steps

- Run `python -m evals` with a key and record the pass/fail table here. (Not yet run: the build
  environment had no API key.)
- Add more eval cases (paraphrases, gross vs net, multi-region), and repeat runs to measure
  stability.
- Show the model's assumptions next to the agent's view choice, and warn when a query touches
  `invoices` instead of a view.
- Add a CSAT flag column to the `accounts` view so question 5 needs no prompt reasoning.
