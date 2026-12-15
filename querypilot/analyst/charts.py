"""Rule-based automatic chart selection (no LLM tokens spent) + Plotly rendering."""
from __future__ import annotations

import re

import pandas as pd
import plotly.express as px

SHARE_WORDS = re.compile(r"\b(share|percent|percentage|proportion|breakdown|split|distribution|mix)\b", re.I)
_DATE_VAL = re.compile(r"^\d{4}(-\d{2}(-\d{2})?|-Q\d)?$")
_TIME_NAME = re.compile(r"(date|month|year|quarter|week|period|day)$|^(date|month|year|quarter|week|period)", re.I)

CHART_TYPES = ["Auto", "Bar", "Horizontal bar", "Line", "Pie", "Scatter", "Table only"]


def _is_temporal(s: pd.Series, name: str) -> bool:
    if pd.api.types.is_datetime64_any_dtype(s):
        return True
    if s.dtype == object or pd.api.types.is_string_dtype(s):
        vals = s.dropna().astype(str)
        return len(vals) > 0 and bool(vals.str.match(_DATE_VAL).all())
    if pd.api.types.is_integer_dtype(s) and "year" in name.lower():
        return bool(s.between(1900, 2100).all())
    return False


def _profile(df: pd.DataFrame):
    temporal, numeric, categorical = [], [], []
    for c in df.columns:
        if _is_temporal(df[c], c):
            temporal.append(c)
        elif pd.api.types.is_numeric_dtype(df[c]):
            numeric.append(c)
        else:
            categorical.append(c)
    return temporal, numeric, categorical


def suggest_chart(df: pd.DataFrame, question: str = "") -> dict:
    """Return {'type': bar|hbar|line|pie|scatter|none, 'x':..., 'y':..., 'color':...}."""
    none = {"type": "none"}
    if df.empty or df.shape[0] < 2 and df.shape[1] < 3:
        return none
    if df.shape == (1, 1):
        return none
    t, n, c = _profile(df)
    if t and n:                                       # time series
        x = t[0]
        spec = {"type": "line", "x": x, "y": n if len(n) > 1 else n[0]}
        if c and len(n) == 1:
            spec["color"] = c[0]
        return spec
    if c and n:
        x, y = c[0], n[0]
        if len(c) >= 2 and len(n) >= 1:               # two categoricals -> grouped bars
            return {"type": "bar", "x": c[0], "y": y, "color": c[1]}
        n_cat = df[x].nunique()
        if (SHARE_WORDS.search(question) and 2 <= n_cat <= 7 and (df[y] >= 0).all()):
            return {"type": "pie", "x": x, "y": y}
        long_labels = df[x].astype(str).str.len().max() > 14
        if n_cat > 8 or long_labels:
            return {"type": "hbar", "x": x, "y": y}
        return {"type": "bar", "x": x, "y": y}
    if len(n) >= 2:
        return {"type": "scatter", "x": n[0], "y": n[1]}
    if t and not n and df.shape[1] >= 2:
        return none
    return none


def build_figure(df: pd.DataFrame, spec: dict, title: str = ""):
    kind = spec.get("type", "none")
    if kind == "none" or df.empty:
        return None
    x, y, color = spec.get("x"), spec.get("y"), spec.get("color")
    kw = dict(title=title or None, template="plotly_white")
    if kind == "line":
        fig = px.line(df, x=x, y=y, color=color, markers=True, **kw)
    elif kind == "bar":
        fig = px.bar(df, x=x, y=y, color=color, barmode="group", text_auto=".3s", **kw)
    elif kind == "hbar":
        d = df.sort_values(y, ascending=True)
        fig = px.bar(d, x=y, y=x, orientation="h", text_auto=".3s", **kw)
    elif kind == "pie":
        fig = px.pie(df, names=x, values=y, hole=0.4, **kw)
    elif kind == "scatter":
        fig = px.scatter(df, x=x, y=y, **kw)
    else:
        return None
    fig.update_layout(margin=dict(l=10, r=10, t=50 if title else 20, b=10), legend_title_text="")
    return fig


def spec_from_choice(choice: str, df: pd.DataFrame, question: str = "") -> dict:
    """Apply a manual chart-type override from the UI on top of the auto spec."""
    auto = suggest_chart(df, question)
    if choice == "Auto":
        return auto
    if choice == "Table only":
        return {"type": "none"}
    t, n, c = _profile(df)
    x = auto.get("x") or (t + c + n)[0]
    y = auto.get("y") or (n[0] if n else None)
    if y is None:
        return {"type": "none"}
    if isinstance(y, list):
        y = y[0]
    kind = {"Bar": "bar", "Horizontal bar": "hbar", "Line": "line", "Pie": "pie", "Scatter": "scatter"}[choice]
    if kind == "scatter" and len(n) >= 2:
        x, y = n[0], n[1]
    return {"type": kind, "x": x, "y": y, "color": auto.get("color") if kind in ("bar", "line") else None}
