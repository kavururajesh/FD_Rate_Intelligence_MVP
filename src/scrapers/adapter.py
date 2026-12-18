"""Run a proven per-bank scraper and turn its Excel output into the app's canonical rate table.

Why a separate process: every scraper opens its own Edge window with the settings that were tested on the Sber laptop, so a crash or a
slow bank page can never take the web server down. One scrape can feed several sources (ICICI: callable + non-callable); the result is
shared for a few minutes so the browser is opened once.

Safety net: the last good scrape of every bank is kept in data/live_cache. If the bank site cannot be read later (network, VPN,
site down) that copy is used and clearly marked, so a refresh never silently loses a bank."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import openpyxl  # noqa: F401  - loaded ONCE here: pandas imports it lazily, and two banks finishing at the same moment in parallel

#   threads could hit a half-imported module ("partially initialized module 'openpyxl'")
import pandas as pd

from src.config import settings as S
from src.config.logging_config import get_logger
from src.domain.schema import COLUMNS
from src.scrapers.common.schema import validate_rates
from src.utils.helpers import now_iso

log = get_logger(__name__)

BANKS_PKG = "src.scrapers.banks"
BANKS_DIR = Path(__file__).resolve().parent / "banks"


def available_scrapers() -> tuple:
    """Every scraper module in src/scrapers/banks. A new bank file is picked up automatically - nothing to register in code."""
    return tuple(sorted(p.stem for p in BANKS_DIR.glob("*.py") if not p.stem.startswith("_")))


NAMES = available_scrapers()  # snapshot at import (tests); scrape_raw() always looks again
_LOCK = threading.Lock()
_RUN_LOCKS: dict[str, threading.Lock] = {}
_MEMO: dict[str, dict] = {}  # scraper -> {"at": epoch, "res": ScrapeRaw}
MEMO_SECONDS = 600


class ScrapeError(RuntimeError):
    pass


@dataclass
class ScrapeRaw:
    rates: pd.DataFrame  # the scraper's "Rates" sheet, unchanged
    out_dir: Path
    log_tail: str = ""
    from_cache: bool = False
    cached_at: str = ""
    seconds: float = 0.0


@dataclass
class ScrapeOutput:
    df: pd.DataFrame  # canonical rows (src.domain.schema.COLUMNS)
    effective: str = ""
    evidence: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    from_cache: bool = False
    seconds: float = 0.0


# ------------------------------------------------------------------ running the scraper
def _command(name: str, out_dir: Path) -> list[str]:
    cmd = [sys.executable, "-m", f"{BANKS_PKG}.{name}", "--out-dir", str(out_dir)]
    if S.BROWSER_CHANNEL and S.BROWSER_CHANNEL != "chromium":
        cmd += ["--channel", S.BROWSER_CHANNEL]
    if S.SCRAPER_HEADED or name in S.SCRAPER_HEADED_BANKS:
        cmd += ["--headed"]
    return cmd


def _run_process(name: str, timeout_s: int = 0) -> ScrapeRaw:
    """Run one bank's scraper in its OWN process (a crash, hang or browser problem there can never affect another bank or the server)."""
    timeout_s = int(timeout_s or S.SCRAPER_TIMEOUT_S)
    out_dir = Path(tempfile.mkdtemp(prefix=f"scrape_{name}_"))
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    t0 = time.time()
    try:
        p = subprocess.run(
            _command(name, out_dir), cwd=str(S.ROOT), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout_s
        )
    except subprocess.TimeoutExpired:
        raise ScrapeError(f"{name}: the bank page did not finish within {timeout_s}s (timeout)") from None
    except FileNotFoundError as e:
        raise ScrapeError(f"{name}: cannot start the scraper ({e})") from e
    tail = "\n".join((p.stdout or "").strip().splitlines()[-12:] + (p.stderr or "").strip().splitlines()[-6:])
    files = sorted(out_dir.glob(f"{name}_fd_rates_*.xlsx"))
    if p.returncode != 0 or not files:
        why = (p.stderr or p.stdout or "no output").strip().splitlines()
        raise ScrapeError(f"{name}: scraper stopped ({why[-1][:220] if why else 'no output'})")
    rates = pd.read_excel(files[-1], sheet_name="Rates")
    problems = validate_rates(rates)  # the common contract, checked again by the pipeline
    if problems:
        raise ScrapeError(f"{name}: output failed the standard schema: {'; '.join(problems)[:300]}")
    return ScrapeRaw(rates, out_dir, tail, seconds=round(time.time() - t0, 1))


def _source_fingerprint() -> str:
    """The settings that decide which page a scraper reads (today: Sberbank's SBER_RATE_URL). A cached copy is valid only for the same page."""
    return os.environ.get("SBER_RATE_URL", "").strip()


def _cache_paths(name: str):
    d = Path(S.SCRAPER_CACHE_DIR)
    return d / f"{name}.xlsx", d / f"{name}.json"


def _save_cache(name: str, raw: ScrapeRaw):
    try:
        x, j = _cache_paths(name)
        x.parent.mkdir(parents=True, exist_ok=True)
        raw.rates.to_excel(x, sheet_name="Rates", index=False)
        pngs = sorted(raw.out_dir.glob("*.png"))
        if pngs:
            shutil.copy(pngs[-1], x.with_suffix(".png"))
        j.write_text(json.dumps(dict(saved=now_iso(), epoch=time.time(), rows=int(len(raw.rates)), source=_source_fingerprint())), encoding="utf-8")
    except Exception as e:  # a cache problem must never fail a good scrape
        log.warning("could not save the scrape cache for %s: %s", name, e)


def _load_cache(name: str) -> ScrapeRaw | None:
    x, j = _cache_paths(name)
    if not x.exists() or not j.exists():
        return None
    meta = json.loads(j.read_text(encoding="utf-8"))
    if meta.get("source", "") != _source_fingerprint():  # the rate page was changed in the settings: never reuse a copy of the old page
        return None
    if time.time() - meta.get("epoch", 0) > S.SCRAPER_CACHE_MAX_AGE_H * 3600:
        return None
    return ScrapeRaw(pd.read_excel(x, sheet_name="Rates"), x.parent, from_cache=True, cached_at=meta.get("saved", ""))


def scrape_raw(name: str, force: bool = False, timeout_s: int = 0) -> ScrapeRaw:
    """The scraper's rate table, already checked against the standard schema. Runs the scraper at most once per few minutes per bank
    (one run feeds all sources of that bank). If the live read fails, the last VERIFIED copy (data/live_cache) is used and flagged."""
    if name not in available_scrapers():
        raise ScrapeError(f"unknown scraper '{name}': no file src/scrapers/banks/{name}.py (available: {', '.join(available_scrapers())})")
    with _LOCK:
        lock = _RUN_LOCKS.setdefault(name, threading.Lock())
    with lock:
        memo = _MEMO.get(name)
        if memo and not force and time.time() - memo["at"] < MEMO_SECONDS:
            return memo["res"]
        try:
            raw = _run_process(name, timeout_s)
            _save_cache(name, raw)  # only reached when the output passed the schema check
        except ScrapeError as e:
            cached = _load_cache(name)
            if cached is None:
                raise
            cached.log_tail = f"live read failed: {e}"
            raw = cached
        _MEMO[name] = dict(at=time.time(), res=raw)
        return raw


def clear_memo():
    _MEMO.clear()


# ------------------------------------------------------------------ rows -> canonical table
def to_canonical(raw_rates: pd.DataFrame, source, name: str) -> pd.DataFrame:
    """Keep this source's rows and rename the columns to the app's standard table. Original bank labels are preserved."""
    df = raw_rates.copy()
    flt = dict(source.scrape_filter or {})  # set per source in config/banks.yaml (`filter`)
    for col, want in flt.items():
        if col not in df.columns:
            raise ScrapeError(f"{source.id}: filter column '{col}' is not in the {name} scraper output (columns: {', '.join(map(str, df.columns))})")
        df = df[df[col].astype(str).str.lower() == str(want).lower()]
    df = df.dropna(subset=["rate_pct", "amount_min_cr", "amount_max_cr", "tenor_min_days", "tenor_max_days"])
    if df.empty:
        raise ScrapeError(f"{source.id}: no rows left after selecting {flt} (did the bank change its page?)")
    eff = (
        df["effective"].astype(object).where(df["effective"].notna(), "").astype(str) if "effective" in df.columns else pd.Series("", index=df.index)
    )  # text first, then fill (pandas 4 refuses "" in a float column)
    out = pd.DataFrame(
        {
            "source_id": source.id,
            "bank": source.bank,
            "product": source.product,
            "series": f"{source.bank} {source.product}",
            "status": source.status,
            "effective": eff.values,
            "amt_label": df["amount_band"].astype(str).str.strip().values,
            "tenor_label": df["tenor_label"].astype(str).str.strip().values,
            "amt_lo": df["amount_min_cr"].astype(float).round(6).values,
            "amt_hi": df["amount_max_cr"].astype(float).round(6).values,
            "d_lo": df["tenor_min_days"].astype(int).values,
            "d_hi": df["tenor_max_days"].astype(int).values,
            "rate": df["rate_pct"].astype(float).values,
        }
    )
    out = out.drop_duplicates(["amt_label", "tenor_label"], keep="first")
    return out[COLUMNS].reset_index(drop=True)


def scrape(source, run_id: str = "", evidence_dir=None, force: bool = False) -> ScrapeOutput:
    """Collect one source through its scraper. Raises ScrapeError when nothing usable could be read (and no cached copy exists)."""
    name = source.scraper
    raw = scrape_raw(name, force=force, timeout_s=getattr(source, "timeout_s", 0))
    df = to_canonical(raw.rates, source, name)
    warnings = []
    if raw.from_cache:
        warnings.append(
            f"the bank site could not be read now; using the last good read from {raw.cached_at[:16].replace('T', ' ')}"
            + (f" ({raw.log_tail[:160]})" if raw.log_tail else "")
        )
    evidence = dict(
        url=source.url,
        retrieved_at=raw.cached_at or now_iso(),
        n_tables=int(df.amt_label.nunique()),
        title=f"{source.bank} (scraper: {name})",
        effective_detected=_latest(df.effective),
    )
    try:  # screenshot proof for the review screen
        if evidence_dir is not None:
            d = Path(evidence_dir) / run_id / "evidence"
            d.mkdir(parents=True, exist_ok=True)
            pngs = sorted(raw.out_dir.glob("*.png"))
            if pngs:
                shutil.copy(pngs[-1], d / f"{source.id}.png")
                evidence["screenshot"] = str(d / f"{source.id}.png")
    except Exception as e:
        evidence["evidence_error"] = str(e)
    return ScrapeOutput(df, _latest(df.effective), evidence, warnings, raw.from_cache, raw.seconds)


def _latest(series) -> str:
    vals = sorted({str(v) for v in series if str(v) and str(v) != "nan"})
    return vals[-1] if vals else ""
