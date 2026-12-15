"""Central configuration. Everything can be overridden with environment variables."""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("ANALYST_DB", ROOT / "data" / "sales.db"))
AUDIT_DB_PATH = Path(os.getenv("AUDIT_DB", ROOT / "data" / "audit.db"))
DIGEST_DIR = ROOT / "digests"

MAX_ROWS = int(os.getenv("MAX_ROWS", "500"))          # hard row cap on every query
QUERY_TIMEOUT_S = float(os.getenv("QUERY_TIMEOUT_S", "5"))  # hard wall-clock cap
HISTORY_TURNS = int(os.getenv("HISTORY_TURNS", "4"))  # follow-up context window

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
