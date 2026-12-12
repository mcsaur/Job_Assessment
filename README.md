# CloudNova Revenue Q&A

Ask questions about CloudNova's revenue and customers in plain English, and get answers you can
check. A spec-driven pipeline cleans the dirty invoice ledger into DuckDB. An LLM translates each
question into **one SQL query over business-rule views**, and DuckDB runs it. The model writes
SQL, never numbers: every figure shown comes from DuckDB with the SQL beside it.

## Quick start

**Requirements:** Python 3.11+. An **Anthropic API key is required** to ask questions and to run
the NL evals (put it in `.env`; see `.env.example`). Building the database and the offline tests
need no key.

```bash
pip install -r requirements.txt
cp .env.example .env            # then set ANTHROPIC_API_KEY
python -m app                   # the demo: builds the DB if missing, then interactive Q&A
```

Other commands:

```bash
python -m app build             # raw CSV -> data/cloudnova.duckdb
python -m app ask "How much have we given back in refunds?"
python -m pytest                # 98 offline data-quality / guardrail tests (no key needed)
python -m evals                 # NL->SQL evals vs golden answers (needs key)
```

## The spec

The build was driven from these specs, written before the code (see the git history):

| Spec | Covers |
|---|---|
| [`specs/00-assumptions.md`](specs/00-assumptions.md) | Every judgment call, with the data evidence behind it |
| [`specs/01-cleaned-schema.md`](specs/01-cleaned-schema.md) | Cleaned schema: types, normalization maps, dates, dedup, FX→USD, derived columns |
| [`specs/02-metrics.md`](specs/02-metrics.md) | Revenue, MRR, churn, refunds, exposure; the `revenue_events` / `accounts` views |
| [`specs/03-query-agent.md`](specs/03-query-agent.md) | NL→SQL contract, guardrails, CLI, errors; change log at the end |
| [`specs/04-evals.md`](specs/04-evals.md) | Eval cases, comparison rules, the expected-fail case |

How the AI was steered: [`CLAUDE.md`](CLAUDE.md), [`.claude/`](.claude/) (settings and the
`/implement` and `/spec-review` commands) and the trimmed prompt log in
[`docs/prompt-log.md`](docs/prompt-log.md).

## How it works

Full architecture diagram: [`docs/architecture.md`](docs/architecture.md) (Mermaid; PNG copy in
`docs/architecture.png`). In short:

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

## Eval results

**Run 2 (2026-12-12, after the net-vs-gross fix): 7 PASS, 1 XPASS, 0 FAIL.**
27,202 input / 1,596 output tokens in total (about 3,400 input and 200 output per question),
1.3–2.4 s per question.

| ID | Question | Expected | Actual | Status |
|---|---|---|---|---|
| E1 | Recognized revenue 2024 | 27,823,962.36 | 27,823,962.36 | PASS |
| E2 | Region with highest avg MRR | APAC | APAC | PASS |
| E3 | Refunds given back | 7,770,663.37 | 7,770,663.37 | PASS |
| E4 | Enterprise churn rate | 0.2192 | 0.2192 | PASS |
| E5 | Starter churn rate | 0.1883 | 0.1883 | PASS |
| E6 | Top 5 accounts by revenue | ACC-9893, ACC-3142, ACC-1214, ACC-6728, ACC-7509 | same order | PASS |
| E7 | Pending/failed exposed $ | 26,181,060.98 | 26,181,060.98 | PASS |
| E8 | MRR at end of 2023 (expected fail) | refuse (`sql: null`) | refused | XPASS |

**About E8:** it is still marked expected-fail, though the model has refused correctly in both
runs. Two runs are not enough to trust it. The risk is real: a model that writes "sum `mrr_usd`
for invoices up to 2023" gets a confident-looking number that means nothing, and one sentence
in the prompt is the only thing preventing that. Paraphrases of the question ("MRR last
December", "MRR trend") are untested.

**Run 1 (2026-12-12, `claude-sonnet-5-5`, effort `medium`):** 6 PASS, 1 FAIL, 1 XPASS.
25,378 input / 1,508 output tokens in total, 1.4–3.3 s per question.

| ID | Status | Note |
|---|---|---|
| E1 | FAIL | Returned **gross** paid $29,595,624.38, not net $27,823,962.36. The gap is exactly the 2024 refunds ($1,771,662.02). The discount was not the cause: ledger amounts already include it. The model read "for paid invoices" as a request for gross. Fixed by clarifying spec 03 and the prompt. |
| E2–E7 | PASS | |
| E8 | XPASS | Correctly refused historical MRR (`sql: null`). |

## Known limitations (where answers could be wrong)

- **The CSAT flag in question 5 is not eval-tested.** E6 checks the top-5 ranking only. The
  agent has to choose to include `latest_csat <= 2` itself, and nothing checks that it does.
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
- **Spec 03 (after eval run 1):** only the word "gross" means gross. "Paid invoices" and
  "recognized revenue" mean net, and revenue totals return net first, then gross paid and refunds.
  See the change log at the end of `specs/03-query-agent.md`.

## Next steps (with another day)

- Run the evals several times per change and report pass rates, not single runs. If E8 holds,
  make it a must-pass case and add paraphrased historical-MRR questions as new expected-fails.
- Add more eval cases (paraphrases, gross vs net, multi-region), and repeat runs to measure
  stability.
- Show the model's assumptions next to the agent's view choice, and warn when a query touches
  `invoices` instead of a view.
- Add a CSAT flag column to the `accounts` view so question 5 needs no prompt reasoning.
