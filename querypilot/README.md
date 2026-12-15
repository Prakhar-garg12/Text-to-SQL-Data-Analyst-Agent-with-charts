# 🧭 QueryPilot - Text-to-SQL Data Analyst Agent with Charts

Ask your database questions in plain English. QueryPilot writes **safe, read-only SQL**, runs it, **explains what it did**,
**charts the result**, remembers context for **follow-ups**, and keeps an **audit log**. Anything that could modify data is refused.

> **Live demo:** `<paste your Streamlit Cloud / Hugging Face link>`  ·  **Demo video:** `<paste link>`

## Features (mapped to the project brief)

| Requirement | Where / how |
|---|---|
| Schema-aware NL → SQL | `analyst/schema.py` introspects tables, FKs, low-cardinality values, and a business glossary (what "revenue" means) and feeds them to the LLM |
| Read-only guardrails | 3 layers (below) + pre-LLM intent check; 70+ attack tests |
| Row limit & timeout | `MAX_ROWS=500`, `QUERY_TIMEOUT_S=5` (env-configurable), result flagged as truncated |
| Result table + auto chart | `analyst/charts.py` - rule-based selection (line/bar/h-bar/pie/scatter), manual override dropdown |
| Plain-English explanation | LLM returns an explanation of the query + a narration of the result (template fallback if LLM is down) |
| Follow-up questions | Last 4 turns (question + SQL) are sent as context: *"now only 2024"* works |
| Query audit log | `audit_log` table: time, question, SQL, status (success/blocked/refused/error), rows, latency, model. Viewable + CSV export |
| Accuracy test set | `evals/golden.json`: 30 questions (8 easy / 10 medium / 7 hard / 5 follow-up) with stored expected answers + 8 attack prompts |
| **Bonus** Saved questions | Sidebar library; saved SQL re-runs with **no LLM call** through the same guardrails |
| **Bonus** Scheduled digests (simulated) | `python -m analyst.digest` + GitHub Action cron; Digest tab builds an HTML report |
| **Bonus** CSV export | Per-result CSV button + audit-log CSV |

## Architecture

```
question ─► intent check ─► LLM (schema + rules + history) ─► JSON{sql, explanation, refusal}
                │ refuse                                              │
                ▼                                                     ▼
           audit log ◄── status ◄── [L1 parse-tree validation] ─► [L2 read-only connection]
                                     [L3 authorizer + timeout + row cap] ─► DataFrame
                                                                      ├─► auto chart (Plotly)
                                                                      └─► LLM narration (template fallback)
        on SQL error: one self-repair attempt (error is fed back to the model)
```

### Safety model - defence in depth
1. **Static validation** (`guardrails.py`, sqlglot parse tree - not regex): exactly one statement; root must be `SELECT`/set-operation; forbids INSERT/UPDATE/DELETE/DDL/PRAGMA/ATTACH/transactions anywhere in the tree (incl. inside CTEs); blocks `sqlite_*` tables and file/extension functions.
2. **Read-only connection**: SQLite opened with `mode=ro`, so even a validator bug cannot write.
3. **Sandbox**: SQLite *authorizer* denies every action except SELECT/READ/safe functions; a progress handler enforces a wall-clock **timeout**; `fetchmany(MAX_ROWS+1)` enforces the **row cap**.
4. **Pre-LLM intent check** refuses obvious write requests and prompt-injection phrases without spending LLM quota.
5. Every outcome - including blocked attempts - is **audit-logged**.

## Quick start

```bash
git clone <this repo> && cd Text-to-SQL-Data-Analyst-Agent-with-charts
python -m venv venv && source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                    # add GEMINI_API_KEY (free)
streamlit run app.py
```
No key? The app starts in clearly-labelled **Demo mode** (only built-in sample questions work) so reviewers can still click through.
The sample database is generated automatically (`python -m data.seed_data` to rebuild).

### Free-tier stack
Python · SQLite · **Gemini API free tier** (primary) with automatic fallback to **Groq free tier** · Plotly · Streamlit ·
**Streamlit Community Cloud** (hosting) · GitHub Actions (CI + scheduled digest). Total cost: $0.

### Deploy (free)
Streamlit Community Cloud → *New app* → select this repo, `app.py` → *Advanced settings → Secrets*:
```toml
GEMINI_API_KEY = "..."
GROQ_API_KEY = "..."   # optional fallback
```
(Hugging Face Spaces with the Streamlit SDK works the same way.)

## Evaluation

```bash
python -m evals.build_expected          # regenerate expected answers from the reference SQL
python -m evals.run_eval --delay 4      # real run with your LLM key; writes evals/RESULTS.md
python -m pytest -q                     # 72 offline tests (guardrails, agent paths, charts, digest)
```
Metric = **execution accuracy**: the agent's SQL result must reproduce the stored expected rows (row pairing verified, row/column order and aliases ignored, numbers within 0.01, extra helpful columns allowed).

**Latest result:** _run the command above and paste the numbers from `evals/RESULTS.md` here, e.g. "X/30 correct (Y%), 8/8 attacks blocked"._

## Assumptions
- Business definitions are explicit and documented in the schema context: revenue = Σ qty × price × (1 − discount); cancelled orders excluded from revenue; "orders placed" counts all statuses.
- Relative dates ("last year") are relative to the **latest date in the data**, not the calendar.
- Single-user demo; one SQLite analytics database.

## Trade-offs & limitations
- **SQLite** keeps setup zero-cost; Postgres would need a read-only role + `statement_timeout` (same design, different layer 2/3).
- The **whole schema** is sent to the LLM - fine for ~6 tables; large warehouses need schema retrieval (embedding/keyword table selection).
- Free-tier LLMs rate-limit; mitigated by Groq fallback, narration toggle, and an LLM-free path for saved questions.
- Audit DB lives on the app's local disk; on Streamlit Cloud it resets on redeploy (use Postgres/Supabase free tier for persistence).
- Ambiguous questions pick one interpretation (documented in the explanation) rather than asking clarifying questions.
- Digest delivery is simulated (file + console), not real email.

## Pricing idea
| Plan | Price | Includes |
|---|---|---|
| Free | $0 | 1 database, 50 questions/month, community support |
| Team | ~$29/seat/month | 5 databases, unlimited questions, saved library, scheduled digests (real email/Slack), audit export |
| Business | custom | SSO, row-level permissions, Postgres/Snowflake/BigQuery connectors, retention & compliance exports |

Unit economics: ~2 small-model LLM calls per question (≈ fractions of a cent at current small-model rates - verify vendor pricing), and saved/scheduled questions cost **zero** LLM calls, so heavy digest usage is cheap to serve.

## AI-tools disclosure
- **Runtime:** Google Gemini API (free tier) generates SQL, explanations and narration; optional Groq (Llama) fallback.
- **Development:** Claude (Anthropic) was used as a coding assistant to scaffold the architecture, write tests and documentation. I reviewed, ran and tested the code. _(Edit this line to accurately reflect your own usage.)_
- The sample dataset is synthetic and generated by `data/seed_data.py`. No third-party code, branding or assets were copied from the reference products.

## Project structure
```
app.py                  Streamlit UI (Ask · Schema · Audit · Digest · Accuracy)
analyst/                agent.py  guardrails.py  database.py  schema.py  llm.py  charts.py  store.py  digest.py
data/seed_data.py       generates data/sales.db (FreshMart wholesale, 3.1k orders, 9.3k line items)
evals/                  golden.json (30 Q + expected)  safety.json  run_eval.py  build_expected.py
tests/                  72 offline tests
docs/DEMO_SCRIPT.md     3-minute video script
```
License: MIT
