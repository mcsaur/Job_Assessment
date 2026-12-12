# Prompt & Decision Log (trimmed)

How AI was steered on this build, and where its suggestions were overridden.

## Session 1 — scoping and spec (Claude, chat)

1. **Prompt:** "Here's the take-home, business context and CSV. Which track should we do?"
   **Outcome:** Chose Track B. The stakeholder questions are aggregations (sums, averages,
   rates, rankings), and retrieval can't reliably answer those. Showing the SQL is what makes
   answers checkable, and checkable answers are what "trust" means here.
2. **Prompt:** "Anything we should ask for clarification?"
   **Outcome:** Profiling found that pandas silently drops region `NA` (25% of rows). It also found
   that the FX rate in the briefing points the wrong way for how the data was generated, and that
   account_id ↔ account_name is many-to-many. We sent six questions to the hiring team, each with a
   default. There was no reply, so we built on the defaults.
3. **Prompt:** "Go with the assumptions; write the specs and CLAUDE.md."
   **Override of our own earlier defaults after checking data:**
   - Account key changed from account_name to account_id. Names are 200 reused labels over 3,815 IDs.
   - Ambiguous dates changed from month-first to day-first. In the dash format, 151 rows have day > 12
     and none have month > 12.
   Both are recorded with evidence in `specs/00-assumptions.md`.

## Session 2 — build (Claude Code)
<!-- Append: prompt → what the AI produced → what you kept, changed or rejected and why. -->

1. **Prompt:** "Review the specs and let's start building out the project."
   **Outcome:** Re-profiled the raw CSV before coding. Every count in specs 00/01 reproduced
   (5,125 → 5,043 → 5,000; 43 near-dups / 16 conflicts; FX ratio 1.080 / 1.270; 239 dash dates,
   151 day > 12, 88 ambiguous; 2 sign anomalies, both resolved by dedup). Built load → clean →
   dedup → model + `revenue_events` / `accounts` views and a 60-assertion pytest DQ suite.
   **Deviation:** exact-duplicate drop runs right after load (before normalization), because
   01 §4.1 defines it on the raw columns; result is identical.
   **Stopped before the agent:** spec 03 asks for `temperature 0` on `claude-sonnet-5-5`, which
   the API rejects (non-default sampling → 400 on that model). Spec change proposed, awaiting approval.

2. **Prompt:** "Yes, update the spec and continue."
   **Outcome:** Spec 03 changed first (own commit): no temperature; structured outputs enforce the
   JSON contract; effort `medium`; max tokens 4096; server-side refusal fallback. Then built
   the agent (schema dict → prompt, SQL guard, read-only connection, retries, JSONL log), the eval
   harness with pandas golden values, CI, and README.
   **Kept / changed:** a pytest check that the schema dict matches the built DB caught
   `list_price_usd` stored as BIGINT vs documented INTEGER. Fixed in the pipeline, not the dict.
   **Interpretations (spec 04 silent):** `column:` is a regex over result column names (the model
   chooses aliases); churn accepts fraction or percent.
   **Not done:** `python -m evals` not run (no API key in the build environment). `.env.example`
   not updated with `LLM_EFFORT` (project deny rule blocks reading `.env.*`).

3. **Prompt:** "Where did the actual [E1] come from … did it not take into account the discount?"
   **Outcome:** Eval run 1 (run by the user): 6 PASS, 1 FAIL (E1), 1 XPASS (E8). E1's answer was
   gross paid 2024 ($29,595,624.38); net is $27,823,962.36; the gap is exactly the 2024 refunds
   ($1,771,662.02). The discount was ruled out: 2024 paid amounts equal the post-discount price
   rule (pre-discount would be $31,093,624), and there are 0 amount mismatches.
   **Decision:** kept 00-A7 (net). Did not change the golden value to match the model. Spec 03
   was updated first (commit of its own, with a change log): only "gross" means gross, and
   revenue totals return net, gross and refunds. Then the prompt rule and the revenue few-shot
   example were updated to match. An offline test checks the few-shot SQL runs and that
   net = gross + refunds.

4. **Eval run 2** (run by the user after the net-vs-gross fix): 7 PASS, 1 XPASS, 0 FAIL.
   E1 now returns net $27,823,962.36. **Decision:** E8 stays expected-fail despite two correct
   refusals, because two runs are too few to trust it and its paraphrases are untested.
   Recorded in the README.
