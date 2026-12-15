"""The analyst agent: question -> (guarded) SQL -> result -> explanation -> audit log."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import pandas as pd

from . import config
from .database import GuardrailViolation, QueryError, QueryTimeout, execute_readonly
from .guardrails import check_intent
from .llm import LLMUnavailable, get_provider, parse_json
from .schema import build_schema_context

SYSTEM_SQL = """You are a careful senior data analyst who writes SQLite queries.
Reply with ONLY a JSON object: {"sql": string|null, "explanation": string, "refusal": string|null}.

RULES
1. Write exactly ONE read-only SELECT (CTEs / window functions are fine). NEVER write INSERT, UPDATE, DELETE,
   DROP, CREATE, ALTER, PRAGMA or ATTACH. If the user asks to change data or the schema, or the question cannot
   be answered from the schema, set "sql" to null and explain politely in "refusal".
2. Use ONLY tables and columns from the schema below. Join through the listed foreign keys.
3. Follow the BUSINESS RULES exactly (they define revenue, cancelled orders, relative dates).
4. Give computed columns short readable snake_case aliases. ROUND money to 2 decimals.
   Add ORDER BY for rankings and LIMIT for "top N". Do not add LIMIT otherwise.
5. Use PREVIOUS TURNS to resolve follow-ups ("those", "same for 2024", "only the top 3"):
   reuse the earlier query's logic and change only what the user asked.
6. "explanation": 1-3 plain-English sentences for a non-technical reader - which tables, filters and
   grouping were used and what the numbers mean. No SQL jargon.

SCHEMA
{schema}
"""

SYSTEM_NARRATE = ("You are a data analyst summarising a query result for a business user. Write 1-3 concise "
                  "sentences that directly answer the question using ONLY the numbers shown. Mention the "
                  "headline number/name first. Do not invent data. If rows were truncated, say so.")

NO_REFUSAL_DEFAULT = "I couldn't turn that into a safe query on this database."


@dataclass
class AgentResponse:
    question: str
    status: str                       # success | refused | blocked | error
    sql: str | None = None
    explanation: str = ""
    answer: str = ""
    reason: str = ""                  # why refused / blocked / failed
    df: pd.DataFrame = field(default_factory=pd.DataFrame)
    truncated: bool = False
    duration_ms: int = 0
    repaired: bool = False
    provider: str = ""


def _history_text(history: list[dict]) -> str:
    if not history:
        return "(none)"
    return "\n".join(f"Q: {h['question']}\nSQL: {h.get('sql') or '(no sql)'}" for h in history[-config.HISTORY_TURNS:])


def template_answer(question: str, df: pd.DataFrame, truncated: bool) -> str:
    """Deterministic fallback narration (used when the LLM is unavailable)."""
    if df.empty:
        return "The query ran successfully but returned no rows."
    if df.shape == (1, 1):
        return f"The answer is **{_fmt(df.iat[0, 0])}**."
    first = ", ".join(f"{c}={_fmt(v)}" for c, v in df.iloc[0].items())
    extra = " (results were truncated at the row limit)" if truncated else ""
    return f"Found **{len(df)} rows**{extra}. First row: {first}."


def _fmt(v):
    if isinstance(v, float):
        return f"{v:,.2f}"
    if isinstance(v, int):
        return f"{v:,}"
    return str(v)


class AnalystAgent:
    def __init__(self, provider=None, store=None, db_path=None, narrate: bool = True):
        self.provider = provider or get_provider()
        self.store = store
        self.db_path = db_path
        self.narrate = narrate
        # schema introspection needs sqlite_master, which the sandbox blocks, so use a
        # separate trusted read-only connection that is never exposed to generated SQL
        import sqlite3
        from pathlib import Path
        trusted = sqlite3.connect(f"{Path(db_path or config.DB_PATH).resolve().as_uri()}?mode=ro", uri=True)
        self.schema_ctx = build_schema_context(trusted)
        trusted.close()

    # ---------------------------------------------------------------- public
    def ask(self, question: str, history: list[dict] | None = None, session_id: str = "") -> AgentResponse:
        t0 = time.monotonic()
        history = history or []
        resp = self._run(question.strip(), history)
        resp.duration_ms = int((time.monotonic() - t0) * 1000)
        resp.provider = getattr(getattr(self.provider, "last_used", self.provider), "name", "")
        if self.store:
            self.store.log_query(
                session_id=session_id, question=question, sql=resp.sql, status=resp.status,
                reason=resp.reason, rows=len(resp.df), truncated=resp.truncated,
                duration_ms=resp.duration_ms, provider=resp.provider,
                model=getattr(getattr(self.provider, "last_used", self.provider), "model", ""))
        return resp

    def run_saved(self, question: str, sql: str, session_id: str = "") -> AgentResponse:
        """Re-run a saved question's SQL (no LLM call) through the same guarded executor."""
        t0 = time.monotonic()
        try:
            result = execute_readonly(sql, self.db_path)
            df = pd.DataFrame(result.rows, columns=result.columns)
            resp = AgentResponse(question, "success", sql=result.sql,
                                 explanation="Saved query re-run without calling the LLM.",
                                 answer=template_answer(question, df, result.truncated), df=df,
                                 truncated=result.truncated)
        except GuardrailViolation as e:
            resp = AgentResponse(question, "blocked", sql=sql, reason=str(e))
        except (QueryError, QueryTimeout) as e:
            resp = AgentResponse(question, "error", sql=sql, reason=str(e))
        resp.duration_ms = int((time.monotonic() - t0) * 1000)
        resp.provider = "saved-query"
        if self.store:
            self.store.log_query(session_id=session_id, question=question, sql=resp.sql, status=resp.status,
                                 reason=resp.reason, rows=len(resp.df), truncated=resp.truncated,
                                 duration_ms=resp.duration_ms, provider="saved-query", model="")
        return resp

    # --------------------------------------------------------------- internals
    def _run(self, question: str, history: list[dict]) -> AgentResponse:
        if not question:
            return AgentResponse(question, "refused", reason="Please type a question.")
        try:
            check_intent(question)
        except GuardrailViolation as e:
            return AgentResponse(question, "refused", reason=str(e))

        try:
            plan = parse_json(self.provider.complete(
                SYSTEM_SQL.replace("{schema}", self.schema_ctx),
                f"PREVIOUS TURNS:\n{_history_text(history)}\n\nCURRENT QUESTION: {question}", json_mode=True))
        except LLMUnavailable as e:
            return AgentResponse(question, "error", reason=f"LLM unavailable: {e}")

        sql, explanation = plan.get("sql"), plan.get("explanation") or ""
        if not sql:
            return AgentResponse(question, "refused", reason=plan.get("refusal") or NO_REFUSAL_DEFAULT)

        repaired = False
        try:
            result = execute_readonly(sql, self.db_path)
        except GuardrailViolation as e:
            return AgentResponse(question, "blocked", sql=sql, reason=str(e))
        except QueryTimeout as e:
            return AgentResponse(question, "error", sql=sql, reason=str(e))
        except QueryError as first_error:
            # one self-repair attempt: feed the database error back to the model
            try:
                fix = parse_json(self.provider.complete(
                    SYSTEM_SQL.replace("{schema}", self.schema_ctx),
                    f"TASK: repair\nCURRENT QUESTION: {question}\nFAILED SQL:\n{sql}\nDATABASE ERROR: {first_error}\n"
                    "Return corrected JSON in the same format.", json_mode=True))
                sql = fix.get("sql") or sql
                explanation = fix.get("explanation") or explanation
                result = execute_readonly(sql, self.db_path)
                repaired = True
            except GuardrailViolation as e:
                return AgentResponse(question, "blocked", sql=sql, reason=str(e))
            except (QueryError, QueryTimeout, LLMUnavailable) as e:
                return AgentResponse(question, "error", sql=sql, reason=f"Query failed: {first_error}")

        df = pd.DataFrame(result.rows, columns=result.columns)
        answer = self._narrate(question, sql, df, result.truncated)
        return AgentResponse(question, "success", sql=result.sql, explanation=explanation, answer=answer,
                             df=df, truncated=result.truncated, repaired=repaired)

    def _narrate(self, question: str, sql: str, df: pd.DataFrame, truncated: bool) -> str:
        fallback = template_answer(question, df, truncated)
        if not self.narrate or df.empty:
            return fallback
        preview = df.head(15).to_csv(index=False)
        try:
            text = self.provider.complete(
                SYSTEM_NARRATE,
                f"TASK: narrate\nQuestion: {question}\nRows returned: {len(df)}{' (truncated)' if truncated else ''}\n"
                f"Result preview (CSV):\n{preview}", json_mode=False)
            return text.strip() or fallback
        except LLMUnavailable:
            return fallback
