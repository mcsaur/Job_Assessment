"""NL->SQL eval harness: `python -m evals`. Implements 04-evals 'Output'.

Runs each question in cases.yaml through the real agent, compares to the committed golden value.
Exit 0 if every non-xfail case passes, else 1. Exit 2 if no API key.
"""
from __future__ import annotations

import logging
import sys

import yaml

from app.agent.ask import MISSING_KEY_MSG, answer_question, ensure_db, log_answer, make_client
from app.config import get_settings
from evals.compare import compare, status
from evals.reference import CASES_PATH


def _short(v: object, n: int) -> str:
    s = ",".join(map(str, v)) if isinstance(v, list) else str(v)
    return s if len(s) <= n else s[: n - 1] + "…"


def main() -> int:
    logging.basicConfig(level=logging.WARNING)
    settings = get_settings()
    if not settings.anthropic_api_key:
        print(MISSING_KEY_MSG)
        return 2
    ensure_db(settings)
    client = make_client(settings)
    cases = yaml.safe_load(CASES_PATH.read_text(encoding="utf-8"))["cases"]

    header = f"{'ID':<3} | {'question':<44} | {'expected':<22} | {'actual':<22} | {'status':<6} | latency"
    print(header)
    print("-" * len(header))
    counts: dict[str, int] = {}
    tokens_in = tokens_out = 0
    for case in cases:
        ans = answer_question(case["question"], settings, client)
        log_answer(ans, settings)
        tokens_in += ans.input_tokens
        tokens_out += ans.output_tokens
        if ans.error:
            passed, actual = False, f"ERROR: {ans.error}"
        else:
            result = (ans.columns, ans.rows) if ans.sql else None
            passed, actual = compare(case, ans.sql is None, result)
        st = status(passed, bool(case.get("expected_fail")))
        counts[st] = counts.get(st, 0) + 1
        exp = "sql: null" if case["type"] == "cannot_answer" else case["expected"]
        print(f"{case['id']:<3} | {_short(case['question'], 44):<44} | {_short(exp, 22):<22} | "
              f"{_short(actual, 22):<22} | {st:<6} | {ans.latency_ms} ms")
        if st == "FAIL" and ans.sql:
            print("      SQL: " + " ".join(ans.sql.split()))

    summary = ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))
    print(f"\n{summary} — {len(cases)} cases, {tokens_in}/{tokens_out} tokens, model {settings.llm_model}")
    return 0 if counts.get("FAIL", 0) == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
