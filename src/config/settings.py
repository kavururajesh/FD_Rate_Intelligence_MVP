"""Central configuration. Variable names GIGACHAT_URL / GIGACHAT_CERT / GIGACHAT_KEY / GIGACHAT_CHAIN / CHAT_ENDPOINT
are the same as in the existing evaluation/config.py. Values come from environment variables or a `.env` file."""

import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR, LOG_DIR, CONFIG_DIR = ROOT / "data", ROOT / "logs", ROOT / "config"


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            value = value.strip()
            if value[:1] in ("'", '"') and value[0] in value[1:]:  # quoted value: keep everything inside the quotes
                value = value[1 : value.index(value[0], 1)]
            else:
                value = re.split(r"\s+#", value, maxsplit=1)[0].strip()  # "local   # comment" -> "local"
            os.environ.setdefault(key.strip(), value)


_load_dotenv(ROOT / ".env")


def _env(name, default=""):
    return os.getenv(name, default)


def _bool(name, default):
    return _env(name, str(default)).lower() in ("1", "true", "yes", "on")


BANKS_FILE = Path(os.getenv("BANKS_FILE", str(CONFIG_DIR / "banks.yaml")))  # THE bank configuration (banks, sources, scrapers, collection settings)


def _collection() -> dict:
    """`collection:` block of config/banks.yaml (defaults for parallel extraction). Missing file or block = built-in defaults."""
    try:
        import yaml

        return (yaml.safe_load(BANKS_FILE.read_text(encoding="utf-8")) or {}).get("collection") or {}
    except Exception:
        return {}


_COLL = _collection()


def _coll(env_name, key, default):
    """.env wins, then config/banks.yaml `collection`, then the built-in default."""
    return _env(env_name, str(_COLL.get(key, default)))


# ---------------- GigaChat (mutual TLS: client certificate + key, server chain) ----------------
_cert_dir = Path.home() / "GigaChatCertificates"
GIGACHAT_URL = _env("GIGACHAT_URL")  # e.g. https://<host>/v1
GIGACHAT_CERT = _env("GIGACHAT_CERT", str(_cert_dir / "dev.crt.txt"))
GIGACHAT_KEY = _env("GIGACHAT_KEY", str(_cert_dir / "dev.key"))
GIGACHAT_CHAIN = _env("GIGACHAT_CHAIN", str(_cert_dir / "chain_pem.txt"))
CHAT_ENDPOINT = _env("CHAT_ENDPOINT", "/chat/completions")
GIGACHAT_MODEL = _env("GIGACHAT_MODEL", "GigaChat")
PRODUCTION_MODE = _env("PRODUCTION_MODE", "false").lower() in ("1", "true", "yes")  # true = AI-written SQL is off by default (only reviewed queries)
LINK_CHECK = _env("LINK_CHECK", "true").lower() in ("1", "true", "yes")  # optional "Check bank links" add-on (false = hidden and switched off)
LLM_MODE = _env("LLM_MODE", "auto")  # auto (GigaChat if configured, else offline rules) | gigachat | offline
LLM_TEMPERATURE = float(_env("LLM_TEMPERATURE", "0.05"))
LLM_TIMEOUT = int(_env("LLM_TIMEOUT", "120"))
LLM_RETRIES = int(_env("LLM_RETRIES", "3"))

# ---------------- Data sources & browser ----------------
SOURCE_MODE = _env("SOURCE_MODE", "live")  # live = real bank sites (default) | local = saved bank-page snapshots (development and tests only)
LOCAL_SOURCES_FILE = ROOT / "samples" / "sources.local.yaml"  # development/tests only: saved bank pages served by src/localsite
SOURCES_FILE = Path(_env("SOURCES_FILE", str(LOCAL_SOURCES_FILE if SOURCE_MODE == "local" else BANKS_FILE)))
BROWSER_CHANNEL = _env("BROWSER_CHANNEL", "msedge")  # msedge | chrome | chromium (bundled)
BROWSER_HEADLESS = _bool("BROWSER_HEADLESS", True)
BROWSER_TIMEOUT_MS = int(_env("BROWSER_TIMEOUT_MS", "45000"))
BROWSER_PROXY = _env("BROWSER_PROXY")
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
FIXTURE_PORT = int(_env("FIXTURE_PORT", "8765"))
FIXTURE_DELAY_MS = int(_env("FIXTURE_DELAY_MS", "0"))  # testing aid: slow down the local bank pages to see the effect of parallel collection
FIXTURE_DIR = ROOT / "samples"  # local page snapshots + reference workbook (kept outside data/ so ignore rules for data/ cannot drop it)

# ---------------- Raw workbook (the file shared by the business) and per-bank scrapers ----------------
RAW_STANDARD = Path(_env("RAW_STANDARD", str(ROOT / "samples" / "raw_standard.csv")))  # the Raw data set in OUR standard format (this is what the app reads)
RAW_WORKBOOK = Path(_env("RAW_WORKBOOK", str(ROOT / "samples" / "reference_workbook.xlsx")))  # shared reference workbook (converted to our standard format)
RAW_DIR = DATA_DIR / "raw"  # converted raw dataset: data/raw/current/rates.csv (+ manifest.json)
SCRAPER_HEADED = _bool("SCRAPER_HEADED", False)  # False (default) = bank pages are read in a hidden browser; True = a visible Edge window opens (demos, diagnosis)
# Banks whose site refuses a hidden browser get a visible window, only for that bank (HDFC answers a hidden browser with HTTP 403, so it is listed by
# default; it needs a desktop session on the machine). SCRAPER_HEADED_BANKS= (empty) switches this off; add more banks separated by commas.
SCRAPER_HEADED_BANKS = {x.strip().lower() for x in _env("SCRAPER_HEADED_BANKS", "hdfc").split(",") if x.strip()}
SCRAPER_TIMEOUT_S = int(_coll("SCRAPER_TIMEOUT_S", "scraper_timeout_s", 300))  # one bank scrape may run this long (a bank may override: timeout_s)
SCRAPER_CACHE_DIR = DATA_DIR / "live_cache"  # last good scrape of every bank (used when a bank site is down)
SCRAPER_CACHE_MAX_AGE_H = int(_coll("SCRAPER_CACHE_MAX_AGE_H", "cache_max_age_h", 72))  # a cached (verified) scrape older than this is not reused

# ---------------- Storage ----------------
DB_PATH = Path(_env("DB_PATH", str(DATA_DIR / "fd_agent.db")))
CURRENT_DIR = DATA_DIR / "current"  # the one live dataset (rates.csv + manifest + evidence)
STAGING_DIR = DATA_DIR / "staging"  # new data lives here until it is validated and promoted
# Daily e-mail report (python -m src.main daily-report --send). Nothing is sent unless these are set.
SMTP_HOST = _env("SMTP_HOST", "")
SMTP_PORT = int(_env("SMTP_PORT", "587"))
SMTP_USER = _env("SMTP_USER", "")
SMTP_PASSWORD = _env("SMTP_PASSWORD", "")
REPORT_FROM = _env("REPORT_FROM", "")
REPORT_TO = _env("REPORT_TO", "")  # one address or several separated by commas
# How long a day's snapshot is kept, in days (the date filter offers these days). 0 = for ever. The newest day is never removed.
SNAPSHOT_RETENTION_DAYS = int(_env("SNAPSHOT_RETENTION_DAYS", "30"))
KEEP_RUNS = int(_env("KEEP_RUNS", "60"))  # compact rate history (numbers only) kept for trend charts

# ---------------- Agent behaviour ----------------
SUPERVISOR_MAX_STEPS = int(_env("SUPERVISOR_MAX_STEPS", "30"))
COLLECTOR_MAX_STEPS = int(_env("COLLECTOR_MAX_STEPS", "10"))
COLLECT_WORKERS = int(_coll("COLLECT_WORKERS", "workers", 4))  # banks read at the same time (1 = one by one)
COLLECT_PER_HOST = int(_coll("COLLECT_PER_HOST", "per_host", 1))  # simultaneous requests allowed to the same website
COLLECT_LLM_LIMIT = int(_coll("COLLECT_LLM_LIMIT", "llm_limit", 2))  # simultaneous LLM calls during self-healing
COLLECT_RETRIES = int(_coll("COLLECT_RETRIES", "retries", 1))  # extra attempts after a temporary network problem
COLLECT_TOTAL_DEADLINE_S = int(_coll("COLLECT_TOTAL_DEADLINE_S", "total_deadline_s", 900))  # a hung bank cannot block the run longer than this
ANALYST_MAX_STEPS = int(_env("ANALYST_MAX_STEPS", "8"))
AUTO_PUBLISH_CLEAN = _bool(
    "AUTO_PUBLISH_CLEAN", True
)  # True = a clean, validated refresh replaces the live dataset automatically; flagged runs wait for a reviewer
MAX_RATE_MOVE_PP = float(_env("MAX_RATE_MOVE_PP", "1.0"))  # a bigger move vs the published rate needs human review
# True = unattended production: a run with review flags (a bank carried forward as stale, a healed layout, a big rate move, an
# effective-date mismatch) is still published automatically and the flags are kept on the run. Errors still block - e.g. our own
# Sberbank page unreadable or a failed data check - and then the previous data stays live. False = flagged runs wait for "approve".
AUTO_PUBLISH_FLAGGED = _bool("AUTO_PUBLISH_FLAGGED", True)

# ---------------- Finance domain ----------------
# A bank whose page cannot be read: reuse its newest earlier rates (marked stale) when they are at most this old; never invent a rate
CARRY_MAX_DAYS = int(_env("CARRY_MAX_DAYS", "14"))
# Business-confirmed rates (config/confirmed/<source>.csv + .json) stand in for an unreadable page only while the confirmation is this fresh
CONFIRMED_DIR = Path(_env("CONFIRMED_DIR", str(ROOT / "config" / "confirmed")))
CONFIRMED_MAX_AGE_DAYS = int(_env("CONFIRMED_MAX_AGE_DAYS", "1"))
SBER = "Sberbank corporate"
NO_LIMIT, EPS = 1e9, 1e-9
STATUSES = ["current", "proxy", "default_table", "stale"]
DEFAULT_STATUSES = ["current", "proxy", "default_table"]
TENOR_GRID = [7, 14, 30, 45, 60, 75, 89, 90, 91, 120, 150, 180, 210, 240, 270, 365, 540, 730, 1095, 1825]
AMOUNT_BUCKETS_FILE = Path(_env("AMOUNT_BUCKETS_FILE", str(ROOT / "config" / "amount_buckets.yaml")))  # fixed dashboard amount buckets + representative amounts


# ---------------- Market-intelligence thresholds (business-approved defaults; change here or in .env, no code change) ----------------
from src.domain.periods import representative_days as _period_days  # noqa: E402

MARKET_TENORS = [int(x) for x in _env("MARKET_TENORS", ",".join(str(d) for d in _period_days())).split(",")]  # days: the compare-at day of each deposit-period band (config/period_bands.yaml)
COMPETITIVE_TOLERANCE_PP = float(_env("COMPETITIVE_TOLERANCE_PP", "0.25"))  # within this of the peer median = "Competitive"
SEVERITY_LOW_BPS = float(_env("SEVERITY_LOW_BPS", "25"))  # |gap to median| <= this = Low
SEVERITY_MEDIUM_BPS = float(_env("SEVERITY_MEDIUM_BPS", "100"))  # <= this = Medium, above = High
FRESH_DAYS = int(_env("FRESH_DAYS", "30"))
AGING_DAYS = int(_env("AGING_DAYS", "90"))
TIER_HIGH_PCT = float(_env("TIER_HIGH_PCT", "7.0"))
TIER_MEDIUM_PCT = float(_env("TIER_MEDIUM_PCT", "5.5"))


# ---------------- Natural-language questions on data (NL2SQL) ----------------
NL2SQL_SEMANTIC_FILE = ROOT / "config" / "semantic_layer.yaml"
NL2SQL_AUDIT_FILE = DATA_DIR / "nl2sql_audit.jsonl"
NL2SQL_MAX_ROWS = int(_env("NL2SQL_MAX_ROWS", "200"))  # rows returned to the screen / the LLM
NL2SQL_TIMEOUT_S = float(_env("NL2SQL_TIMEOUT_S", "5"))  # one query may run this long, then it is stopped
NL2SQL_MEMORY_MB = int(_env("NL2SQL_MEMORY_MB", "256"))
NL2SQL_REPAIR_TRIES = int(_env("NL2SQL_REPAIR_TRIES", "2"))  # GigaChat may fix its own failed SQL this many times
NL2SQL_PER_MINUTE = int(_env("NL2SQL_PER_MINUTE", "20"))  # questions per user per minute
# Tier 3 (SQL written by the language model). On while testing; OFF by default in production until the golden questions
# (python scripts/nl2sql_golden.py) have been measured. Switch on with NL2SQL_GENERATED_SQL=true.
NL2SQL_GENERATED_SQL = _bool("NL2SQL_GENERATED_SQL", not PRODUCTION_MODE)
