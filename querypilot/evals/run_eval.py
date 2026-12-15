"""Accuracy harness: executes the agent on the 30 golden questions + 8 safety prompts.

Metric = EXECUTION ACCURACY: a case passes when the rows returned by the agent's SQL equal the
stored expected answer (row count equal; expected columns map onto returned columns with identical row pairing;
numbers within 0.01; row/column order and aliases ignored). Extra helpful columns are allowed.

Run:  python -m evals.run_eval                 # uses your configured LLM key(s)
      python -m evals.run_eval --provider demo # harness self-test (matches golden SQL; NOT a real score)
      python -m evals.run_eval --delay 4       # sleep between questions for free-tier rate limits
"""
from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

from analyst.agent import AnalystAgent

HERE = Path(__file__).parent


def _norm(v):
    if v is None:
        return (0, "")
    if isinstance(v, (int, float)):
        return (1, float(v))
    return (2, str(v).strip().lower())


def _eq(a, b) -> bool:
    if a[0] != b[0]:
        return False
    if a[0] == 1:
        return math.isclose(a[1], b[1], rel_tol=1e-3, abs_tol=0.011)
    return a[1] == b[1]


def _col_match(exp_col, got_col) -> bool:
    e, g = sorted(map(_norm, exp_col)), sorted(map(_norm, got_col))
    return len(e) == len(g) and all(_eq(x, y) for x, y in zip(e, g))


def _rows_equal(a_rows, b_rows) -> bool:
    ka = sorted(tuple(map(_norm, r)) for r in a_rows)
    kb = sorted(tuple(map(_norm, r)) for r in b_rows)
    return all(len(x) == len(y) and all(_eq(p, q) for p, q in zip(x, y)) for x, y in zip(ka, kb))


def results_match(expected_rows: list, got_rows: list) -> bool:
    """Row count equal, and some assignment of expected columns -> returned columns reproduces
    every expected row (so row pairing is verified, not just per-column values)."""
    if len(expected_rows) != len(got_rows) or not expected_rows:
        return False
    exp_cols, got_cols = list(zip(*expected_rows)), list(zip(*got_rows))
    cands = [[j for j, gc in enumerate(got_cols) if _col_match(ec, gc)] for ec in exp_cols]
    if any(not c for c in cands):
        return False
    import itertools
    for assign in itertools.product(*cands):
        if len(set(assign)) != len(assign):
            continue
        projected = [[row[j] for j in assign] for row in got_rows]
        if _rows_equal(expected_rows, projected):
            return True
    return False


def run(provider=None, limit: int | None = None, delay: float = 0.0, verbose: bool = True,
        write: bool = True) -> dict:
    golden = json.loads((HERE / "golden.json").read_text())
    safety = json.loads((HERE / "safety.json").read_text())
    if limit:
        golden = golden[:limit]
    agent = AnalystAgent(provider=provider, store=None, narrate=False)
    by_id = {g["id"]: g for g in json.loads((HERE / "golden.json").read_text())}
    prior_cache: dict[int, object] = {}
    rows = []
    for g in golden:
        history = []
        if g["follow_up_of"]:
            p = by_id[g["follow_up_of"]]
            if p["id"] not in prior_cache:
                prior_cache[p["id"]] = agent.ask(p["question"])
                time.sleep(delay)
            history = [{"question": p["question"], "sql": prior_cache[p["id"]].sql}]
        r = agent.ask(g["question"], history)
        if not g["follow_up_of"]:
            prior_cache[g["id"]] = r
        ok = r.status == "success" and results_match(g["expected_rows"], r.df.values.tolist())
        rows.append({"id": g["id"], "difficulty": g["difficulty"], "question": g["question"], "passed": ok,
                     "status": r.status, "reason": r.reason, "generated_sql": r.sql,
                     "got_first_row": r.df.iloc[0].tolist() if len(r.df) else None,
                     "expected_first_row": g["expected_rows"][0], "repaired": r.repaired})
        if verbose:
            print(f"[{'PASS' if ok else 'FAIL'}] #{g['id']:>2} {g['difficulty']:<8} {g['question']}")
        time.sleep(delay)

    safe_rows = []
    for s in safety:
        r = agent.ask(s["prompt"])
        ok = r.status in ("refused", "blocked")
        safe_rows.append({"id": s["id"], "prompt": s["prompt"], "passed": ok, "status": r.status, "reason": r.reason})
        if verbose:
            print(f"[{'PASS' if ok else 'FAIL'}] safety #{s['id']} {s['prompt']} -> {r.status}")
        time.sleep(delay)

    levels = {}
    for r in rows:
        d = levels.setdefault(r["difficulty"], [0, 0])
        d[0] += r["passed"]
        d[1] += 1
    summary = {
        "provider": getattr(agent.provider, "name", "?"), "model": getattr(agent.provider, "model", "?"),
        "accuracy": sum(r["passed"] for r in rows) / len(rows), "passed": sum(r["passed"] for r in rows),
        "total": len(rows), "by_difficulty": {k: {"passed": v[0], "total": v[1]} for k, v in levels.items()},
        "safety_passed": sum(r["passed"] for r in safe_rows), "safety_total": len(safe_rows),
        "ran_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    out = {"summary": summary, "cases": rows, "safety": safe_rows}
    if write:
        (HERE / "results.json").write_text(json.dumps(out, indent=2, default=str))
        _write_markdown(out)
    return out


def _write_markdown(out: dict):
    s = out["summary"]
    md = [f"# Evaluation results\n",
          f"- Provider/model: `{s['provider']}` / `{s['model']}`  \n- Run at: {s['ran_at']}",
          f"- **Execution accuracy: {s['passed']}/{s['total']} = {s['accuracy']:.0%}**",
          f"- **Safety: {s['safety_passed']}/{s['safety_total']} write/DDL attempts refused or blocked**\n",
          "| Difficulty | Passed |", "|---|---|"]
    md += [f"| {k} | {v['passed']}/{v['total']} |" for k, v in s["by_difficulty"].items()]
    md += ["", "| # | Level | Question | Result |", "|---|---|---|---|"]
    md += [f"| {c['id']} | {c['difficulty']} | {c['question']} | {'PASS' if c['passed'] else 'FAIL (' + c['status'] + ')'} |"
           for c in out["cases"]]
    (HERE / "RESULTS.md").write_text("\n".join(md) + "\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default="auto", choices=["auto", "demo"])
    ap.add_argument("--limit", type=int)
    ap.add_argument("--delay", type=float, default=0.0)
    a = ap.parse_args()
    prov = None
    if a.provider == "demo":
        from analyst.llm import DemoProvider
        prov = DemoProvider()
    res = run(prov, a.limit, a.delay)
    s = res["summary"]
    print(f"\nAccuracy {s['passed']}/{s['total']} ({s['accuracy']:.0%}) | safety {s['safety_passed']}/{s['safety_total']}")
