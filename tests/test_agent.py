import json
import os

import pytest

os.environ.setdefault("AWS_DEFAULT_REGION", "eu-central-1")

import tools as T  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402


@pytest.mark.parametrize("sql", [
    "SELECT 1", "with a as (select 1) select * from a", "  -- note\nSELECT run_id FROM runs;",
    "SELECT * FROM runs WHERE report_text LIKE '%created%'",  # keyword inside a word is fine
])
def test_sql_allowed(sql):
    T.check_sql(sql)


@pytest.mark.parametrize("sql", [
    "DROP TABLE runs", "SELECT 1; DROP TABLE runs", "INSERT INTO runs VALUES (1)",
    "CREATE TABLE x AS SELECT 1", "UNLOAD (SELECT 1) TO 's3://x/'", "/* hi */ delete from runs",
    "MSCK REPAIR TABLE runs", "SELECT 1 /* ; */ ; SELECT 2",
])
def test_sql_rejected(sql):
    with pytest.raises(T.SqlRejected):
        T.check_sql(sql)


class FakeLLM:
    """Stands in for ChatBedrockConverse: returns scripted AI messages."""

    def __init__(self, script):
        self.script, self.seen = list(script), []

    def bind_tools(self, tools):
        return self

    def invoke(self, msgs):
        self.seen.append(msgs[-1])
        return self.script.pop(0)


def test_agent_loop_runs_tools_and_answers(monkeypatch):
    import app
    calls = []
    monkeypatch.setattr(T, "run_sql", lambda q, **k: calls.append(q) or {"columns": ["n"], "rows": [["500"]]})
    fake = FakeLLM([
        AIMessage("", tool_calls=[{"name": "sql", "args": {"query": "SELECT count(*) AS n FROM runs"}, "id": "t1"}],
                  usage_metadata={"input_tokens": 1000, "output_tokens": 20, "total_tokens": 1020}),
        AIMessage("There are 500 runs.", usage_metadata={"input_tokens": 1100, "output_tokens": 10,
                                                         "total_tokens": 1110}),
    ])
    monkeypatch.setattr(app, "ChatBedrockConverse", lambda **kw: fake)
    res = app.answer("How many runs?")
    assert res["answer"] == "There are 500 runs."
    assert calls == ["SELECT count(*) AS n FROM runs"]
    assert res["usage"]["input_tokens"] == 2100 and res["usage"]["usd_estimate"] > 0
    assert "500" in fake.seen[-1].content  # the tool result went back to the model


def test_agent_stops_at_tool_limit(monkeypatch):
    import app
    monkeypatch.setattr(T, "run_sql", lambda q, **k: {"columns": [], "rows": []})
    loop = AIMessage("", tool_calls=[{"name": "sql", "args": {"query": "SELECT 1"}, "id": "t"}])
    monkeypatch.setattr(app, "ChatBedrockConverse", lambda **kw: FakeLLM([loop] * 20 + [AIMessage("done")]))
    res = app.answer("loop forever")
    assert len(res["tool_calls"]) <= app.MAX_TOOL_CALLS + 3
    assert any("limit" in c["result_preview"] for c in res["tool_calls"])


def test_handler_reads_function_url_event(monkeypatch):
    import app
    monkeypatch.setattr(app, "answer", lambda q: {"answer": q.upper()})
    out = app.handler({"body": json.dumps({"question": "hi"}), "isBase64Encoded": False}, None)
    assert out["statusCode"] == 200 and json.loads(out["body"])["answer"] == "HI"
    assert app.handler({"body": "{}"}, None)["statusCode"] == 400


def test_eval_scoring():
    from eval_agent import passes
    case = {"contains": ["Logo_svg_white"], "numbers": [33, 4.922]}
    assert passes("The largest error is in Logo_svg_white run 33: 4.92 mm.", case)
    assert not passes("The largest error is in Logo_svg_white run 34: 4.92 mm.", case)
    assert not passes("Run 33 has 4.922 mm.", case)
