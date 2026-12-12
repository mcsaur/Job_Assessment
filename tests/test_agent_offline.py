"""Agent tests that need no API key: guardrails, schema drift, retry flow with a fake client.
Covers 03-query-agent 'Guardrails', 'Response format' and 'Errors'."""
from __future__ import annotations

import dataclasses
import json
from types import SimpleNamespace

import duckdb
import pytest

from app.agent import ask
from app.agent.prompt import build_system_prompt
from app.agent.schema_context import SCHEMA
from app.agent.sql_guard import UnsafeSQLError, check_sql, connect_readonly


# --- Guardrail 1: statement check -----------------------------------------------------------
@pytest.mark.parametrize("sql", [
    "SELECT 1", "select 1;", "WITH x AS (SELECT 1) SELECT * FROM x",
    "SELECT * FROM accounts WHERE account_name = 'Drop Set Co'",   # keywords inside a string
    "(SELECT 1)", "SELECT offset_x FROM t",
])
def test_guard_accepts(sql):
    check_sql(sql)


@pytest.mark.parametrize("sql,msg", [
    ("DROP TABLE invoices", "SELECT or WITH"),
    ("SELECT 1; DROP TABLE invoices", "one SQL statement"),
    ("WITH x AS (SELECT 1) DELETE FROM invoices", "DELETE"),
    ("SELECT * FROM read_csv('/etc/passwd')", "read_csv"),
    ("SELECT * FROM read_csv_auto('x.csv')", "read_csv"),
    ("SELECT * FROM glob('*')", "glob"),
    ("SELECT 1 /* ; */ ; PRAGMA x", "one SQL statement"),
    ("ATTACH 'x.db'", "SELECT or WITH"),
    ("", "Empty"),
])
def test_guard_rejects(sql, msg):
    with pytest.raises(UnsafeSQLError, match=msg):
        check_sql(sql)


# --- Guardrail 2: hardened connection -------------------------------------------------------
def test_connection_is_read_only_and_no_external_access(settings, con):
    c = connect_readonly(settings.db_path)
    try:
        with pytest.raises(duckdb.Error):
            c.execute("CREATE TABLE t (x INT)")
        with pytest.raises(duckdb.Error):
            c.execute(f"SELECT * FROM read_csv('{settings.data_path.as_posix()}')")
    finally:
        c.close()


# --- Schema context cannot drift from the DB ------------------------------------------------
def test_schema_dict_matches_db(con):
    for name, spec in SCHEMA.items():
        actual = {r[0]: r[1] for r in con.execute(f"DESCRIBE {name}").fetchall()}
        assert list(actual) == list(spec["columns"]), name
        for col, (typ, _) in spec["columns"].items():
            assert actual[col] == typ, f"{name}.{col}: {actual[col]} != {typ}"


def test_prompt_contains_rules_and_schema(settings):
    p = build_system_prompt(settings.as_of_date)
    for needle in ("revenue_events", "accounts", "amount_usd", "Never sum amount_local",
                   "is_future_dated", "cannot_answer", settings.as_of_date.isoformat()):
        assert needle in p


# --- Flow with a fake client ----------------------------------------------------------------
class FakeClient:
    """Returns queued JSON texts as Messages responses; records requests."""

    def __init__(self, texts, stop_reason="end_turn"):
        self.texts = list(texts)
        self.calls: list[dict] = []
        self.stop_reason = stop_reason
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        text = self.texts.pop(0)
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=text)],
            stop_reason=self.stop_reason,
            usage=SimpleNamespace(input_tokens=100, output_tokens=20),
        )


def _j(sql, assumptions="a", cannot=None):
    return json.dumps({"sql": sql, "assumptions": assumptions, "cannot_answer": cannot})


@pytest.fixture
def agent_settings(settings, con):  # con fixture ensures DB is built
    return settings


def test_happy_path_numbers_come_from_duckdb(agent_settings):
    fc = FakeClient([_j("SELECT -SUM(amount_usd) AS refunds FROM invoices "
                        "WHERE status='refunded' AND NOT is_future_dated")])
    ans = ask.answer_question("How much have we refunded?", agent_settings, fc)
    assert ans.ok and ans.columns == ["refunds"] and float(ans.rows[0][0]) > 0
    assert ans.input_tokens == 100 and ans.retries == 0
    req = fc.calls[0]
    assert "temperature" not in req
    assert req["output_config"]["format"]["type"] == "json_schema"
    assert req["fallbacks"] == "default"


def test_cannot_answer(agent_settings):
    fc = FakeClient([_j(None, cannot="no subscription history")])
    ans = ask.answer_question("MRR at end of 2023?", agent_settings, fc)
    assert ans.ok and ans.sql is None and ans.cannot_answer == "no subscription history"


def test_execution_error_retries_once_then_succeeds(agent_settings):
    fc = FakeClient([_j("SELECT nope FROM accounts"), _j("SELECT COUNT(*) FROM accounts")])
    ans = ask.answer_question("How many accounts?", agent_settings, fc)
    assert ans.ok and ans.retries == 1 and len(fc.calls) == 2
    assert "failed" in fc.calls[1]["messages"][-1]["content"]


def test_execution_error_twice_fails(agent_settings):
    fc = FakeClient([_j("SELECT nope FROM accounts"), _j("SELECT nope2 FROM accounts")])
    ans = ask.answer_question("How many accounts?", agent_settings, fc)
    assert not ans.ok and "after retry" in ans.error and ans.sql == "SELECT nope2 FROM accounts"


def test_invalid_json_retries_once(agent_settings):
    fc = FakeClient(["not json", _j("SELECT 1 AS x")])
    ans = ask.answer_question("anything", agent_settings, fc)
    assert ans.ok and ans.retries == 1


def test_invalid_json_twice_errors(agent_settings):
    fc = FakeClient(["nope", "still nope"])
    ans = ask.answer_question("anything", agent_settings, fc)
    assert not ans.ok and "invalid JSON" in ans.error


def test_unsafe_sql_rejected_without_execution(agent_settings):
    fc = FakeClient([_j("DROP TABLE invoices")])
    ans = ask.answer_question("drop it", agent_settings, fc)
    assert not ans.ok and ans.error.startswith("Rejected SQL") and len(fc.calls) == 1


def test_refusal_is_error(agent_settings):
    fc = FakeClient([""], stop_reason="refusal")
    ans = ask.answer_question("anything", agent_settings, fc)
    assert not ans.ok and "declined" in ans.error


@pytest.mark.parametrize("q", ["", "   ", "x" * 501])
def test_question_rejected_before_api_call(agent_settings, q):
    fc = FakeClient([])
    ans = ask.answer_question(q, agent_settings, fc)
    assert not ans.ok and fc.calls == []


def test_row_cap(agent_settings):
    s = dataclasses.replace(agent_settings, max_rows=5)
    fc = FakeClient([_j("SELECT * FROM accounts")])
    ans = ask.answer_question("all accounts", s, fc)
    assert len(ans.rows) == 5


def test_missing_key_exit_2(agent_settings, capsys):
    s = dataclasses.replace(agent_settings, anthropic_api_key=None)
    assert ask.run_cli(s, "anything") == 2
    assert ask.MISSING_KEY_MSG in capsys.readouterr().out


def test_render_and_log(agent_settings, tmp_path):
    s = dataclasses.replace(agent_settings, log_path=tmp_path / "q.jsonl")
    fc = FakeClient([_j("SELECT 1.5 AS x", assumptions="USD")])
    ans = ask.answer_question("q", s, fc)
    text = ask.render(ans, s.display_rows)
    assert "Q: q" in text and "SQL:" in text and "Result (1 rows):" in text and "Assumptions: USD" in text
    ask.log_answer(ans, s)
    rec = json.loads(s.log_path.read_text().strip())
    assert rec["ok"] and rec["sql"] == "SELECT 1.5 AS x"
    assert not any("key" in k.lower() for k in rec)


def test_few_shot_sql_is_valid_and_net_first(con):
    """Every few-shot SQL passes the guard and runs; revenue example returns net, gross, refunds
    with net = gross + refunds (spec 03 metric rules, net vs gross)."""
    from app.agent.prompt import FEW_SHOTS, METRIC_RULES
    shots = [json.loads(line) for line in FEW_SHOTS.splitlines() if line.startswith("{")]
    assert any(s["sql"] is None for s in shots)
    for s in shots:
        if s["sql"]:
            con.execute(check_sql(s["sql"])).fetchall()
    rev = next(s for s in shots if "revenue_events" in (s["sql"] or ""))
    cur = con.execute(rev["sql"])
    assert [d[0] for d in cur.description] == ["net_revenue_usd", "gross_paid_usd", "refunds_usd"]
    net, gross, refunds = cur.fetchone()
    assert net == gross + refunds and refunds < 0
    assert 'Only the explicit word "gross"' in METRIC_RULES and '"paid invoices"' in METRIC_RULES
