"""Question -> SQL -> DuckDB result. Implements 03-query-agent (LLM call, guardrails, CLI,
errors, observability).

The LLM writes SQL; every number shown comes from DuckDB.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol

from app.agent.prompt import RESPONSE_SCHEMA, build_system_prompt
from app.agent.sql_guard import UnsafeSQLError, check_sql, connect_readonly, run_query
from app.config import Settings

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
MISSING_KEY_MSG = "Set ANTHROPIC_API_KEY in .env (see .env.example)"


class LLMError(RuntimeError):
    """The model could not produce a usable response."""


@dataclass
class Answer:
    question: str
    sql: str | None = None
    columns: list[str] = field(default_factory=list)
    rows: list[tuple] = field(default_factory=list)
    assumptions: str = ""
    cannot_answer: str | None = None
    error: str | None = None
    retries: int = 0
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def ok(self) -> bool:
        return self.error is None


class MessagesClient(Protocol):
    """The slice of anthropic.Anthropic we use; lets tests inject a fake."""
    beta: Any


# --- LLM ------------------------------------------------------------------------------------
def call_llm(client: MessagesClient, settings: Settings, system: str,
             messages: list[dict]) -> tuple[str, int, int]:
    """One Messages API call. Returns (response text, input_tokens, output_tokens).

    No temperature (03: rejected by the model); structured output enforces the JSON shape."""
    resp = client.beta.messages.create(
        model=settings.llm_model,
        max_tokens=settings.llm_max_tokens,
        system=system,
        messages=messages,
        output_config={
            "effort": settings.llm_effort,
            "format": {"type": "json_schema", "schema": RESPONSE_SCHEMA},
        },
        betas=[FALLBACK_BETA],
        fallbacks="default",
    )
    usage = resp.usage
    in_tok, out_tok = int(usage.input_tokens or 0), int(usage.output_tokens or 0)
    if resp.stop_reason == "refusal":
        raise LLMError("The model declined to answer this question.")
    if resp.stop_reason == "max_tokens":
        raise LLMError("The model ran out of tokens before finishing (raise LLM_MAX_TOKENS).")
    text = "".join(b.text for b in resp.content if getattr(b, "type", None) == "text")
    return text, in_tok, out_tok


def parse_response(text: str) -> dict:
    """Parse and shape-check the model's JSON. Raises ValueError on a bad shape."""
    data = json.loads(text)
    if not isinstance(data, dict) or "sql" not in data:
        raise ValueError("Response must be a JSON object with an 'sql' key.")
    if data["sql"] is None and not data.get("cannot_answer"):
        raise ValueError("sql is null but cannot_answer is empty.")
    return data


# --- Orchestration --------------------------------------------------------------------------
def answer_question(question: str, settings: Settings, client: MessagesClient,
                    con=None) -> Answer:
    """Full flow with the spec-03 retries: one JSON retry, one execution-error retry."""
    ans = Answer(question=question)
    q = (question or "").strip()
    if not q:
        ans.error = "Empty question."
        return ans
    if len(q) > settings.max_question_chars:
        ans.error = f"Question too long ({len(q)} > {settings.max_question_chars} chars)."
        return ans

    t0 = time.perf_counter()
    system = build_system_prompt(settings.as_of_date)
    messages: list[dict] = [{"role": "user", "content": q}]
    own_con = con is None
    con = con or connect_readonly(settings.db_path)
    json_retry_used = exec_retry_used = False
    try:
        while True:
            text, i, o = call_llm(client, settings, system, messages)
            ans.input_tokens += i
            ans.output_tokens += o
            try:
                data = parse_response(text)
            except (ValueError, json.JSONDecodeError) as exc:
                if json_retry_used:
                    raise LLMError(f"Model returned invalid JSON twice: {exc}") from exc
                json_retry_used = True
                ans.retries += 1
                messages += [{"role": "assistant", "content": text or "(empty)"},
                             {"role": "user", "content": f"That was not valid per the response "
                              f"format ({exc}). Reply with the JSON object only."}]
                continue

            ans.assumptions = data.get("assumptions") or ""
            if data["sql"] is None:
                ans.cannot_answer = data.get("cannot_answer")
                return ans
            ans.sql = data["sql"]
            try:
                stmt = check_sql(ans.sql)
            except UnsafeSQLError as exc:
                ans.error = f"Rejected SQL: {exc}"  # 03 Guardrail 1: no execution, no retry
                return ans
            try:
                ans.columns, ans.rows = run_query(con, stmt, settings.max_rows)
                return ans
            except Exception as exc:  # duckdb.Error and friends
                if exec_retry_used:
                    ans.error = f"SQL failed after retry: {exc}"
                    return ans
                exec_retry_used = True
                ans.retries += 1
                messages += [{"role": "assistant", "content": text},
                             {"role": "user", "content": f"Running that SQL in DuckDB failed:\n"
                              f"{exc}\nFix the query and reply with the JSON object only."}]
    except LLMError as exc:
        ans.error = str(exc)
        return ans
    finally:
        ans.latency_ms = int((time.perf_counter() - t0) * 1000)
        if own_con:
            con.close()


# --- Observability --------------------------------------------------------------------------
def log_answer(ans: Answer, settings: Settings) -> None:
    """Append one JSON line per question to LOG_PATH (03 Observability). Never logs the key."""
    settings.log_path.parent.mkdir(parents=True, exist_ok=True)
    rec = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "question": ans.question, "sql": ans.sql,
        "ok": ans.ok, "error": ans.error, "cannot_answer": ans.cannot_answer,
        "retries": ans.retries, "latency_ms": ans.latency_ms,
        "input_tokens": ans.input_tokens, "output_tokens": ans.output_tokens,
        "model": settings.llm_model,
    }
    with settings.log_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")


# --- CLI rendering --------------------------------------------------------------------------
def _fmt(v: object) -> str:
    if isinstance(v, float):
        return f"{v:,.2f}"
    if v is None:
        return "NULL"
    return str(v)


def render(ans: Answer, display_rows: int) -> str:
    """Format per 03 'Output format'."""
    out = [f"Q: {ans.question}"]
    if ans.sql:
        out.append("SQL:")
        out += ["  " + line for line in ans.sql.strip().splitlines()]
    if ans.cannot_answer:
        out.append(f"Cannot answer: {ans.cannot_answer}")
    elif ans.error:
        out.append(f"Error: {ans.error}")
    else:
        out.append(f"Result ({len(ans.rows)} rows):")
        table = [ans.columns] + [[_fmt(v) for v in r] for r in ans.rows[:display_rows]]
        widths = [max(len(str(row[i])) for row in table) for i in range(len(ans.columns))]
        for j, row in enumerate(table):
            out.append("  " + " | ".join(str(c).ljust(w) for c, w in zip(row, widths)))
            if j == 0:
                out.append("  " + "-+-".join("-" * w for w in widths))
        if len(ans.rows) > display_rows:
            out.append(f"  ... {len(ans.rows) - display_rows} more rows")
    if ans.assumptions:
        out.append(f"Assumptions: {ans.assumptions}")
    out.append(f"({ans.latency_ms} ms, {ans.input_tokens}/{ans.output_tokens} tokens)")
    return "\n".join(out)


def make_client(settings: Settings) -> MessagesClient:
    import anthropic  # noqa: PLC0415
    return anthropic.Anthropic(api_key=settings.anthropic_api_key)


def ensure_db(settings: Settings) -> None:
    """Build the DB if missing, logging that it did so (03 Errors)."""
    if not settings.db_path.exists():
        from app.pipeline.model import build  # noqa: PLC0415
        log.info("Database %s missing; building it now.", settings.db_path)
        build(settings)


def run_cli(settings: Settings, question: str | None) -> int:
    """`ask` (question given) or interactive mode (question None). Returns exit code."""
    if not settings.anthropic_api_key:
        print(MISSING_KEY_MSG)
        return 2
    ensure_db(settings)
    client = make_client(settings)

    def _one(q: str) -> Answer:
        ans = answer_question(q, settings, client)
        log_answer(ans, settings)
        print(render(ans, settings.display_rows))
        return ans

    if question is not None:
        return 0 if _one(question).ok else 1

    print("CloudNova revenue Q&A. Blank line or 'exit' to quit.")
    while True:
        try:
            q = input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not q or q.lower() in ("exit", "quit"):
            return 0
        _one(q)
