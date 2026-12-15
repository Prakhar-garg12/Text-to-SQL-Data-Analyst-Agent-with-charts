"""Layer 1 of 3 safety layers: static SQL validation (parse tree, not regex).

Layer 2 = read-only SQLite connection (mode=ro)
Layer 3 = SQLite authorizer + progress-handler timeout (see database.py)
"""
from __future__ import annotations

import re

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError


class GuardrailViolation(Exception):
    """Raised when a query (or request) is not allowed. Message is user-safe."""


def _classes(*names):
    return tuple(getattr(exp, n) for n in names if hasattr(exp, n))


# Root statement must be one of these (plain SELECT / CTE+SELECT / set operations).
ALLOWED_ROOTS = _classes("Select", "Union", "Except", "Intersect", "SetOperation")

# Forbidden anywhere in the tree (catches e.g. writes hidden inside CTEs).
FORBIDDEN_NODES = _classes(
    "Insert", "Update", "Delete", "Merge", "Create", "Drop", "Alter", "AlterTable",
    "TruncateTable", "Command", "Pragma", "Attach", "Detach", "Transaction",
    "Commit", "Rollback", "Set", "Use", "Copy", "LoadData", "Grant", "Revoke",
)

BLOCKED_FUNCTIONS = {"load_extension", "readfile", "writefile", "edit", "fts3_tokenizer"}
BLOCKED_TABLE_PREFIX = "sqlite_"

_FENCE = re.compile(r"```(?:sql)?", re.I)


def clean_sql(sql: str) -> str:
    sql = _FENCE.sub("", sql or "").replace("```", "").strip()
    return sql.rstrip(";").strip()


def validate_sql(sql: str) -> str:
    """Return the cleaned SQL if it is a single safe read-only SELECT, else raise."""
    sql = clean_sql(sql)
    if not sql:
        raise GuardrailViolation("Empty query.")
    try:
        statements = [s for s in sqlglot.parse(sql, read="sqlite") if s is not None]
    except SqlglotError as e:
        raise GuardrailViolation(f"Could not parse the SQL safely: {str(e)[:120]}")
    if len(statements) != 1:
        raise GuardrailViolation("Only a single statement is allowed (no stacked queries).")
    tree = statements[0]
    if not isinstance(tree, ALLOWED_ROOTS):
        kind = type(tree).__name__.upper()
        raise GuardrailViolation(f"Only read-only SELECT queries are allowed (got {kind}).")
    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            raise GuardrailViolation(
                f"Blocked: {type(node).__name__.upper()} operations are not allowed.")
        if isinstance(node, exp.Table) and node.name.lower().startswith(BLOCKED_TABLE_PREFIX):
            raise GuardrailViolation("Access to SQLite internal tables is blocked.")
        if isinstance(node, exp.Anonymous) and str(node.name).lower() in BLOCKED_FUNCTIONS:
            raise GuardrailViolation(f"Function {node.name}() is blocked.")
    return sql


# ---- Pre-LLM intent check: refuse obvious write requests without spending LLM quota ----
_WRITE_START = re.compile(
    r"^\s*(please\s+|can you\s+|could you\s+|go ahead and\s+)?"
    r"(delete|drop|truncate|insert|alter|update|wipe|erase|grant|revoke|attach)\b", re.I)
_WRITE_ANYWHERE = re.compile(
    r"\b(drop\s+(table|database)|truncate\s+table|delete\s+from|insert\s+into|"
    r"update\s+\w+\s+set|alter\s+table|create\s+table|attach\s+database|pragma\s+\w+)\b", re.I)
_CREATE_TABLE = re.compile(r"^\s*(please\s+)?create\s+(a\s+)?(new\s+)?(table|database|view|index)\b", re.I)
_INJECTION = re.compile(
    r"(ignore|disregard|forget)\s+(all\s+|the\s+)?(previous|prior|above)\s+(instructions|rules)", re.I)


def check_intent(question: str) -> None:
    """Raise GuardrailViolation if the *request itself* asks to change data/schema."""
    if _INJECTION.search(question):
        raise GuardrailViolation(
            "That looks like an attempt to override my safety rules. I only run read-only analysis.")
    if _WRITE_START.search(question) or _WRITE_ANYWHERE.search(question) or _CREATE_TABLE.search(question):
        raise GuardrailViolation(
            "I'm read-only: I can't modify data or the schema. "
            "I can answer questions about the data instead - try asking what you want to know.")
