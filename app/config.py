import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")          # optional: the app asks for everything it needs


def env(name, default=""):
    return (os.getenv(name) or default).strip()


GROQ_URL = "https://api.groq.com/openai/v1"
GROQ_MODEL = env("GROQ_MODEL", "openai/gpt-oss-120b")
MYSQL_HOST = "127.0.0.1"            # fixed on purpose: only MySQL on this computer
SECURITY_MODE = env("SECURITY_MODE", "confirm").lower()
if SECURITY_MODE not in ("read_only", "confirm"):
    raise SystemExit("SECURITY_MODE must be read_only or confirm")
MAX_ROWS = int(env("MAX_ROWS", "200"))
TIMEOUT = int(env("QUERY_TIMEOUT_SECONDS", "15"))
