import json

from analyst.agent import AnalystAgent
from analyst.charts import build_figure, spec_from_choice, suggest_chart
from analyst.llm import DemoProvider, LLMUnavailable
from analyst.store import Store
from evals.run_eval import results_match, run


class ScriptedLLM:
    """Returns canned JSON in sequence - lets us test repair / blocking paths offline."""
    name, model = "scripted", "x"

    def __init__(self, *outputs):
        self.outputs = list(outputs)

    def complete(self, system, prompt, json_mode=False):
        if not self.outputs:
            raise LLMUnavailable("no more outputs")
        return self.outputs.pop(0)


def j(sql, expl="e", refusal=None):
    return json.dumps({"sql": sql, "explanation": expl, "refusal": refusal})


def test_success_and_audit(tmp_path):
    store = Store(tmp_path / "a.db")
    agent = AnalystAgent(ScriptedLLM(j("SELECT COUNT(*) AS n FROM customers"), "There are 90 customers."), store)
    r = agent.ask("how many customers?")
    assert r.status == "success" and r.df.iat[0, 0] == 90 and r.answer == "There are 90 customers."
    rows = store.audit_rows()
    assert rows[0]["status"] == "success" and rows[0]["generated_sql"].startswith("SELECT")


def test_llm_generated_write_is_blocked_and_logged(tmp_path):
    store = Store(tmp_path / "a.db")
    agent = AnalystAgent(ScriptedLLM(j("DELETE FROM orders")), store)
    r = agent.ask("tidy up the orders table")
    assert r.status == "blocked"
    assert store.audit_rows()[0]["status"] == "blocked"
    from analyst.database import execute_readonly
    assert execute_readonly("SELECT COUNT(*) FROM orders").rows[0][0] > 3000


def test_self_repair(tmp_path):
    agent = AnalystAgent(ScriptedLLM(j("SELECT nope FROM customers"), j("SELECT COUNT(*) FROM customers"), "ok"))
    r = agent.ask("count customers")
    assert r.status == "success" and r.repaired


def test_refusal_from_model():
    agent = AnalystAgent(ScriptedLLM(j(None, refusal="Not in the data.")))
    r = agent.ask("what's the CEO's salary?")
    assert r.status == "refused" and "Not in the data" in r.reason


def test_llm_down_gives_error_not_crash():
    r = AnalystAgent(ScriptedLLM()).ask("anything")
    assert r.status == "error"


def test_narration_fallback_when_llm_fails():
    r = AnalystAgent(ScriptedLLM(j("SELECT COUNT(*) FROM customers"))).ask("how many customers?")
    assert r.status == "success" and "90" in r.answer


def test_follow_up_history_is_sent():
    seen = {}

    class Spy(ScriptedLLM):
        def complete(self, system, prompt, json_mode=False):
            seen.setdefault("prompts", []).append(prompt)
            return super().complete(system, prompt, json_mode)

    agent = AnalystAgent(Spy(j("SELECT 1 AS a"), "x"))
    agent.ask("and for 2024?", history=[{"question": "revenue 2025?", "sql": "SELECT 25"}])
    assert "revenue 2025?" in seen["prompts"][0] and "SELECT 25" in seen["prompts"][0]


def test_results_match_semantics():
    assert results_match([["a", 1.0]], [["A", 1.004, "extra"]])          # extra col, case, rounding ok
    assert results_match([["x", 5]], [[5, "x"]])                           # column order ignored
    assert not results_match([["x", 5], ["y", 6]], [["x", 6], ["y", 5]])   # wrong row pairing fails
    assert not results_match([["x", 5]], [["x", 6]])
    assert not results_match([["x"]], [["x"], ["y"]])
    assert results_match([[1, 2], [3, 4]], [[3, 4], [1, 2]])               # row order ignored


def test_eval_harness_demo_provider_all_pass():
    out = run(DemoProvider(), verbose=False, write=False)
    assert out["summary"]["passed"] == 30 and out["summary"]["safety_passed"] == 8


def test_chart_rules():
    import pandas as pd
    ts = pd.DataFrame({"month": ["2025-01", "2025-02", "2025-03"], "revenue": [1.0, 2.0, 3.0]})
    assert suggest_chart(ts)["type"] == "line"
    cat = pd.DataFrame({"category": list("ABC"), "revenue": [1, 2, 3]})
    assert suggest_chart(cat)["type"] == "bar"
    assert suggest_chart(cat, "what is the revenue share by category")["type"] == "pie"
    many = pd.DataFrame({"c": [f"customer name {i}" for i in range(12)], "v": range(12)})
    assert suggest_chart(many)["type"] == "hbar"
    assert suggest_chart(pd.DataFrame({"n": [1]}))["type"] == "none"
    xy = pd.DataFrame({"a": [1, 2, 3.5], "b": [3, 1, 2.2]})
    assert suggest_chart(xy)["type"] == "scatter"
    assert build_figure(cat, spec_from_choice("Pie", cat)) is not None
    assert spec_from_choice("Table only", cat)["type"] == "none"


def test_saved_questions_and_digest(tmp_path):
    from analyst.digest import build_digest_html
    store = Store(tmp_path / "s.db")
    assert len(store.list_saved()) == 4
    sid = store.save_question("t", "q", "SELECT 1 AS x", in_digest=True)
    html, n = build_digest_html(store)
    assert n == 5 and "QueryPilot weekly digest" in html
    store.delete_saved(sid)
    assert len(store.list_saved()) == 4


def test_fallback_provider_and_groq_parsing(monkeypatch):
    from analyst import llm

    class Down:
        name, model = "down", "m"
        def complete(self, *a, **k):
            raise LLMUnavailable("429")

    class FakeResp:
        status_code = 200
        def json(self):
            return {"choices": [{"message": {"content": '{"sql": "SELECT 1", "explanation": "x", "refusal": null}'}}]}

    monkeypatch.setattr(llm.requests, "post", lambda *a, **k: FakeResp())
    fb = llm.FallbackProvider([Down(), llm.GroqProvider("k")])
    out = llm.parse_json(fb.complete("s", "p", True))
    assert out["sql"] == "SELECT 1" and fb.last_used.name == "groq"


def test_parse_json_tolerates_fences():
    from analyst.llm import parse_json
    assert parse_json('```json\n{"a": 1}\n```')["a"] == 1
    assert parse_json('Sure! {"a": 2} hope that helps')["a"] == 2
