"""Business-confirmed rates: a table a person has checked against the bank's official page, used ONLY when the automatic reading of that
page fails (for example Sberbank's own page cannot be opened from the machine that runs the refresh).

    config/confirmed/<source_id>.csv   the rates, in the standard 13-column table
    config/confirmed/<source_id>.json  {"confirmed_on": "2026-12-09", "confirmed_by": "...", "evidence": "..."}

Rules that keep this honest:
  * it is used only after the automatic reading failed - a page that reads fine always wins;
  * the confirmation expires: older than CONFIRMED_MAX_AGE_DAYS (default 1) it is ignored and the run is blocked again,
    so a person has to look at the official page and re-confirm:  python -m src.main confirm-rates sber_corporate "<your name>"
  * a run that uses it is never published silently: it waits for approval with the reason written in the review notes."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd

from src.config import settings as S
from src.domain.schema import COLUMNS


class ConfirmedRatesError(ValueError):
    pass


def _paths(source_id: str, folder: Path | None = None):
    d = Path(folder or S.CONFIRMED_DIR)
    return d / f"{source_id}.csv", d / f"{source_id}.json"


def _problems(df: pd.DataFrame, source_id: str) -> list:
    """The same business checks every rate table passes: sane rates, ordered bands, one rate per band, the right source."""
    bad = []
    if set(df.source_id) != {source_id}:
        bad.append("wrong source id")
    if ((df.rate < 0) | (df.rate > 25)).any():
        bad.append("rates must be between 0 and 25 (% p.a.)")
    if (df.amt_lo >= df.amt_hi).any() or (df.d_lo > df.d_hi).any() or (df.amt_lo < 0).any() or (df.d_lo < 0).any():
        bad.append("each row needs amt_lo < amt_hi and d_lo <= d_hi, both not negative")
    if df[["bank", "product", "series", "source_id"]].isna().any().any():
        bad.append("bank, product, series and source_id cannot be blank")
    if (df.groupby(["series", "amt_lo", "amt_hi", "d_lo", "d_hi"]).rate.nunique() > 1).any():
        bad.append("a band is listed twice with different rates")
    return bad


def load(source_id: str, today: date | None = None, folder: Path | None = None):
    """(rates, meta, why_not): the confirmed table when one exists and is still valid, else (None, None, reason)."""
    csv, meta_file = _paths(source_id, folder)
    if not csv.exists() or not meta_file.exists():
        return None, None, "no business-confirmed rates are stored for it"
    try:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        on = date.fromisoformat(str(meta["confirmed_on"]))
    except Exception:
        return None, None, "its confirmation file is unreadable (confirmed_on must look like 2026-12-09)"
    today = today or date.today()
    age = (today - on).days
    if age < 0:
        return None, None, f"its confirmation is dated in the future ({on})"
    if age > S.CONFIRMED_MAX_AGE_DAYS:
        return None, None, f"its business confirmation of {on} is {age} days old (limit {S.CONFIRMED_MAX_AGE_DAYS}) - look at the official page and confirm again"
    try:
        df = pd.read_csv(csv)
        miss = [c for c in COLUMNS if c not in df.columns]
        if miss or df.empty or df[["amt_lo", "amt_hi", "d_lo", "d_hi", "rate"]].isna().any().any():
            return None, None, f"its confirmed table is incomplete {miss or ''}".strip()
        df["effective"] = df["effective"].fillna("").astype(str)
        problems = _problems(df, source_id)
        if problems:
            return None, None, "its confirmed table failed the rate checks: " + "; ".join(problems)
    except Exception as e:  # unreadable file: never let it crash a run
        return None, None, f"its confirmed table cannot be read ({e})"
    df = df[COLUMNS].copy()
    df["status"] = "current"
    df["effective"] = str(on)  # the day a person last saw exactly these rates on the official page
    return df, dict(meta, confirmed_on=str(on)), ""


def confirm(source_id: str, by: str, evidence: str = "", today: date | None = None, folder: Path | None = None) -> dict:
    """A person has just checked the stored table against the official page: stamp today's date on it."""
    csv, meta_file = _paths(source_id, folder)
    if not csv.exists():
        raise ConfirmedRatesError(f"no confirmed table: {csv}")
    if not by.strip():
        raise ConfirmedRatesError("say who confirmed it")
    old = json.loads(meta_file.read_text(encoding="utf-8")) if meta_file.exists() else {}
    meta = dict(old, confirmed_on=(today or date.today()).isoformat(), confirmed_by=by.strip(), evidence=evidence.strip() or old.get("evidence", ""))
    meta_file.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    return meta
