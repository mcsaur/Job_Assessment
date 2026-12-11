# 04 — Evaluation Spec

There are two layers. They test different things.

| Layer | Command | Needs API key | Tests |
|---|---|---|---|
| Pipeline DQ | `python -m pytest` | No | Cleaning, dedup, FX, views (spec 01 §8, spec 02) |
| NL→SQL evals | `python -m evals` | Yes | The agent picks the right view/logic for real questions |

## Golden answers
- `evals/reference.py` computes each expected answer **in pandas** from the cleaned `invoices`
  table, following spec 02 directly. It does not use the SQL views or the LLM. This catches view bugs and
  agent mistakes.
- Golden values are written into `evals/cases.yaml` once and committed. `reference.py --check`
  recomputes them so drift is visible.
- Limitation (README): the golden answers and the views both use the same cleaned table, so a
  cleaning bug would affect both. The pytest DQ layer is the guard against that.

## Comparison rules
- **number**: pass if `abs(actual − expected) <= max(1.00, 0.5% × |expected|)`. The harness takes
  the first numeric cell in the first row unless `column:` is given.
- **label**: the value in the named column of the first row equals the expected value (case-insensitive).
- **ranking**: the first N values of the named column equal the expected list, in order.
- **cannot_answer**: the agent returns `sql: null`.

## Cases (seeded from BUSINESS_CONTEXT stakeholder questions)

| ID | Question | Type | Expected (from reference.py) |
|---|---|---|---|
| E1 | What was our total recognized revenue in USD for paid invoices in 2024? | number | M1 net 2024 |
| E2 | Which region has the highest average MRR per account? | label (`region`) | M2 top region |
| E3 | How much have we given back in refunds? | number | M3 total |
| E4 | What's the churn rate among Enterprise accounts? | number (fraction or %, both accepted) | M4 enterprise |
| E5 | What's the churn rate among Starter accounts? | number | M4 starter |
| E6 | List the top 5 accounts by revenue. | ranking (`account_id`, 5) | M5 order |
| E7 | How many invoices are stuck in pending or failed, and what's the exposed dollar amount? | number (`column:` exposed amount) | M6 total $ |
| E8 | **Expected fail:** What was our MRR at the end of 2023? | cannot_answer | `sql: null` |

### Why E8 is expected to fail
The ledger has no subscription start/end dates, so point-in-time MRR can't be computed (00-A3).
The correct behaviour is to refuse. We expect the model to **often write a plausible-looking but
wrong query anyway**, for example by filtering invoices to ≤ 2023 and summing `mrr_usd`. It is marked
`expected_fail: true` and reported as XFAIL/XPASS, so it does not break the run. It is the clearest
example of where NL→SQL can look confident and still be wrong.

## Output
A table printed to stdout: `ID | question | expected | actual | PASS/FAIL/XFAIL/XPASS | latency`.
Then a summary line. Exit code 0 if all non-xfail cases pass, else 1.

## Bonus: CI
A GitHub Action runs on push: install, `python -m app build`, `python -m pytest`. It runs
`python -m evals` only if the `ANTHROPIC_API_KEY` secret is set.
