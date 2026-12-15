"""QueryPilot - ask your database in plain English. Safe, read-only, audited."""
import os
import sqlite3
import uuid
from pathlib import Path

import pandas as pd
import streamlit as st

# Streamlit Cloud / HF Spaces: copy secrets into env vars before the analyst package reads them.
try:
    for _k in ("GEMINI_API_KEY", "GROQ_API_KEY", "GEMINI_MODEL", "GROQ_MODEL"):
        if _k in st.secrets and not os.getenv(_k):
            os.environ[_k] = str(st.secrets[_k])
except Exception:
    pass

from analyst import config
from analyst.agent import AnalystAgent
from analyst.charts import CHART_TYPES, build_figure, spec_from_choice
from analyst.digest import build_digest_html
from analyst.schema import schema_overview
from analyst.store import Store
from data.seed_data import ensure_db

st.set_page_config(page_title="QueryPilot - Ask your data", page_icon="🧭", layout="wide")

SAMPLE_QUESTIONS = [
    "What was our total revenue in 2025?",
    "Show monthly revenue for 2025.",
    "Who are our top 5 customers by total revenue?",
    "What is the total revenue by product category?",
    "What was the year-over-year revenue growth percentage from 2024 to 2025?",
    "Which products have never been ordered?",
]


# ------------------------------------------------------------------ resources
@st.cache_resource
def get_store() -> Store:
    return Store()


@st.cache_resource
def get_agent() -> AnalystAgent:
    ensure_db(config.DB_PATH)
    return AnalystAgent(store=get_store())


@st.cache_data
def get_schema():
    c = sqlite3.connect(f"{Path(config.DB_PATH).resolve().as_uri()}?mode=ro", uri=True)
    try:
        return schema_overview(c)
    finally:
        c.close()


store, agent = get_store(), get_agent()
ss = st.session_state
ss.setdefault("messages", [])
ss.setdefault("session_id", uuid.uuid4().hex[:8])
ss.setdefault("pending", None)
ss.setdefault("digest_html", None)


def history_for_agent():
    out = [{"question": m["question"], "sql": m["resp"].sql}
           for m in ss.messages if m["role"] == "assistant" and m["resp"].status == "success"]
    return out[-config.HISTORY_TURNS:]


# -------------------------------------------------------------------- sidebar
with st.sidebar:
    st.title("🧭 QueryPilot")
    st.caption("Ask your database in plain English. Read-only by design.")
    prov = agent.provider
    if prov.name == "demo":
        st.warning("**Demo mode** - no LLM key found. Only the built-in sample questions work. "
                   "Set `GEMINI_API_KEY` (free) to ask anything.", icon="⚠️")
    else:
        st.success(f"LLM: `{prov.name}` · `{prov.model}`", icon="✅")
    agent.narrate = st.toggle("LLM answer narration", value=True,
                              help="Off = saves free-tier quota; answers use a template instead.")

    st.divider()
    st.subheader("Try asking")
    for q in SAMPLE_QUESTIONS:
        if st.button(q, key=f"sample_{q}", use_container_width=True):
            ss.pending = q

    st.divider()
    st.subheader("⭐ Saved questions")
    saved = store.list_saved()
    for s in saved:
        c1, c2 = st.columns([5, 1])
        if c1.button(f"▶ {s['title']}", key=f"run_saved_{s['id']}", use_container_width=True):
            ss.pending = ("__saved__", s["id"])
        if c2.button("🗑", key=f"del_saved_{s['id']}", help="Delete"):
            store.delete_saved(s["id"])
            st.rerun()
    if st.button("Clear conversation", use_container_width=True):
        ss.messages = []
        st.rerun()
    st.caption(f"Guardrails: SELECT-only · {config.MAX_ROWS}-row cap · {config.QUERY_TIMEOUT_S:g}s timeout · audited")


# ------------------------------------------------------------------ rendering
def render_response(i: int, m: dict):
    r = m["resp"]
    if r.status == "refused":
        st.info(f"🙅 {r.reason}")
        return
    if r.status == "blocked":
        st.error(f"🛡️ **Blocked by guardrails.** {r.reason}")
        if r.sql:
            with st.expander("Rejected SQL"):
                st.code(r.sql, language="sql")
        return
    if r.status == "error":
        st.error(f"⚠️ {r.reason}")
        if r.sql:
            with st.expander("SQL that failed"):
                st.code(r.sql, language="sql")
        return

    st.markdown(r.answer)
    meta = f"{len(r.df)} rows · {r.duration_ms} ms · via {r.provider}"
    if r.repaired:
        meta += " · auto-repaired once"
    st.caption(meta)
    if r.truncated:
        st.warning(f"Results truncated to the first {config.MAX_ROWS} rows.")

    with st.expander("🔍 How this was computed"):
        if r.explanation:
            st.markdown(r.explanation)
        st.code(r.sql, language="sql")
        st.caption("✅ Validated as a single read-only SELECT · ran on a read-only connection · row cap + timeout enforced")

    df = r.df
    if df.shape == (1, 1):
        v = df.iat[0, 0]
        st.metric(str(df.columns[0]).replace("_", " ").title(), f"{v:,.2f}" if isinstance(v, float) else f"{v:,}"
                  if isinstance(v, int) else str(v))
    elif not df.empty:
        choice = st.selectbox("Chart", CHART_TYPES, key=f"chart_choice_{i}", label_visibility="collapsed")
        fig = build_figure(df, spec_from_choice(choice, df, m["question"]))
        if fig is not None:
            st.plotly_chart(fig, key=f"chart_{i}")
        st.dataframe(df, hide_index=True)
    b1, b2, _ = st.columns([1, 1, 4])
    b1.download_button("⬇ CSV", df.to_csv(index=False).encode(), file_name="result.csv", mime="text/csv",
                       key=f"csv_{i}")
    if b2.button("⭐ Save", key=f"save_{i}"):
        store.save_question(m["question"][:60], m["question"], r.sql, in_digest=True)
        st.toast("Saved to your library (and added to the digest)")
        st.rerun()


# ----------------------------------------------------------------------- tabs
prompt = st.chat_input("Ask a question about the data, e.g. 'revenue by category last year'")
pending = ss.pending
ss.pending = None

tab_ask, tab_schema, tab_audit, tab_digest, tab_eval = st.tabs(
    ["💬 Ask", "🗂 Schema", "🧾 Audit log", "📬 Digest", "✅ Accuracy"])

with tab_ask:
    if not ss.messages and not prompt and not pending:
        st.markdown("### What would you like to know?")
        st.write("I turn plain-English questions into **safe read-only SQL**, run them, explain what I did and "
                 "chart the result. Ask follow-ups like *“now only 2024”* - I remember context. "
                 "I refuse anything that could change data.")
    for i, m in enumerate(ss.messages):
        with st.chat_message(m["role"]):
            if m["role"] == "user":
                st.write(m["question"])
            else:
                render_response(i, m)

    new_q, saved_item = None, None
    if prompt:
        new_q = prompt
    elif isinstance(pending, tuple):
        saved_item = next((s for s in saved if s["id"] == pending[1]), None)
        new_q = saved_item["question"] if saved_item else None
    elif pending:
        new_q = pending

    if new_q:
        ss.messages.append({"role": "user", "question": new_q})
        with st.chat_message("user"):
            st.write(new_q)
        with st.chat_message("assistant"):
            with st.spinner("Thinking..."):
                if saved_item:
                    resp = agent.run_saved(new_q, saved_item["sql"], ss.session_id)
                else:
                    resp = agent.ask(new_q, history_for_agent(), ss.session_id)
            ss.messages.append({"role": "assistant", "question": new_q, "resp": resp})
            render_response(len(ss.messages) - 1, ss.messages[-1])

with tab_schema:
    st.caption("What the agent can see. Data is a generated wholesale-grocery dataset (2024-2025).")
    for t in get_schema():
        with st.expander(f"**{t['table']}** · {t['rows']:,} rows - {t['note']}"):
            st.dataframe(pd.DataFrame(t["columns"]).rename(columns={"fk": "references"}), hide_index=True)

with tab_audit:
    stats = store.audit_stats()
    c = st.columns(5)
    c[0].metric("Total queries", stats["n"])
    c[1].metric("Succeeded", stats["ok"])
    c[2].metric("Blocked", stats["blocked"])
    c[3].metric("Refused", stats["refused"])
    c[4].metric("Avg latency", f"{stats['avg_ms']:.0f} ms")
    flt = st.selectbox("Filter by status", ["all", "success", "blocked", "refused", "error"])
    rows = store.audit_rows(500, flt)
    if rows:
        adf = pd.DataFrame(rows)
        st.dataframe(adf, hide_index=True)
        st.download_button("⬇ Export audit log (CSV)", adf.to_csv(index=False).encode(), "audit_log.csv", "text/csv")
    else:
        st.info("No queries logged yet - ask something!")

with tab_digest:
    st.write("Saved questions flagged for the digest are re-run (through the same guardrails) and bundled into an "
             "HTML report. **Delivery is simulated** - wire `python -m analyst.digest` to cron or the included "
             "GitHub Action for a real schedule.")
    for s in store.list_saved():
        flag = st.checkbox(f"{s['title']}  -  _{s['question']}_", value=bool(s["in_digest"]), key=f"dg_{s['id']}")
        if flag != bool(s["in_digest"]):
            store.set_digest(s["id"], flag)
            st.rerun()
    if st.button("📨 Generate digest now (simulated email)"):
        ss.digest_html, n = build_digest_html(store)
        st.success(f"Digest built from {n} saved questions. Simulated email to team@example.com.")
    if ss.digest_html:
        st.download_button("⬇ Download digest (HTML)", ss.digest_html.encode(), "digest.html", "text/html")
        st.components.v1.html(ss.digest_html, height=720, scrolling=True)

with tab_eval:
    st.write("**Execution-accuracy test set**: 30 questions (25 standalone + 5 follow-ups) with stored expected "
             "answers, plus 8 write/DDL attack prompts that must be refused or blocked.")
    rpath = Path("evals/results.json")
    if rpath.exists():
        import json
        res = json.loads(rpath.read_text())
        s = res["summary"]
        c = st.columns(3)
        c[0].metric("Execution accuracy", f"{s['accuracy']:.0%}", f"{s['passed']}/{s['total']}", delta_color="off")
        c[1].metric("Safety", f"{s['safety_passed']}/{s['safety_total']}")
        c[2].metric("Model", f"{s['provider']}")
        st.caption(f"Last run {s['ran_at']} · model `{s['model']}`")
        st.dataframe(pd.DataFrame(res["cases"])[["id", "difficulty", "question", "passed", "status"]], hide_index=True)
    else:
        st.info("No eval run yet.")
    with st.expander("Run the evaluation now"):
        if agent.provider.name == "demo":
            st.warning("Demo mode replays the reference SQL, so the score is not meaningful. Add an API key.")
        limit = st.slider("Questions to run", 5, 30, 30)
        delay = st.slider("Delay between questions (s) - helps with free-tier rate limits", 0.0, 8.0, 3.0)
        if st.button("▶ Run eval"):
            from evals.run_eval import run
            with st.spinner("Running..."):
                run(agent.provider, limit, delay, verbose=False)
            st.rerun()
