"""Saari settings yahin se aati hain (environment ya .env file)."""
import os
import re
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _env(name, default, strip=True):
    """systemd EnvironmentFile inline '# comment' nahi hatata (python-dotenv hatata hai) -> yahin hata do."""
    v = os.getenv(name)
    if v is None:
        return default
    v = re.sub(r"\s+#.*$", "", v)
    return v.strip() if strip else v


def _get(name, default="", required=False):
    v = _env(name, default)
    if required and not v:
        raise RuntimeError(f"Missing required env var: {name}")
    return v


def _int(name, default):
    return int(_env(name, str(default)))


def _float(name, default):
    return float(_env(name, str(default)))


def _bool(name, default):
    return _env(name, "1" if default else "0").lower() in ("1", "true", "yes")


# ---- service ----
SERVICE_API_KEY = _get("SERVICE_API_KEY", required=True)
LOG_DIR = _get("LOG_DIR", str(BASE_DIR / "logs"))
DB_PATH = _get("DB_PATH", str(BASE_DIR / "data" / "jobs.db"))
HTTP_TIMEOUT = _float("HTTP_TIMEOUT", 120)
LOG_PAYLOAD = _bool("LOG_PAYLOAD", True)          # save API ko jaane wala poora payload + response log mein

# ---- ollama ----
OLLAMA_URL = _get("OLLAMA_URL", "https://ollama.com/api/chat")
OLLAMA_MODEL = _get("OLLAMA_MODEL", "gpt-oss:120b")
OLLAMA_API_KEYS = [k.strip() for k in _get("OLLAMA_API_KEYS", required=True).split(",") if k.strip()]
KEY_MIN_INTERVAL = _float("KEY_MIN_INTERVAL", 5)
KEY_SESSION_BUDGET = _int("KEY_SESSION_BUDGET", 0)          # 0 = off
KEY_SESSION_WINDOW = 5 * 3600
RATE_LIMIT_COOLDOWN = _int("RATE_LIMIT_COOLDOWN", 900)
PAYMENT_COOLDOWN = _int("PAYMENT_COOLDOWN", 600)            # 402 (credits khatam) par key itni der rok do
WAIT_FOR_KEY_SECONDS = _int("WAIT_FOR_KEY_SECONDS", 60)
SCHEMA_IN_PROMPT = _bool("SCHEMA_IN_PROMPT", True)

# ---- database API: save + auto login ----
SENIORS_URL = _get("SENIORS_URL", "")      # khaali = parse karke 'parsed' status mein rok do (save baad mein)
SAVE_CREATED_BY = _int("SAVE_CREATED_BY", 1)               # save payload mein createdBy hamesha ye
# Bulk save API: ek call mein BULK_SIZE candidates ([{...}, {...}]). Set ho to purani single save API
# (SENIORS_URL) use nahi hoti; structured jobs 'ready' mein jaati hain aur bulk_saver batch bhejta hai.
BULK_SAVE_URL = _get("BULK_SAVE_URL", "")
BULK_API_KEY = _get("BULK_API_KEY", "")                    # bulk API ke liye x-api-key header
BULK_SIZE = _int("BULK_SIZE", 30)                          # ek bulk call mein max candidates
BULK_MAX_WAIT = _float("BULK_MAX_WAIT", 5)                 # batch poora na ho to itni der baad bhej do (sec)
SENIORS_LOGIN_URL =_get("SENIORS_LOGIN_URL", "")
SENIORS_USER = _get("SENIORS_USER", "")
SENIORS_PASS = _get("SENIORS_PASS", "")
SENIORS_USER_FIELD = _get("SENIORS_USER_FIELD", "email")
SENIORS_PASS_FIELD = _get("SENIORS_PASS_FIELD", "password")
SENIORS_TOKEN_PATH = _get("SENIORS_TOKEN_PATH", "token")
SENIORS_TOKEN = _get("SENIORS_TOKEN", "")
SENIORS_AUTH_HEADER = _get("SENIORS_AUTH_HEADER", "Authorization")
SENIORS_AUTH_PREFIX = _env("SENIORS_AUTH_PREFIX", "Bearer ", strip=False).strip('"')   # trailing space zaroori

# ---- database API: duplicate check ----
DUPLICATE_CHECK_API_URL = _get("DUPLICATE_CHECK_API_URL", "")   # public, no auth
DUPLICATE_CHECK_TIMEOUT = _float("DUPLICATE_CHECK_TIMEOUT", 30)   # API measured: p50 ~6s, load par 15-30s
CHECK_FAIL_OPEN = _bool("CHECK_FAIL_OPEN", False)
# worker ka API duplicate check: "always" = har job se pehle (safe default); "llm" = sirf LLM call se
# pehle, rule-parser wali jobs seedha save (save API duplicate reject karti hai) -> ~2x kam API calls
WORKER_API_CHECK = _get("WORKER_API_CHECK", "always").lower()
REQUIRE_PHONE = _bool("REQUIRE_PHONE", False)

# ---- database API: throttling (429 se bachne ke liye; check + save + login sab par lagu) ----
API_MAX_CONCURRENCY = _int("API_MAX_CONCURRENCY", 8)      # ek saath max itne API calls
API_MIN_INTERVAL = _float("API_MIN_INTERVAL", 0.08)       # do API calls ke beech min gap (seconds)
API_429_RETRIES = _int("API_429_RETRIES", 3)              # 429 par call ke andar hi itni baar dobara try
API_SLOW_LOG = _float("API_SLOW_LOG", 3)                  # isse slow DB API call warning mein log

# ---- intake ----
# /submit par DB duplicate-check API ka round trip (intake slow karta hai). 0 = sirf local cache;
# worker queue se uthate waqt API check phir bhi karta hai, to duplicate save nahi hota.
MAX_BATCH = _int("MAX_BATCH", 200)                 # /submit/batch mein max items per call
SUBMIT_API_CHECK = _bool("SUBMIT_API_CHECK", False)

# ---- pipeline tuning ----
WORKERS = _int("WORKERS", 8)
MAX_ATTEMPTS = _int("MAX_ATTEMPTS", 4)
MIN_TEXT_LEN = _int("MIN_TEXT_LEN", 200)
RETENTION_DAYS = _int("RETENTION_DAYS", 7)
SEEN_TTL_DAYS = _int("SEEN_TTL_DAYS", 30)
