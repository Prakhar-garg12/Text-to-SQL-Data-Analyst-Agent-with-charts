"""Scheduled report digest (SIMULATED delivery).

Runs every saved question flagged `in_digest` through the SAME guarded executor, builds an HTML
digest, writes it to ./digests/ and prints the 'email' that would have been sent.
Wire it to cron / GitHub Actions (see .github/workflows/digest.yml) for a real schedule.

Run:  python -m analyst.digest
"""
from __future__ import annotations

import datetime as dt
import html

import pandas as pd

from . import config
from .agent import template_answer
from .charts import build_figure, suggest_chart
from .database import GuardrailViolation, QueryError, QueryTimeout, execute_readonly
from .store import Store


def build_digest_html(store: Store, db_path=None, recipient: str = "team@example.com") -> tuple[str, int]:
    saved = [s for s in store.list_saved() if s["in_digest"]]
    today = dt.date.today().isoformat()
    parts = [f"""<html><head><meta charset='utf-8'><style>
      body{{font-family:Inter,Arial,sans-serif;max-width:820px;margin:24px auto;color:#1f2937}}
      h1{{margin-bottom:0}} .sub{{color:#6b7280;margin-top:4px}}
      .card{{border:1px solid #e5e7eb;border-radius:12px;padding:16px 20px;margin:18px 0}}
      table{{border-collapse:collapse;width:100%;font-size:14px}}
      th,td{{border-bottom:1px solid #eee;padding:6px 8px;text-align:left}} th{{background:#f9fafb}}
      .err{{color:#b91c1c}}</style></head><body>
      <h1>QueryPilot weekly digest</h1>
      <p class='sub'>{today} &middot; to: {html.escape(recipient)} &middot; {len(saved)} saved questions (simulated email)</p>"""]
    first_chart = True
    for s in saved:
        parts.append(f"<div class='card'><h3>{html.escape(s['title'])}</h3><p class='sub'>{html.escape(s['question'])}</p>")
        try:
            res = execute_readonly(s["sql"], db_path)
            df = pd.DataFrame(res.rows, columns=res.columns)
            parts.append(f"<p>{template_answer(s['question'], df, res.truncated).replace('**', '')}</p>")
            fig = build_figure(df, suggest_chart(df, s["question"]), "")
            if fig is not None:
                fig.update_layout(height=320)
                parts.append(fig.to_html(full_html=False, include_plotlyjs="cdn" if first_chart else False))
                first_chart = False
            parts.append(df.head(10).to_html(index=False, border=0))
        except (GuardrailViolation, QueryError, QueryTimeout) as e:
            parts.append(f"<p class='err'>Could not run this query: {html.escape(str(e))}</p>")
        parts.append("</div>")
    parts.append("</body></html>")
    return "\n".join(parts), len(saved)


def write_digest(store: Store | None = None, db_path=None) -> str:
    store = store or Store()
    body, n = build_digest_html(store, db_path)
    config.DIGEST_DIR.mkdir(exist_ok=True)
    path = config.DIGEST_DIR / f"digest-{dt.date.today().isoformat()}.html"
    path.write_text(body, encoding="utf-8")
    print(f"[simulated email] To: team@example.com | Subject: QueryPilot digest ({n} reports) | Attachment: {path}")
    return str(path)


if __name__ == "__main__":
    write_digest()
