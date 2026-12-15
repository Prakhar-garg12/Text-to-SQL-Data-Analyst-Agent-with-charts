"""Schema introspection + business glossary that is fed to the LLM and shown in the UI."""
from __future__ import annotations

import sqlite3

TABLE_NOTES = {
    "categories": "Product categories.",
    "products": "Catalogue of products. unit_price is the current list price in USD.",
    "customers": "Business customers. segment is the type of buyer.",
    "employees": "Sales employees who own orders.",
    "orders": "One row per order header. total value lives in order_items.",
    "order_items": "One row per product line in an order (the fact table for revenue).",
}
COLUMN_NOTES = {
    "products.discontinued": "1 = no longer sold, 0 = active",
    "products.units_in_stock": "current stock level",
    "orders.status": "order lifecycle state",
    "orders.order_date": "ISO date text YYYY-MM-DD",
    "orders.shipping_cost": "USD freight charged for the order",
    "order_items.unit_price": "price actually charged per unit (USD)",
    "order_items.discount": "fraction 0-1 (0.10 = 10% off)",
}
BUSINESS_RULES = [
    "REVENUE = SUM(order_items.quantity * order_items.unit_price * (1 - order_items.discount)).",
    "Revenue and sales questions EXCLUDE orders with status = 'Cancelled' unless the user asks otherwise. "
    "(Returned orders still count as revenue.)",
    "'Orders placed' / 'number of orders' counts all orders regardless of status unless a status is mentioned.",
    "Average order value = revenue / COUNT(DISTINCT order_id) over non-cancelled orders.",
    "Dates are ISO text: use strftime('%Y', order_date), strftime('%Y-%m', order_date).",
]


def _tables(conn):
    return [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]


def schema_overview(conn: sqlite3.Connection) -> list[dict]:
    """Structured schema for the UI."""
    out = []
    for t in _tables(conn):
        cols = conn.execute(f"PRAGMA table_info({t})").fetchall()
        fks = {r[3]: f"{r[2]}.{r[4]}" for r in conn.execute(f"PRAGMA foreign_key_list({t})")}
        n = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        out.append({
            "table": t, "rows": n, "note": TABLE_NOTES.get(t, ""),
            "columns": [{"name": c[1], "type": c[2], "pk": bool(c[5]), "fk": fks.get(c[1]),
                         "note": COLUMN_NOTES.get(f"{t}.{c[1]}", "")} for c in cols],
        })
    return out


def date_range(conn: sqlite3.Connection) -> tuple[str, str]:
    return conn.execute("SELECT MIN(order_date), MAX(order_date) FROM orders").fetchone()


def build_schema_context(conn: sqlite3.Connection) -> str:
    """Compact, LLM-friendly schema: DDL-ish lines, FKs, low-cardinality values, rules."""
    lines = []
    for t in schema_overview(conn):
        cols = []
        for c in t["columns"]:
            desc = f"{c['name']} {c['type']}"
            if c["pk"]:
                desc += " PK"
            if c["fk"]:
                desc += f" -> {c['fk']}"
            if c["note"]:
                desc += f" ({c['note']})"
            if c["type"].upper() == "TEXT" and not c["pk"]:
                vals = [r[0] for r in conn.execute(
                    f"SELECT DISTINCT {c['name']} FROM {t['table']} WHERE {c['name']} IS NOT NULL LIMIT 13")]
                if 0 < len(vals) <= 12 and "date" not in c["name"]:
                    desc += " values=" + "|".join(map(str, vals))
            cols.append(desc)
        lines.append(f"TABLE {t['table']} ({t['rows']} rows) - {t['note']}\n  " + "\n  ".join(cols))
    lo, hi = date_range(conn)
    rules = "\n".join(f"- {r}" for r in BUSINESS_RULES)
    return (f"{chr(10).join(lines)}\n\nDATA COVERS order_date {lo} to {hi}. Interpret relative dates "
            f"('last year', 'this month', 'latest') relative to {hi}, NOT today's calendar date.\n\n"
            f"BUSINESS RULES:\n{rules}")
