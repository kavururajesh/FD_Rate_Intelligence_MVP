"""Market-intelligence engine: Sberbank vs peers on the fixed amount buckets (config/amount_buckets.yaml) x tenors (the useful parts of the Databricks dashboard).

Differences from the Databricks SQL, on purpose:
  * a rate is NEVER chosen with MAX() when several records overlap: identical duplicates are fine, CONFLICTING ones block the cell
    (match_quality = 'Conflicting overlap', no rate) so that nobody ranks on a favourable guess;
  * each bank is represented by ONE explicit product per comparison (policy: callable | noncallable | best). 'best' is allowed but is
    labelled, never the silent default;
  * ranking uses a documented tie rule: rank = 1 + number of peers that pay STRICTLY more (joint leaders share rank 1);
  * every threshold comes from settings, so the business can change it without touching code.
Amounts: by default one row per fixed bucket, valued at the bucket's representative deposit amount (each bank's EXACT published rate for that
deposit), plus the range of rates the bank publishes inside the bucket (with the exact sub-ranges when it has more than one rate). An explicit amount is matched exactly.
Matching: amount lo <= x < hi, tenor d_lo <= t <= d_hi. 1 percentage point = 100 basis points.
Cost estimate: simple interest, actual/365:  amount(Rs Cr) x bps x days / 36500 = Rs lakh   (10 Cr x 100 bps x 365 d = 10 lakh)."""

from collections.abc import Iterable
from datetime import date

import numpy as np
import pandas as pd

from src.config import settings as S
from src.domain.buckets import Bucket, amount_buckets, describe_subranges, label_for, rates_in_bucket, subranges_in_bucket
from src.domain.periods import label_for as fmt_day

POLICIES = ("callable", "noncallable", "best")
POSITIONS = ("Leader", "Competitive", "Lagging", "Not comparable")
SEVERITIES = ("Low", "Medium", "High", "Not comparable")
TENOR_GROUPS = (("Short (up to 90 days)", 0, 90), ("Medium (91 days to 1 year)", 91, 365), ("Long (over 1 year)", 366, 10**9))


def tenor_group(days: int) -> str:
    return next(n for n, lo, hi in TENOR_GROUPS if lo <= days <= hi)


def amount_label(a: float) -> str:
    return f"₹{a:g} Cr"


def product_class(product: str) -> str:
    """Deposit type of a product: 'callable' (early withdrawal allowed) or 'noncallable' (early withdrawal restricted).
    Every configured product belongs to exactly one - the two are never mixed or substituted. 'any' only for an unrecognised product name."""
    p = str(product).lower()
    if p.startswith("non"):  # noncallable, nonwithdrawable
        return "noncallable"
    return "callable" if p.startswith(("callable", "withdrawable", "corporate")) else "any"


def of_type(df: pd.DataFrame | None, policy: str) -> pd.DataFrame | None:
    """Only the tables of one deposit type (callable or noncallable), so every bank is there once. 'best' keeps both types."""
    if df is None or df.empty or policy == "best":
        return df
    return df[[product_class(p) in (policy, "any") for p in df["product"]]]


def _freshness(effective, today: date) -> (object, str):
    try:
        d = (today - pd.to_datetime(effective).date()).days
    except Exception:
        return None, "Unknown"
    return d, "Fresh" if d <= S.FRESH_DAYS else "Aging" if d <= S.AGING_DAYS else "Stale"


def _match(g: pd.DataFrame, amt: float, day: int):
    m = g[(g.amt_lo <= amt) & (amt < g.amt_hi) & (g.d_lo <= day) & (day <= g.d_hi)]
    if m.empty:
        return None, "No coverage", 0, ""
    rates = sorted(set(round(float(r), 4) for r in m.rate))
    recs = " ; ".join(f"{a} | {t} = {r:g}%" for a, t, r in zip(m.amt_label, m.tenor_label, m.rate))
    if len(rates) > 1:
        return None, "Conflicting overlap", len(m), recs  # blocked: never pick a favourable rate silently
    return rates[0], "Single match" if len(m) == 1 else "Overlap (same rate)", len(m), recs


def _match_arrays(a, amt: float, day: int):
    """Same rule as _match, on plain arrays (lo, hi, dlo, dhi, rate, amt_label, tenor_label) - ~50x faster than filtering a DataFrame per cell."""
    lo, hi, dlo, dhi, rate, al, tl = a
    idx = np.flatnonzero((lo <= amt) & (amt < hi) & (dlo <= day) & (day <= dhi))
    if not len(idx):
        return None, "No coverage", 0, ""
    rates = sorted(set(round(float(rate[i]), 4) for i in idx))
    recs = " ; ".join(f"{al[i]} | {tl[i]} = {rate[i]:g}%" for i in idx)
    if len(rates) > 1:
        return None, "Conflicting overlap", len(idx), recs  # blocked: never pick a favourable rate silently
    return rates[0], "Single match" if len(idx) == 1 else "Overlap (same rate)", len(idx), recs


def series_rows(
    df: pd.DataFrame,
    amounts: Iterable[float],
    tenors: Iterable[int],
    statuses: Iterable[str],
    today: date | None = None,
    ranges: dict[float, Bucket] | None = None,
) -> pd.DataFrame:
    """One row per (series, amount, tenor): the EXACT rate for a deposit of that amount, and how sure we are.
    ranges: {representative amount -> its bucket}; for those amounts the distinct rates the bank publishes inside the bucket are added."""
    ranges = ranges or {}
    today = today or date.today()
    d = df[df.status.isin(list(statuses))]
    out = []
    for (bank, product, series, status, src), g in d.groupby(["bank", "product", "series", "status", "source_id"], sort=False):
        eff = max((str(v) for v in g.effective.dropna() if str(v).strip() and str(v).lower() != "nan"), default="")
        days_old, fresh = _freshness(eff, today)
        arr = (
            g.amt_lo.to_numpy(float),
            g.amt_hi.to_numpy(float),
            g.d_lo.to_numpy(float),
            g.d_hi.to_numpy(float),
            g.rate.to_numpy(float),
            g.amt_label.astype(str).tolist(),
            g.tenor_label.astype(str).tolist(),
        )
        pclass = product_class(product)
        for amt in amounts:
            for day in tenors:
                rate, quality, n, recs = _match_arrays(arr, amt, day)
                rng, detail = [], ""
                if amt in ranges:  # standard slab: every rate the bank pays inside it
                    t = (arr[2] <= day) & (day <= arr[3])
                    rng = rates_in_bucket(arr[0][t], arr[1][t], arr[4][t], ranges[amt])
                    if len(rng) > 1:  # more than one rate: keep the exact sub-ranges
                        detail = describe_subranges(subranges_in_bucket(arr[0][t], arr[1][t], arr[4][t], ranges[amt]))
                out.append(
                    dict(
                        amount=float(amt),
                        tenor_days=int(day),
                        bank=bank,
                        product=product,
                        series=series,
                        status=status,
                        source_id=src,
                        pclass=pclass,
                        effective=eff,
                        days_old=days_old,
                        freshness=fresh,
                        rate=rate,
                        match_quality=quality,
                        n_match=n,
                        matched_records=recs,
                        bucket_rate_min=rng[0] if rng else None,
                        bucket_rate_max=rng[-1] if rng else None,
                        bucket_rates=len(rng),
                        bucket_detail=detail,
                    )
                )
    cols = [
        "amount",
        "tenor_days",
        "bank",
        "product",
        "series",
        "status",
        "source_id",
        "pclass",
        "effective",
        "days_old",
        "freshness",
        "rate",
        "match_quality",
        "n_match",
        "matched_records",
        "bucket_rate_min",
        "bucket_rate_max",
        "bucket_rates",
        "bucket_detail",
    ]
    return pd.DataFrame(out, columns=cols)


def pick_products(rows: pd.DataFrame, policy: str = "callable") -> pd.DataFrame:
    """One row per (bank, amount, tenor). Policy decides which product represents a bank; 'any' products (e.g. Sberbank corporate) fit every policy."""
    if policy not in POLICIES:
        raise ValueError(f"policy must be one of {POLICIES}")
    if rows.empty:
        return rows.assign(product_note="")
    r = rows if policy == "best" else rows[rows.pclass.isin([policy, "any"])]
    absent = pd.DataFrame()
    if policy != "best":  # a bank with NO product of this deposit type stays in the table as 'Not Available' - never filled with the other type
        absent = rows[~rows.bank.isin(set(r.bank))].drop_duplicates(["bank", "amount", "tenor_days"])
    groups: dict[tuple, list] = {}
    for rec in r.to_dict("records"):  # plain dicts: grouping ~360 small groups is far faster than pandas groupby + sort
        groups.setdefault((rec["bank"], rec["amount"], rec["tenor_days"]), []).append(rec)
    out = []
    for g in groups.values():
        have = [x for x in g if x["rate"] is not None and not pd.isna(x["rate"])]
        note = ""
        if not have:  # nothing usable: show the most informative reason (conflict beats no coverage)
            pick = next((x for x in g if x["match_quality"] == "Conflicting overlap"), g[0])
        elif len(have) == 1:
            pick = have[0]
        else:  # several products are valid: only 'best' (or an unavoidable tie) picks the highest - and says so
            top = max(x["rate"] for x in have)
            pick = next(x for x in have if x["rate"] == top)
            note = "best of: " + ", ".join(f"{x['product']} {x['rate']:g}%" for x in have)
        out.append({**pick, "product_note": note})
    for rec in absent.to_dict("records"):
        none = {k: None for k in ("rate", "effective", "days_old", "bucket_rate_min", "bucket_rate_max")}
        out.append(
            {
                **rec,
                **none,
                "product": f"No {policy} deposit published",
                "series": f"{rec['bank']} (no {policy})",
                "pclass": policy,
                "freshness": "Unknown",
                "match_quality": "Not offered",
                "n_match": 0,
                "matched_records": "",
                "bucket_rates": 0,
                "bucket_detail": "",
                "product_note": "Not Available",
            }
        )
    return pd.DataFrame(out, columns=list(r.columns) + ["product_note"])


def scenarios(
    df: pd.DataFrame,
    amounts=None,
    tenors=None,
    statuses=None,
    policy: str = "callable",
    adj_bps: float = 0.0,
    banks: list[str] | None = None,
    today: date | None = None,
) -> dict[str, pd.DataFrame]:
    """Returns {'rows': one row per bank x amount x tenor (with gap to Sberbank), 'scen': one row per amount x tenor (the benchmark)}.
    amounts: None = every fixed bucket at its representative amount; otherwise these exact deposit amounts (Rs crore)."""
    tenors = list(tenors or S.MARKET_TENORS)
    statuses = list(statuses or S.DEFAULT_STATUSES)
    buckets = amount_buckets()
    amounts = [b.rep for b in buckets] if not amounts else list(dict.fromkeys(float(a) for a in amounts))
    reps = {b.rep: b for b in buckets}
    bands = {a: label_for(a, buckets) for a in amounts}
    data = df if not banks else df[df.bank.isin(set(banks) | {"Sberbank"})]
    banklevel = pick_products(series_rows(data, amounts, tenors, statuses, today, {a: reps[a] for a in amounts if a in reps}), policy)
    if banklevel.empty:
        return dict(rows=banklevel, scen=pd.DataFrame())
    srows = []
    for (amt, day), g in banklevel.groupby(["amount", "tenor_days"], sort=False):
        sb = g[g.bank == "Sberbank"]
        sb_rate = float(sb.rate.iloc[0]) if len(sb) and pd.notna(sb.rate.iloc[0]) else None
        peers = g[(g.bank != "Sberbank") & g.rate.notna()]
        pr = peers.rate.astype(float)
        n = len(peers)
        med, mx, mn = (float(pr.median()), float(pr.max()), float(pr.min())) if n else (None,) * 3
        best = sorted(peers.loc[pr == pr.max(), "bank"]) if n else []
        rank = 1 + int((pr > sb_rate).sum()) if sb_rate is not None else None
        pos = (
            "Not comparable"
            if sb_rate is None or n == 0
            else "Leader"
            if sb_rate >= mx
            else "Competitive"
            if sb_rate >= med - S.COMPETITIVE_TOLERANCE_PP
            else "Lagging"
        )
        gap_med = None if pos == "Not comparable" else round((sb_rate - med) * 100, 1)
        sev = (
            "Not comparable"
            if gap_med is None
            else "Low"
            if abs(gap_med) <= S.SEVERITY_LOW_BPS
            else "Medium"
            if abs(gap_med) <= S.SEVERITY_MEDIUM_BPS
            else "High"
        )
        bps_lead = None if pos == "Not comparable" else round(max(0.0, (mx - sb_rate) * 100), 1)
        proj = adj_gap = cost_adj = cost_lead = None
        if sb_rate is not None:
            adj_rate = sb_rate + adj_bps / 100.0
            proj = 1 + int((pr > adj_rate + 1e-9).sum())
            adj_gap = None if med is None else round((adj_rate - med) * 100, 1)
            cost_adj = round(amt * adj_bps * day / 36500.0, 2)  # per deposit of this amount (simple interest, actual/365)
            cost_lead = None if bps_lead is None else round(amt * bps_lead * day / 36500.0, 2)
        srows.append(
            dict(
                amount=amt,
                amount_band=bands.get(amt, amount_label(amt)),
                tenor_days=day,
                tenor_label=fmt_day(day),
                tenor_group=tenor_group(day),
                scenario_id=f"{bands.get(amt, amount_label(amt))} · {fmt_day(day)}",
                sb_rate=sb_rate,
                sb_rank=rank,
                peer_count=n,
                ranked=n + (1 if sb_rate is not None else 0),
                peer_median=med,
                peer_max=mx,
                peer_min=mn,
                peer_avg=None if not n else float(pr.mean()),
                peer_dispersion_bps=None if n < 2 else round(float(pr.std(ddof=0)) * 100, 1),
                best_peer_bank=" / ".join(best),
                position=pos,
                gap_median_bps=gap_med,
                gap_best_bps=None if pos == "Not comparable" else round((sb_rate - mx) * 100, 1),
                bps_to_median=None if gap_med is None else round(max(0.0, -gap_med), 1),
                bps_to_lead=bps_lead,
                severity=sev,
                sufficiency="No Sberbank rate" if sb_rate is None else "No peers" if n == 0 else "Single competitor" if n == 1 else "Multiple competitors",
                adj_bps=adj_bps,
                sb_rate_adj=None if sb_rate is None else round(sb_rate + adj_bps / 100.0, 3),
                proj_rank=proj,
                rank_improvement=None if proj is None or rank is None else rank - proj,
                adj_gap_median_bps=adj_gap,
                adj_cost_lakh=cost_adj,
                cost_to_lead_lakh=cost_lead,
                cost_basis_cr=amt,
                peers_varying_in_bucket=int((peers.bucket_rates.fillna(0) > 1).sum()) if "bucket_rates" in peers else 0,
            )
        )
    scen = pd.DataFrame(srows)
    sbmap = scen.set_index(["amount", "tenor_days"])["sb_rate"]
    banklevel = banklevel.join(sbmap, on=["amount", "tenor_days"])
    banklevel["gap_bps"] = np.where(
        banklevel.rate.notna() & banklevel.sb_rate.notna() & (banklevel.bank != "Sberbank"), ((banklevel.sb_rate - banklevel.rate) * 100).round(1), np.nan
    )

    def tier(r):
        return "No rate" if pd.isna(r) else "High" if r >= S.TIER_HIGH_PCT else "Medium" if r >= S.TIER_MEDIUM_PCT else "Low"

    banklevel["rate_tier"] = banklevel.rate.map(tier)
    banklevel["tenor_label"] = banklevel.tenor_days.map(fmt_day)
    banklevel["amount_band"] = banklevel.amount.map(lambda a: bands.get(a, amount_label(a)))
    banklevel["scenario_id"] = [f"{bands.get(a, amount_label(a))} · {fmt_day(t)}" for a, t in zip(banklevel.amount, banklevel.tenor_days)]
    return dict(rows=banklevel.drop(columns=["sb_rate"]), scen=scen)


def filter_scen(scen: pd.DataFrame, position=None, severity=None, group=None, amounts=None, tenors=None) -> pd.DataFrame:
    s = scen
    if position:
        s = s[s.position == position]
    if severity:
        s = s[s.severity == severity]
    if group:
        s = s[s.tenor_group == group]
    if amounts:
        s = s[s.amount.isin(amounts)]
    if tenors:
        s = s[s.tenor_days.isin(tenors)]
    return s


def slab_note(rows: pd.DataFrame, amount: float, tenor: int | None = None) -> str | None:
    """One plain sentence when a bank (Sberbank included) pays more than one rate inside the selected standard slab.
    The chart value is the bank's exact rate for a typical deposit in the slab; this note gives the exact sub-ranges, so no rate is hidden.
    tenor=None: any period on the chart. Returns None when every bank has one rate in the slab."""
    if rows is None or rows.empty or "bucket_detail" not in rows:
        return None
    r = rows[(rows.amount == amount) & (rows.bucket_detail.astype(str) != "")]
    if tenor is not None:
        r = r[r.tenor_days == tenor]
    if r.empty:
        return None
    band = str(r.amount_band.iloc[0]) if "amount_band" in r else f"₹{amount:g} Cr"
    if tenor is not None:  # one period: list each bank's exact sub-ranges
        parts = [f"{b} ({d})" for b, d in zip(r.bank, r.bucket_detail)]
        who = "1 bank pays" if len(parts) == 1 else f"{len(parts)} banks pay"
        return (
            f"Within {band} at {fmt_day(tenor)}, {who} more than one rate: "
            + "; ".join(parts)
            + f". Values shown are each bank's exact rate at ₹{amount:g} Cr."
        )
    banks = sorted(set(r.bank))
    periods = sorted(set(r.tenor_days))
    verb = "pays" if len(banks) == 1 else "pay"
    return (
        f"Within {band}, {', '.join(banks)} {verb} more than one rate at {len(periods)} period{'s' if len(periods) > 1 else ''} ({', '.join(fmt_day(d) for d in periods[:6])}"
        f"{' ...' if len(periods) > 6 else ''}). Values shown are each bank's exact rate at ₹{amount:g} Cr; Bank comparison lists the exact sub-ranges."
    )


def period_ranges(df: pd.DataFrame, rows: pd.DataFrame, amount: float, tenor: int, lo: int, hi: int) -> list[dict]:
    """Each bank's exact published rates inside a deposit-period band, with the exact days they apply to (clipped to the band).
    The headline compares banks at one day of the band; this lists every rate the bank publishes between the band's first and last day,
    so a rate change inside the band (for example 31-45 days vs 46-90 days) is never hidden. Days the bank does not publish are left out."""
    out = []
    r = rows[(rows.amount == amount) & (rows.tenor_days == tenor) & rows.rate.notna()]
    for _, b in r.iterrows():
        t = df[(df.series == b["series"]) & (df.source_id == b["source_id"]) & (df.status == b["status"]) & (df.amt_lo <= amount) & (amount < df.amt_hi)]
        t = t[(t.d_hi >= lo) & (t.d_lo <= hi)].sort_values("d_lo")
        segs = []
        for _, x in t.iterrows():
            a, z, v = max(int(x.d_lo), lo), min(int(x.d_hi), hi), float(x.rate)
            if segs and segs[-1]["rate"] == v and a <= segs[-1]["to_day"] + 1:
                segs[-1]["to_day"] = max(segs[-1]["to_day"], z)
            else:
                segs.append(dict(from_day=a, to_day=z, rate=v))
        for s in segs:
            s["days"] = f"{s['from_day']}-{s['to_day']} days" if s["from_day"] != s["to_day"] else f"{s['from_day']} days"
        out.append(dict(bank=b["bank"], ranges=segs, varies=len(segs) > 1))
    return out


def grid_slab_note(rows: pd.DataFrame, bank: str | None = None, tenor: int | None = None) -> str | None:
    """Note for charts that cover every standard slab (heatmap, Sberbank pricing): where a bank pays more than one rate inside a slab."""
    if rows is None or rows.empty or "bucket_detail" not in rows:
        return None
    r = rows[rows.bucket_detail.astype(str) != ""]
    if bank:
        r = r[r.bank == bank]
    if tenor is not None:
        r = r[r.tenor_days == tenor]
    if r.empty:
        return None
    cells = r.drop_duplicates(["amount", "tenor_days"])
    ex = r.iloc[0]
    names = sorted(set(r.bank))
    who = f"{names[0]} pays" if len(names) == 1 else f"{', '.join(names)} pay"
    n = len(cells)
    return (
        f"In {n} slab and period case{'s' if n > 1 else ''}, {who} more than one rate inside the standard slab "
        f"(for example {ex.bank} at {ex.amount_band}, {fmt_day(int(ex.tenor_days))}: {ex.bucket_detail}). "
        f"Values shown are the exact rate at each slab's typical amount."
    )


def headline(scen: pd.DataFrame, amount: float, tenor: int) -> dict:
    """The five numbers on the overview, for one selected amount x tenor, plus the average over the filtered scenarios (labelled as such)."""
    one = scen[(scen.amount == amount) & (scen.tenor_days == tenor)]
    h = dict(amount=amount, tenor_days=tenor, tenor_label=fmt_day(tenor), scenarios=int(len(scen)))
    if len(one):
        r = one.iloc[0]
        h.update(
            sb_rate=r.sb_rate,
            rank=r.sb_rank,
            ranked=r.ranked,
            peer_median=r.peer_median,
            peer_max=r.peer_max,
            best_peer=r.best_peer_bank,
            gap_median_bps=r.gap_median_bps,
            bps_to_lead=r.bps_to_lead,
            position=r.position,
        )
    comp = scen[scen.position != "Not comparable"]
    h.update(
        avg_gap_median_bps=None if comp.empty else round(float(comp.gap_median_bps.mean()), 1),
        comparable=int(len(comp)),
        leads=int((comp.position == "Leader").sum()),
        lagging=int((comp.position == "Lagging").sum()),
    )
    return h


def history(runs, amount: float, tenor: int, statuses=None) -> pd.DataFrame:
    """Rate of every series at one amount x tenor across published refreshes. runs = [(run_id, created, dataframe)] from Store.history()."""
    statuses = list(statuses or S.DEFAULT_STATUSES)
    out = []
    for rid, created, d in runs:
        d = d[d.status.isin(statuses)]
        for series, g in d.groupby("series"):
            rate, quality, _, _ = _match(g, float(amount), tenor)  # exact rate for a deposit of this amount, in each refresh
            if rate is not None:
                out.append(
                    dict(
                        series=series,
                        bank=g.bank.iloc[0],
                        run_id=rid,
                        run_date=(created or rid)[:10],
                        amount=amount,
                        amount_band=label_for(float(amount)),
                        tenor_days=tenor,
                        rate=rate,
                    )
                )
    return pd.DataFrame(out, columns=["series", "bank", "run_id", "run_date", "amount", "amount_band", "tenor_days", "rate"])
