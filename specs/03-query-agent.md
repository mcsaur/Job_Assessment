# 03 — Natural-Language Query Agent Contract

## Goal
A finance user types a question in plain English. The system answers with a **SQL query over
the cleaned DuckDB views** and runs it. It shows the question, the SQL, the result rows and the
assumptions applied. **The LLM writes SQL. It never writes the numbers.** Every figure shown comes from
DuckDB, so it can be checked by re-running the SQL.

## CLI (single command)
```
python -m app                       # build DB if missing, then interactive prompt (blank line / "exit" quits)
python -m app ask "<question>"      # answer one question, exit 0
python -m app build                 # (re)run the pipeline from spec 01
```
Output format:
```
Q: <question>
SQL:
  <generated SQL>
Result (<n> rows):
  <table, max DISPLAY_ROWS rows>
Assumptions: <from the model, e.g. "net of refunds; USD; excludes future-dated invoices">
(<latency> ms, <input>/<output> tokens)
```

## LLM call
- Provider: Anthropic Messages API. Config: `ANTHROPIC_API_KEY`, `LLM_MODEL` (default
  `claude-sonnet-5-5`), `LLM_MAX_TOKENS` (default 4096), `LLM_EFFORT` (default `medium`).
- **No `temperature`.** `claude-sonnet-5-5` rejects non-default sampling parameters with a 400
  (spec originally said temperature 0; changed 2026-12-12). Output consistency comes from
  structured outputs instead: `output_config.format` with a JSON schema enforces the response
  shape below.
- Thinking stays at the model default (adaptive). Depth is controlled by `output_config.effort`
  (`LLM_EFFORT`). Thinking tokens count against `LLM_MAX_TOKENS`, hence 4096.
- Server-side refusal fallback on: beta `server-side-fallback-2026-07-01`, `fallbacks: "default"`.
  A final `stop_reason == "refusal"` is shown as an error (exit 1), never as an answer.
- System prompt is assembled from code, not hand-copied:
  1. Role: "You translate finance questions into one DuckDB SQL query."
  2. **Schema context** generated from a single schema dict in `agent/schema_context.py`: tables/views,
     columns, types, one-line descriptions, canonical category values.
  3. **Metric rules** (from spec 02): use `revenue_events` for revenue, `accounts` for
     MRR/churn/per-account questions. All money is `amount_usd`. Never sum `amount_local`.
     Exclude `is_future_dated` rows.
     - **Net vs gross (00-A7):** "revenue" means net of refunds. Only the explicit word "gross"
       switches to gross. Phrases such as "paid invoices", "recognized revenue" or "revenue from
       paid invoices" still mean net, because refunds net against paid revenue under the
       business rules.
     - **Revenue totals show all three figures:** a question asking for a revenue total returns
       net recognized revenue as the **first column**, then gross paid (`status = 'paid'`) and
       refunds (as a negative amount) as additional columns, so the reader always sees which
       figure is which. A question that explicitly asks for gross returns gross first.
  4. Two or three few-shot examples (question → SQL) that do **not** duplicate eval questions verbatim.
- Response format (JSON only, enforced by the schema; all three keys always present):
  `{"sql": "<one SELECT/WITH statement>", "assumptions": "<short text>", "cannot_answer": null}` or
  `{"sql": null, "assumptions": "...", "cannot_answer": "<reason>"}` when the data can't answer it
  (e.g. historical MRR).
- Invalid JSON (should not happen with structured outputs; kept as a backstop) → one retry with a
  correction message → else a clear error.

## Guardrails
1. **Statement check** (`sql_guard.py`): exactly one statement. It must start with `SELECT` or `WITH`.
   Reject if it contains any of: `INSERT UPDATE DELETE DROP CREATE ALTER ATTACH DETACH COPY
   EXPORT IMPORT PRAGMA INSTALL LOAD SET CALL` or file/table functions `read_csv read_parquet
   read_json glob`. Rejection → error shown to the user. No execution.
2. **Connection hardening** (the real guard): `duckdb.connect(DB_PATH, read_only=True,
   config={"enable_external_access": False})`.
3. **Row cap**: fetch at most `MAX_ROWS` (default 200). Display `DISPLAY_ROWS` (default 20).
4. **Execution error** → one retry: send the SQL and the DuckDB error back to the model. A second failure
   → show the error and the last SQL. Exit code 1 for `ask`.
5. Questions over `MAX_QUESTION_CHARS` (default 500) or empty → rejected before any API call.

## Errors and config
- Missing `ANTHROPIC_API_KEY` → message "Set ANTHROPIC_API_KEY in .env (see .env.example)", exit 2.
- Missing DB → build automatically, logging that it did so.
- All settings come from `app/config.py` (env + `.env` via python-dotenv), with defaults:
  `DATA_PATH=data/cloudnova_invoices.csv`, `DB_PATH=data/cloudnova.duckdb`,
  `AS_OF_DATE=2026-12-11`, `LOCAL_PER_USD` fixed in config, `LOG_PATH=logs/queries.jsonl`.

## Observability (bonus: cost/latency)
Append one JSON line per question to `LOG_PATH`: timestamp, question, sql, ok/error, retries,
latency_ms, input_tokens, output_tokens. Never log the API key.

## Change log
| Date | Change | Why |
|---|---|---|
| 2026-12-12 | Removed `temperature 0`; added structured outputs, `LLM_EFFORT` (default `medium`), `LLM_MAX_TOKENS` 4096, server-side refusal fallback. | `claude-sonnet-5-5` rejects non-default sampling parameters (400). |
| 2026-12-12 | Metric rules: only the word "gross" means gross; "paid invoices" / "recognized revenue" mean net. Revenue totals return net first, then gross paid and refunds. | First live eval run: E1 ("recognized revenue … for paid invoices in 2024") returned gross paid $29,595,624.38 instead of net $27,823,962.36. The gap is exactly the 2024 refunds ($1,771,662.02). The model read "for paid invoices" as a request for gross, and showed only one figure, contrary to 00-A7. |
