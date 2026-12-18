"""Central configuration, read from environment / .env (never hard-code secrets)."""
import importlib.util
import os
from pathlib import Path
from urllib.parse import urlparse
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DOCS_DIR = Path(os.getenv("DOCS_DIR", ROOT / "data" / "documents"))
DATA_DIR = Path(os.getenv("DATA_DIR", ROOT / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
(DATA_DIR / "outbox").mkdir(exist_ok=True)
DB_PATH = Path(os.getenv("DB_PATH", DATA_DIR / "helpdesk.db"))
A2A_LOG = DATA_DIR / "a2a_log.jsonl"

BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:8000").strip().rstrip("/")
SPECIALIST_URL = os.getenv("SPECIALIST_URL", "http://127.0.0.1:9001").strip().rstrip("/")

# LLM (optional). Example LLM_MODEL values: "gpt-4o-mini", "anthropic/claude-sonnet-4-5",
# "ollama/llama3.1" (local). Leave empty for the deterministic offline agents.
LLM_MODEL = os.getenv("LLM_MODEL", "").strip()
_RAW_KEY = os.getenv("LLM_API_KEY", "").strip()
LLM_API_KEY = "" if _RAW_KEY in ("", "your-api-key-here") else _RAW_KEY
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "").strip()

N8N_APPROVED_WEBHOOK_URL = os.getenv("N8N_APPROVED_WEBHOOK_URL", "").strip()
# Address n8n uses to call the backend back (differs from BACKEND_URL when n8n runs in Docker)
N8N_CALLBACK_BASE = (os.getenv("N8N_CALLBACK_BASE", "") or BACKEND_URL).strip().rstrip("/")

IMAP_HOST = os.getenv("IMAP_HOST", "").strip()
IMAP_USER = os.getenv("IMAP_USER", "").strip()
IMAP_PASSWORD = os.getenv("IMAP_PASSWORD", "").strip()
TEST_INBOX = (os.getenv("TEST_INBOX", "") or IMAP_USER).strip()

# Retrieval thresholds
MIN_COVERAGE = float(os.getenv("MIN_COVERAGE", "0.5"))   # share of question terms found in best passage
TOP_K = int(os.getenv("TOP_K", "6"))


def crewai_available() -> bool:
    return importlib.util.find_spec("crewai") is not None


def llm_enabled() -> bool:
    is_local = LLM_MODEL.startswith(("ollama/", "ollama_chat/", "lm_studio/"))
    return bool(LLM_MODEL and (LLM_API_KEY or is_local))


def url_host_port(url: str, default_host: str = "127.0.0.1", default_port: int = 8000) -> tuple[str, int]:
    parsed = urlparse(url)
    host = parsed.hostname or default_host
    port = parsed.port or default_port
    return host, port
