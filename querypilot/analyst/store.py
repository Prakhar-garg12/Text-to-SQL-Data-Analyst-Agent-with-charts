"""Audit log + saved-question library (SQLite, separate from the analytics DB)."""
from __future__ import annotations

import datetime as dt
import sqlite3
from contextlib import closing
from pathlib import Path

from . import config

DDL = """
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, session_id TEXT, question TEXT NOT NULL,
  generated_sql TEXT, status TEXT NOT NULL, reason TEXT, rows_returned INTEGER, truncated INTEGER,
  duration_ms INTEGER, provider TEXT, model TEXT);
CREATE TABLE IF NOT EXISTS saved_questions (
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, question TEXT NOT NULL, sql TEXT NOT NULL,
  in_digest INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
"""

DEFAULT_SAVED = [
    ("Monthly revenue trend", "Show monthly revenue for 2025.",
     "SELECT strftime('%Y-%m', o.order_date) AS month, ROUND(SUM(oi.quantity*oi.unit_price*(1-oi.discount)),2) AS revenue "
     "FROM orders o JOIN order_items oi ON oi.order_id=o.order_id WHERE o.status<>'Cancelled' "
     "AND strftime('%Y', o.order_date)='2025' GROUP BY month ORDER BY month"),
    ("Revenue by category", "What is the total revenue by product category?",
     "SELECT cat.category_name, ROUND(SUM(oi.quantity*oi.unit_price*(1-oi.discount)),2) AS revenue FROM categories cat "
     "JOIN products p ON p.category_id=cat.category_id JOIN order_items oi ON oi.product_id=p.product_id "
     "JOIN orders o ON o.order_id=oi.order_id WHERE o.status<>'Cancelled' GROUP BY cat.category_id ORDER BY revenue DESC"),
    ("Top 5 customers", "Who are our top 5 customers by total revenue?",
     "SELECT c.company_name, ROUND(SUM(oi.quantity*oi.unit_price*(1-oi.discount)),2) AS revenue FROM customers c "
     "JOIN orders o ON o.customer_id=c.customer_id JOIN order_items oi ON oi.order_id=o.order_id "
     "WHERE o.status<>'Cancelled' GROUP BY c.customer_id ORDER BY revenue DESC LIMIT 5"),
    ("Orders by status", "How many orders are in each status?",
     "SELECT status, COUNT(*) AS order_count FROM orders GROUP BY status ORDER BY order_count DESC"),
]


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or config.AUDIT_DB_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._conn()) as c:
            c.executescript(DDL)
            if c.execute("SELECT COUNT(*) FROM saved_questions").fetchone()[0] == 0:
                c.executemany(
                    "INSERT INTO saved_questions(title,question,sql,in_digest,created_at) VALUES (?,?,?,1,?)",
                    [(t, q, s, _now()) for t, q, s in DEFAULT_SAVED])
            c.commit()

    def _conn(self):
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        return c

    # ------------------------------------------------------------- audit log
    def log_query(self, *, session_id, question, sql, status, reason, rows, truncated, duration_ms, provider, model):
        with closing(self._conn()) as c:
            c.execute(
                "INSERT INTO audit_log(ts,session_id,question,generated_sql,status,reason,rows_returned,truncated,"
                "duration_ms,provider,model) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (_now(), session_id, question, sql, status, reason, rows, int(bool(truncated)), duration_ms, provider, model))
            c.commit()

    def audit_rows(self, limit: int = 500, status: str | None = None) -> list[dict]:
        q, args = "SELECT * FROM audit_log", []
        if status and status != "all":
            q += " WHERE status=?"
            args.append(status)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        with closing(self._conn()) as c:
            return [dict(r) for r in c.execute(q, args)]

    def audit_stats(self) -> dict:
        with closing(self._conn()) as c:
            r = c.execute("SELECT COUNT(*) n, SUM(status='success') ok, SUM(status='blocked') blocked, "
                          "SUM(status='refused') refused, SUM(status='error') err, "
                          "AVG(CASE WHEN status='success' THEN duration_ms END) avg_ms FROM audit_log").fetchone()
        return {k: (r[k] or 0) for k in r.keys()}

    # ------------------------------------------------------- saved questions
    def save_question(self, title: str, question: str, sql: str, in_digest: bool = False) -> int:
        with closing(self._conn()) as c:
            cur = c.execute("INSERT INTO saved_questions(title,question,sql,in_digest,created_at) VALUES (?,?,?,?,?)",
                            (title.strip() or question[:40], question, sql, int(in_digest), _now()))
            c.commit()
            return cur.lastrowid

    def list_saved(self) -> list[dict]:
        with closing(self._conn()) as c:
            return [dict(r) for r in c.execute("SELECT * FROM saved_questions ORDER BY id")]

    def delete_saved(self, sid: int):
        with closing(self._conn()) as c:
            c.execute("DELETE FROM saved_questions WHERE id=?", (sid,))
            c.commit()

    def set_digest(self, sid: int, flag: bool):
        with closing(self._conn()) as c:
            c.execute("UPDATE saved_questions SET in_digest=? WHERE id=?", (int(flag), sid))
            c.commit()
