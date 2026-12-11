# CLAUDE.md — CloudNova Revenue Q&A (Track B)

You are helping build a **spec-driven data pipeline + natural-language query agent** over
CloudNova's dirty invoice ledger. The finance lead's ask: *"ask questions about our revenue and
customers in plain English and actually trust the answers."* Trust is the product.

## The one rule: specs are the source of truth

- Before writing or changing code, read the spec(s) that govern it in `/specs`:
  - `specs/00-assumptions.md` — every judgment call, with the evidence behind it
  - `specs/01-cleaned-schema.md` — cleaned table, normalization maps, dedup, dates, FX
  - `specs/02-metrics.md` — revenue, MRR, churn, refunds, exposure definitions
  - `specs/03-query-agent.md` — NL→SQL contract, guardrails, CLI
  - `specs/04-evals.md` — eval cases and pass/fail rules
- Business rules come from `data/BUSINESS_CONTEXT.md`. If the code and spec disagree, the spec wins.
- **If the spec is ambiguous or wrong, stop and say so.** Propose the spec change first, wait for
  approval, update the spec, then change code. Never quietly invent a rule in code.
- When you finish a task, list any place you deviated from the spec and why.

## Stack and layout

- Python 3.11+, pandas (cleaning), DuckDB (store + query), Anthropic SDK (NL→SQL), pytest.
- Developed on Windows; keep paths OS-neutral (`pathlib`), no shell-specific scripts.

```
app/
  __main__.py        # CLI entry: python -m app [build | ask "..."]
  config.py          # all settings from env/.env with defaults; nothing hardcoded elsewhere
  pipeline/          # load.py → clean.py → dedup.py → model.py (writes DuckDB + views)
  agent/             # schema_context.py, prompt.py, sql_guard.py, ask.py
evals/               # python -m evals — NL questions vs golden answers
  cases.yaml
  reference.py       # independent pandas computation of golden answers
tests/               # pytest — pipeline data-quality assertions (no API key needed)
specs/  docs/  data/
```

## Commands

```
pip install -r requirements.txt
python -m app build          # raw CSV → data/cloudnova.duckdb
python -m app                # interactive Q&A (builds first if DB missing)
python -m app ask "How much have we given back in refunds?"
python -m pytest             # pipeline DQ tests (offline)
python -m evals              # NL→SQL evals (needs ANTHROPIC_API_KEY)
```

## Data landmines — do not get these wrong

1. **Read the CSV with `keep_default_na=False, dtype=str`.** Pandas turns region `"NA"` (North
   America, ~25% of rows) into null by default. Convert blanks to null explicitly afterwards.
2. **FX: divide, don't multiply.** Local amounts were generated as USD × rate, so
   `amount_usd = amount_local / LOCAL_PER_USD[currency]` with EUR 1.08, GBP 1.27.
3. **`DD-MM-YYYY` dates are day-first** (evidence in `specs/00-assumptions.md`).
4. Never sum `amount_local` across currencies. All money in answers is USD.
5. Business logic lives in DuckDB views (`revenue_events`, `accounts`), not in the LLM prompt.
   The agent should pick the right view; it should not re-derive revenue rules ad hoc.

## Coding conventions

- Small, pure functions; type hints; docstrings that cite the spec section they implement
  (e.g. `"""Implements 01-cleaned-schema §4 (dedup)."""`).
- Normalization maps live in one place (`app/pipeline/clean.py`) as data, not if/else chains.
  Unmapped values must raise, not silently become null — dirty data should fail loudly.
- Config via `app/config.py` (reads `.env`). No paths, model names or dates hardcoded elsewhere.
- Use `logging`, not `print`, except for CLI output.
- The agent's DuckDB connection is read-only with external access disabled (see spec 03).

## Testing and evals

- Every pipeline rule in spec 01 gets at least one assertion in `tests/`.
- After any change to pipeline or agent code, run `python -m pytest`; after agent/prompt changes
  also run `python -m evals` and report the pass/fail table.
- Golden answers come from `evals/reference.py` (pandas, written from the spec), never from the
  agent's own output.

## Git and secrets

- Small commits, one concern each, imperative messages (`Add status normalization per spec 01 §3`).
  Commit specs before the code that implements them.
- Never commit `.env`, the DuckDB file, or anything under `logs/`. Never print API keys.
- Append notable prompts/decisions to `docs/prompt-log.md` (trimmed — what was asked, what was
  overridden and why).

## Timebox

This is a ~60-minute build. Prefer a narrow, correct, tested slice over breadth. If something
won't fit, write it under "Next steps" in the README instead of half-building it.
