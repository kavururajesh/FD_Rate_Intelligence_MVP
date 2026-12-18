"""All comparison maths. Pure functions on the rates table - no UI, no AI. Every number shown anywhere comes from here."""

import numpy as np
import pandas as pd

from src.config.settings import DEFAULT_STATUSES, SBER, TENOR_GRID
from src.domain.buckets import amount_buckets
from src.domain.parsing import fmt_day
from src.utils.helpers import clean


# ---------- helpers ----------
def _days(days):
    return ", ".join(fmt_day(d) for d in days)


STATUS_WORDS = {"proxy": "bulk-deposit table", "default_table": "default table", "stale": "older rates"}


def _label(series, status):
    """'HDFC withdrawable (bulk-deposit table)': the source type in plain words, only when it is not an official corporate rate."""
    return series if status == "current" else f"{series} ({STATUS_WORDS.get(status, status)})"


# ---------- core lookups ----------
def rates_at(df, amount, day, statuses=DEFAULT_STATUSES):
    """Every bank's rate for one deposit amount (Rs cr) and tenor (days), best first."""
    d = df[df["status"].isin(statuses)]
    m = d[(d.amt_lo <= amount) & (amount < d.amt_hi) & (d.d_lo <= day) & (day <= d.d_hi)].copy()
    cols = ["rank", "name", "rate", "vs_sber_pp", "status", "effective", "amt_label", "tenor_label"]
    if m.empty:
        return pd.DataFrame(columns=cols)
    m["name"] = [_label(s, t) for s, t in zip(m.series, m.status)]
    conflicting = m.groupby("name")["rate"].transform(lambda r: r.round(4).nunique() > 1)
    m = m[~conflicting]  # records that disagree for this cell are blocked, never resolved with MAX
    if m.empty:
        return pd.DataFrame(columns=cols)
    m = m.sort_values("rate", ascending=False).drop_duplicates("name").reset_index(drop=True)
    m["rank"] = m["rate"].rank(method="min", ascending=False).astype(int)
    sber = m.loc[m.series == SBER, "rate"]
    m["vs_sber_pp"] = (m["rate"] - sber.iloc[0]).round(2) if len(sber) else np.nan
    return m[cols]


def grid_long(df, amounts, days, statuses=DEFAULT_STATUSES):
    """One row per (amount, tenor, bank): the rate that applies."""
    d = df[df["status"].isin(statuses)]
    names = np.array([_label(s, t) for s, t in zip(d.series, d.status)])
    series, lo, hi, a, b, r = d.series.values, d.amt_lo.values, d.amt_hi.values, d.d_lo.values, d.d_hi.values, d.rate.values
    idx, am, dy = [], [], []
    for amt in amounts:  # collect matching row positions only; build ONE frame at the end
        for day in days:
            i = np.flatnonzero((lo <= amt) & (amt < hi) & (a <= day) & (day <= b))
            if len(i):
                idx.append(i)
                am.append(np.full(len(i), amt, dtype=object))
                dy.append(np.full(len(i), day, dtype=object))
    if not idx:
        return pd.DataFrame(columns=["amount", "day", "name", "series", "rate"])
    i = np.concatenate(idx)
    f = pd.DataFrame({"amount": np.concatenate(am), "day": np.concatenate(dy), "name": names[i], "series": series[i], "r4": np.round(r[i].astype(float), 4)})
    g = f.groupby(["amount", "day", "name", "series"], as_index=False, sort=True)["r4"].agg(["min", "max"])
    g["rate"] = np.where(g["min"] == g["max"], g["min"], np.nan)  # overlapping records that DISAGREE give no rate, never the MAX
    g = g[["amount", "day", "name", "series", "rate"]]
    return g.dropna(subset=["rate"]).reset_index(drop=True)  # conflicting overlap = no rate (same rule as domain/market.py)


def amount_points(df, statuses=DEFAULT_STATUSES):
    """The common amount buckets as (probe points, {probe: label}). A probe lies strictly inside its bucket, so every bank's rate read
    there is the rate for the whole bucket (see src/domain/buckets.py)."""
    bs = amount_buckets(df, statuses)
    return [b.probe for b in bs], {b.probe: b.label for b in bs}


def comparison(df, amounts=None, days=TENOR_GRID, statuses=DEFAULT_STATUSES):
    """Per (amount, tenor): Sber rate, best peer, best peer rate, gap = Sber - best peer (pp). amounts=None: every common amount bucket."""
    if amounts is None:
        amounts = amount_points(df, statuses)[0]
    g = grid_long(df, amounts, days, statuses)
    cols = ["amount", "day", "sber", "best_peer", "best_rate", "gap"]
    if g.empty:
        return pd.DataFrame(columns=cols)
    sber = g[g.series == SBER].set_index(["amount", "day"])["rate"].rename("sber")
    peers = g[g.series != SBER]
    best = peers.loc[peers.groupby(["amount", "day"])["rate"].idxmax()].set_index(["amount", "day"])[["name", "rate"]]
    best.columns = ["best_peer", "best_rate"]
    c = pd.concat([sber, best], axis=1).reset_index()
    c["gap"] = (c["sber"] - c["best_rate"]).round(2)
    return c[cols]


def curve(df, amount, statuses=DEFAULT_STATUSES, days=TENOR_GRID):
    g = grid_long(df, [amount], days, statuses)
    return g.pivot(index="day", columns="name", values="rate").reindex(days)


# ---------- insights ----------
def scorecard(df, statuses=DEFAULT_STATUSES):
    """% of (amount, tenor) points where Sber is the highest or tied-highest, by deposit size and tenor group."""
    c = comparison(df, None, TENOR_GRID, statuses).dropna(subset=["gap"]).copy()
    c["Tenor"] = pd.cut(c["day"], [0, 91, 366, 10**6], right=False, labels=["Short (up to 90 days)", "Medium (91 days to 1 year)", "Long (over 1 year)"])
    c["Deposit size"] = pd.cut(c["amount"], [0, 3, 10, 25, 10**6], right=False, labels=["Under ₹3Cr", "₹3Cr to <10Cr", "₹10Cr to <25Cr", "₹25Cr and above"])
    c["win"] = (c["gap"] >= 0) * 100.0
    return c.pivot_table(index="Deposit size", columns="Tenor", values="win", aggfunc="mean", observed=False).round(0)


def key_findings(df, amount, statuses=DEFAULT_STATUSES):
    c = comparison(df, [amount], TENOR_GRID, statuses).dropna(subset=["gap"]).sort_values("day")
    if c.empty:
        return ["No comparable Sber and peer rates for this amount."]
    out, win = [], c[c.gap >= 0]
    if len(win):
        out.append(f"At ₹{amount:g}Cr, Sberbank pays the highest (or joint-highest) rate at {len(win)} of {len(c)} deposit periods: {_days(win.day)}.")
    else:
        out.append(f"At ₹{amount:g}Cr, Sberbank is not the highest at any of the {len(c)} deposit periods checked.")
    lose = c[c.gap < 0]
    if len(lose):
        f = lose.iloc[0]
        out.append(f"Sberbank is first overtaken at {fmt_day(f.day)}: {f.best_peer} pays {f.best_rate:g}% vs Sberbank {f.sber:g}%.")
        w = c.loc[c.gap.idxmin()]
        out.append(f"Widest shortfall: {abs(w.gap):g} percentage points at {fmt_day(w.day)} against {w.best_peer} ({w.best_rate:g}%).")
    if len(win):
        b = c.loc[c.gap.idxmax()]
        out.append(f"Biggest lead: {b.gap:g} percentage points at {fmt_day(b.day)} over {b.best_peer} ({b.best_rate:g}%).")
    s = c.set_index("day")["sber"].dropna()
    drop = s.diff()
    if len(drop) > 1 and drop.min() <= -0.5:
        d2 = drop.idxmin()
        d1 = s.index[s.index.get_loc(d2) - 1]
        out.append(f"Sberbank's own curve drops {abs(drop.min()):g} pp between {fmt_day(d1)} and {fmt_day(d2)} ({s[d1]:g}% to {s[d2]:g}%).")
    _, band = amount_points(df, statuses)
    sz = comparison(df, None, [60], statuses).dropna(subset=["sber"])
    if len(sz) > 1:
        lo, hi = sz.loc[sz.sber.idxmin()], sz.loc[sz.sber.idxmax()]
        out.append(
            f"Deposit size matters: at 60 days Sberbank pays {lo.sber:g}% for {band.get(lo.amount)} but {hi.sber:g}% for {band.get(hi.amount)} ({hi.sber - lo.sber:.2f} pp spread)."
        )
    d = df[df.status.isin(statuses) & (df.status != "current")].drop_duplicates(["series", "status"])
    if len(d):
        out.append("Comparison includes non-current sources: " + "; ".join(_label(s, t) for s, t in zip(d.series, d.status)) + ".")
    return out


def source_status(df):
    g = df.groupby(["series", "status", "effective"]).agg(rows=("rate", "size"), min_rate=("rate", "min"), max_rate=("rate", "max")).reset_index()
    return g.rename(
        columns={"series": "Bank / product", "status": "Status", "effective": "Effective date", "rows": "Rates", "min_rate": "Min %", "max_rate": "Max %"}
    )


def facts(df, amount, statuses=DEFAULT_STATUSES):
    """Everything the AI service may talk about - all computed here, nothing is left for the AI to calculate."""
    c = comparison(df, [amount], TENOR_GRID, statuses).dropna(subset=["gap"]).sort_values("day")
    full = comparison(df, None, TENOR_GRID, statuses)
    gap = full.pivot(index="amount", columns="day", values="gap")
    band = amount_points(df, statuses)[1]
    gap.index = [band.get(a, f"₹{a:g} Cr") for a in gap.index]
    gap.columns = [fmt_day(d) for d in gap.columns]
    return clean(
        {
            "selected_amount_cr": amount,
            "sber_rate_by_tenor": {fmt_day(r.day): r.sber for r in c.itertuples()},
            "best_peer_by_tenor": {fmt_day(r.day): {"bank": r.best_peer, "rate": r.best_rate, "sber_minus_peer_pp": r.gap} for r in c.itertuples()},
            "gap_grid_pp_by_amount_and_tenor": gap.to_dict("index"),
            "sber_win_share_pct": scorecard(df, statuses).to_dict("index"),
            "key_findings": key_findings(df, amount, statuses),
            "data_as_of": df.groupby("series")["effective"].first().to_dict(),
            "non_current_sources": sorted({_label(s, t) for s, t in zip(df.series, df.status) if t != "current"}),
        }
    )
