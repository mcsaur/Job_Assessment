# Architecture

What was actually built, from raw CSV to answer. A rendered copy is in `architecture.png`. Every box maps to a file; specs that govern
each stage are in brackets.

```mermaid
flowchart TD
    subgraph Input
        CSV[("data/cloudnova_invoices.csv<br/>5,125 dirty rows")]
        BC["data/BUSINESS_CONTEXT.md<br/>business rules"]
    end

    SPECS[["/specs — source of truth<br/>00 assumptions · 01 schema · 02 metrics<br/>03 agent contract · 04 evals"]]

    subgraph Pipeline["app/pipeline — python -m app build"]
        L["load.py<br/>dtype=str, keep_default_na=False<br/>(region 'NA' survives)"]
        X["dedup.py: drop_exact_duplicates<br/>5,125 → 5,043"]
        N["clean.py: normalize + validate<br/>maps as data · unmapped value raises<br/>amounts · day-first dates · emails"]
        D["dedup.py: resolve_near_duplicates<br/>refunded > paid > void > failed > pending<br/>5,043 → 5,000 + dedup_audit"]
        M["model.py: derive<br/>FX divide → amount_usd · MRR<br/>is_future_dated · is_revenue"]
    end

    subgraph Store["data/cloudnova.duckdb"]
        T1[("invoices<br/>5,000 rows")]
        T2[("dedup_audit<br/>43 rows")]
        V1["view: revenue_events<br/>paid + refunded, not future"]
        V2["view: accounts<br/>1 row per account_id<br/>latest-invoice attrs, MRR, churn"]
    end

    subgraph Agent["app/agent — python -m app ask '...'"]
        Q["Question<br/>(empty / >500 chars rejected)"]
        P["prompt.py + schema_context.py<br/>schema dict + metric rules + few-shots"]
        LLM["Claude (claude-sonnet-5-5)<br/>structured JSON: sql | cannot_answer"]
        G["sql_guard.py<br/>1 SELECT/WITH · keyword + file-fn blocklist"]
        RO["read-only DuckDB connection<br/>external access off · 200-row cap"]
        OUT["CLI output<br/>question · SQL · rows · assumptions<br/>latency · tokens"]
        LOG[("logs/queries.jsonl")]
    end

    subgraph Evals["Verification"]
        PT["tests/ — python -m pytest<br/>98 offline DQ + guardrail tests"]
        REF["evals/reference.py<br/>independent pandas golden answers"]
        EV["python -m evals<br/>8 cases (E8 expected-fail)<br/>PASS / FAIL / XFAIL table"]
        CI["GitHub Action<br/>build · pytest · drift check · evals if key"]
    end

    BC --> SPECS
    SPECS -. drives .-> Pipeline
    SPECS -. drives .-> Agent
    CSV --> L --> X --> N --> D --> M
    M --> T1
    D --> T2
    T1 --> V1
    T1 --> V2
    V1 --> V2

    Q --> P --> LLM
    LLM -- "sql: null" --> OUT
    LLM -- sql --> G
    G -- rejected --> OUT
    G -- ok --> RO
    V1 --> RO
    V2 --> RO
    T1 --> RO
    RO -- "DuckDB error (1 retry)" --> LLM
    RO -- rows --> OUT
    OUT --> LOG

    T1 -. "reads cleaned table" .-> REF
    REF -- golden answers --> EV
    EV -. "asks the 8 questions" .-> Q
    PT --> CI
```

## Notes

- **The LLM writes SQL, never numbers.** Every figure comes from DuckDB, and the SQL is shown.
- **Business rules live in the views**, not the prompt. The prompt tells the model which view to
  use; `revenue_events` and `accounts` encode "only paid counts", refund netting, latest-invoice
  account attributes and future-date exclusion.
- **Two independent checks:** the pandas reference (`evals/reference.py`) recomputes every golden
  answer without the views or the LLM. An offline test asserts it agrees with the views.
- **Config:** every path, model name, date and FX rate comes from `app/config.py` (env / `.env`).
