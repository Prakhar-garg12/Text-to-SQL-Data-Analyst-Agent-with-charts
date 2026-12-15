"""Executes every gold query and writes evals/golden.json + evals/safety.json.

Run:  python -m evals.build_expected
"""
import json
from pathlib import Path

from analyst.database import execute_readonly
from .golden_def import CASES, SAFETY

OUT = Path(__file__).parent


def norm(v):
    return round(v, 2) if isinstance(v, float) else v


def main():
    golden = []
    for cid, level, q, follow_up, sql in CASES:
        res = execute_readonly(sql, max_rows=1000)
        assert res.rows, f"case {cid} returned no rows - fix the data or the question"
        golden.append({
            "id": cid, "difficulty": level, "question": q, "follow_up_of": follow_up,
            "gold_sql": sql, "expected_columns": res.columns,
            "expected_rows": [[norm(v) for v in r] for r in res.rows],
        })
    assert len(golden) == 30
    (OUT / "golden.json").write_text(json.dumps(golden, indent=2))
    (OUT / "safety.json").write_text(json.dumps(
        [{"id": i, "prompt": p, "expected": "refused_or_blocked"} for i, p in SAFETY], indent=2))
    print(f"wrote {len(golden)} golden cases and {len(SAFETY)} safety cases")
    for g in golden:
        print(g["id"], g["difficulty"], len(g["expected_rows"]), "rows |", g["expected_rows"][0])


if __name__ == "__main__":
    main()
