"""Slab audit: proves that every published rate is read back EXACTLY by the comparison engine.

What it checks, per bank and per deposit type (callable and non-callable are never mixed - each source is audited on its own):
  1. conflicts   - one band listed twice with different rates, or two overlapping bands (amount x tenor) that disagree
  2. gaps        - a hole inside a bank's own published slabs (amount or tenor) - such a cell must show 'Not Available'
  3. boundaries  - at every amount boundary of the bank (just below, on, just above) and every tenor boundary (day before, first,
                   last, day after) the engine returns exactly what a direct lookup of the published rows gives
                   (a boundary belongs to the slab that starts there: lo <= amount < hi; tenor d_lo <= days <= d_hi)
  4. open top    - the top slab is open-ended ('and above') and the engine returns its rate for very large deposits
Nothing here changes data: it only reads and reports. Also provides the dynamic common grid (every distinct slab boundary of every bank)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.config import settings as S
from src.domain import market as M

TOL = 1e-6  # Rs crore: amount boundaries closer than this are the same boundary ('25.000000001' = 25)
TOP = 1e8  # an amount_hi at or above this is 'and above'


def _round(x: float) -> float:
    return round(float(x), 6)


def amount_edges(df: pd.DataFrame) -> list[float]:
    """Every distinct amount boundary used by any bank in `df` (Rs crore, sorted, the open top excluded)."""
    vals = sorted({_round(v) for v in pd.concat([df.amt_lo, df.amt_hi]) if v < TOP})
    out: list[float] = []
    for v in vals:
        if not out or v - out[-1] > TOL * 10:
            out.append(v)
    return out


def common_grid(df: pd.DataFrame) -> list[tuple[float, float]]:
    """The dynamic common comparison structure: atomic amount slabs [from, to) cut at EVERY boundary of EVERY bank - complete (no amount is
    missed) and non-overlapping. The last slab is open-ended (to = inf). A bank's rate for an atom is its published rate for any amount in it."""
    e = sorted(set(amount_edges(df)) | {0.0})
    return [(a, b) for a, b in zip(e, e[1:])] + [(e[-1], float("inf"))]


def _arrays(g: pd.DataFrame):
    return tuple(g[c].to_numpy(float) for c in ("amt_lo", "amt_hi", "d_lo", "d_hi", "rate"))


def direct_lookup(g: pd.DataFrame, amount: float, day: int):
    """Independent re-implementation of the rule, straight from the published rows: (rate | None, reason)."""
    lo, hi, dlo, dhi, r = _arrays(g)
    m = (lo <= amount) & (amount < hi) & (dlo <= day) & (day <= dhi)
    if not m.any():
        return None, "none"
    rates = {round(float(x), 4) for x in r[m]}
    return (next(iter(rates)), "ok") if len(rates) == 1 else (None, "conflict")


def audit_source(g: pd.DataFrame) -> list[dict]:
    """Findings for ONE rate table (one bank, one deposit type). Empty list = clean."""
    g = g.reset_index(drop=True)
    sid = g.source_id.iloc[0]
    out: list[dict] = []
    lo, hi, dlo, dhi, r = _arrays(g)
    n = len(g)
    # 1. conflicts: overlapping rectangles (amount x tenor) with different rates; identical duplicates are fine
    for i in range(n - 1):
        ov = (
            (np.minimum(hi[i], hi[i + 1 :]) - np.maximum(lo[i], lo[i + 1 :]) > TOL)
            & (np.minimum(dhi[i], dhi[i + 1 :]) >= np.maximum(dlo[i], dlo[i + 1 :]))
            & (np.abs(r[i] - r[i + 1 :]) > 1e-9)
        )
        for k in np.flatnonzero(ov)[:2]:
            j = i + 1 + int(k)
            out.append(
                dict(
                    source_id=sid,
                    check="conflict",
                    detail=f"{g.amt_label[i]} | {g.tenor_label[i]} = {r[i]:g}%  vs  {g.amt_label[j]} | {g.tenor_label[j]} = {r[j]:g}%",
                )
            )
    # 2. gaps inside the published slabs
    edges = sorted({_round(v) for v in np.concatenate([lo, hi]) if v < TOP})
    days = sorted({int(d) for d in np.concatenate([dlo, dhi]) if d < 1e6})
    probe_a = sorted({_round(a + TOL * 10) for a in edges} | {_round((a + b) / 2) for a, b in zip(edges, edges[1:])})
    for d in days:
        cov = np.flatnonzero((dlo <= d) & (d <= dhi))
        if not len(cov):
            continue
        top = float(lo[cov].min())
        for k in sorted(cov, key=lambda k: lo[k]):
            if lo[k] - top > 0.011:
                out.append(dict(source_id=sid, check="amount gap", detail=f"{d} days: no rate between ₹{top:g} Cr and ₹{lo[k]:g} Cr"))
                break
            top = max(top, hi[k])
    for a in probe_a:
        if a >= TOP:
            continue
        cov = np.flatnonzero((lo <= a) & (a < hi))
        if not len(cov):
            continue
        top = float(dlo[cov].min())
        for k in sorted(cov, key=lambda k: dlo[k]):
            if dlo[k] - top > 1:
                out.append(dict(source_id=sid, check="tenor gap", detail=f"₹{a:g} Cr: no rate between day {int(top)} and day {int(dlo[k])}"))
                break
            top = max(top, dhi[k])
    # 3. boundaries: engine vs direct lookup
    amounts = sorted({_round(x) for a in edges for x in (a, a + TOL * 10, max(a - TOL * 10, 0.0))} | {0.0, 1000.0, 5000.0})
    probe_d = sorted({d for x in days for d in (x - 1, x, x + 1) if d >= 1})
    rows = M.series_rows(g, amounts, probe_d, S.STATUSES)
    bad = 0
    first = None
    for e in rows.itertuples():
        want, why = direct_lookup(g, e.amount, e.tenor_days)
        got = None if pd.isna(e.rate) else float(e.rate)
        if (want is None) != (got is None) or (want is not None and abs(want - got) > 1e-9):
            bad += 1
            first = first or f"₹{e.amount:g} Cr, {e.tenor_days}d: engine {got} vs published {want} ({why})"
    if bad:
        out.append(dict(source_id=sid, check="boundary mismatch", detail=f"{bad} cells; first: {first}"))
    # 4. open top
    if (hi >= TOP).any():
        top_open = M.series_rows(g, [1000.0, 5000.0], [int(d) for d in days], S.STATUSES)
        want_ok = all(direct_lookup(g, a, d)[0] is not None for a in (1000.0, 5000.0) for d in days if ((hi >= TOP) & (dlo <= d) & (d <= dhi)).any())
        if want_ok and top_open.rate.isna().all():
            out.append(dict(source_id=sid, check="open top", detail="open-ended top slab not returned for very large deposits"))
    return out


def audit(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(summary per source, findings). Each source (bank x deposit type) is audited separately - deposit types are never mixed."""
    summ, finds = [], []
    for sid, g in df.groupby("source_id", sort=False):
        f = audit_source(g)
        finds += f
        summ.append(
            dict(
                source_id=sid,
                bank=g.bank.iloc[0],
                deposit_type=M.product_class(g["product"].iloc[0]),
                rows=len(g),
                amount_bands=len({(x, y) for x, y in zip(g.amt_lo, g.amt_hi)}),
                tenor_bands=len({(x, y) for x, y in zip(g.d_lo, g.d_hi)}),
                findings=len(f),
            )
        )
    return pd.DataFrame(summ), pd.DataFrame(finds, columns=["source_id", "check", "detail"])


def bands_report(df: pd.DataFrame) -> pd.DataFrame:
    """The amount bands each bank really publishes, one row per bank x deposit type (callable / non-callable kept apart)."""

    def lab(a, b):
        return f"₹{a:g} Cr+" if b >= TOP else (f"< ₹{b:g} Cr" if a == 0 else f"₹{a:g}–{b:g} Cr")

    rows = []
    for sid, g in df.groupby("source_id", sort=False):
        bands = sorted({(_round(x), _round(y)) for x, y in zip(g.amt_lo, g.amt_hi)})
        rows.append(
            dict(
                bank=g.bank.iloc[0],
                deposit_type=M.product_class(g["product"].iloc[0]),
                source_id=sid,
                status=g.status.iloc[0],
                effective=max((str(v) for v in g.effective if str(v) not in ("", "nan")), default=""),
                n_bands=len(bands),
                bands=" | ".join(lab(a, b) for a, b in bands),
                tenor_range=f"{int(g.d_lo.min())}–{int(g.d_hi[g.d_hi < 1e6].max())} days",
                rate_min=float(g.rate.min()),
                rate_max=float(g.rate.max()),
            )
        )
    return pd.DataFrame(rows).sort_values(["bank", "deposit_type"]).reset_index(drop=True)
