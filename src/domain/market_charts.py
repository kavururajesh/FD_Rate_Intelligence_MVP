"""Chart specs for the market-intelligence pages (same contract as domain/charts.py, rendered by web Chart.jsx).
Every number comes from the scenario tables built by domain/market.py; every spec carries plain-English `facts` computed from them."""

import math

import numpy as np
import pandas as pd

from src.config import settings as S
from src.domain.charts import _spec
from src.domain.periods import label_for as fmt_day


def _n(v):
    return None if v is None or isinstance(v, float) and np.isnan(v) else float(v)


def _band(frame: pd.DataFrame, amount: float) -> str:
    """Label of the common amount bucket that starts at `amount` (falls back to the plain amount)."""
    if "amount_band" in frame.columns:
        m = frame.loc[frame.amount == amount, "amount_band"]
        if len(m):
            return str(m.iloc[0])
    return f"₹{amount:g} Cr"


def findings(scen: pd.DataFrame) -> list[str]:
    comp = scen[scen.position != "Not comparable"]
    if comp.empty:
        return ["No scenario has both a Sberbank rate and at least one peer rate yet."]
    out = []
    n, lead, lag = len(comp), int((comp.position == "Leader").sum()), int((comp.position == "Lagging").sum())
    out.append(
        f"Sberbank is the highest or joint-highest in {lead} of {n} comparable amount and period cases and is below the market median by more than {S.COMPETITIVE_TOLERANCE_PP * 100:g} bps in {lag}."
    )
    if lag:
        w = comp.loc[comp.gap_median_bps.idxmin()]
        out.append(
            f"The biggest gap below the market median is {abs(w.gap_median_bps):g} bps at {w.scenario_id}; matching the best other bank ({w.best_peer_bank}) there needs {w.bps_to_lead:g} bps."
        )
    g = comp.groupby("tenor_group").position.apply(lambda s: (s == "Lagging").mean() * 100).sort_values(ascending=False)
    if len(g) and g.iloc[0] > 0:
        out.append(f"Weakest period group: {g.index[0]} - behind the market in {g.iloc[0]:.0f}% of its cases.")
    miss = scen[scen.position == "Not comparable"]
    if len(miss):
        out.append(f"{len(miss)} of {len(scen)} cases cannot be compared (Sberbank or the other banks publish no rate for that amount and period).")
    return out


def curve(scen: pd.DataFrame, amount: float) -> dict:
    amt = _band(scen, amount)  # the common bucket's label, e.g. '₹5–7.5 Cr'
    s = scen[scen.amount == amount].sort_values("tenor_days")
    ser = [
        dict(name=S.SBER, values=[_n(v) for v in s.sb_rate]),
        dict(name="Market median", values=[_n(v) for v in s.peer_median]),
        dict(name="Best other bank", values=[_n(v) for v in s.peer_max]),
        dict(name="Lowest other bank", values=[_n(v) for v in s.peer_min]),
    ]
    c = s[s.position != "Not comparable"]
    facts = []
    if len(c):
        facts.append(
            f"At {amt} Sberbank is #1 at {int((c.position == 'Leader').sum())} of {len(c)} periods and below the market median at {int((c.position == 'Lagging').sum())}."
        )
        w = c.loc[c.gap_median_bps.idxmin()]
        if w.gap_median_bps < 0:
            facts.append(
                f"Biggest gap below the market median: {abs(w.gap_median_bps):g} bps at {w.tenor_label} ({w.sb_rate:g}% vs median {w.peer_median:g}%)."
            )
    return _spec("line", f"Sberbank vs other banks by period, {amt}", list(s.tenor_label), ser, "Deposit period", "Interest rate (% p.a.)", facts)


def position_mix(scen: pd.DataFrame) -> dict:
    vc = scen.position.value_counts()
    names = ["Leader", "Competitive", "Lagging", "Not comparable"]
    vals = [int(vc.get(n, 0)) for n in names]
    facts = [
        f"Out of {len(scen)} amount and period cases: Sberbank is the leader in {vals[0]}, competitive in {vals[1]}, behind in {vals[2]}, and {vals[3]} cannot be compared."
    ]
    return _spec("pie", "Where Sberbank stands across all amounts and periods", names, [dict(name="Cases", values=vals)], facts=facts, unit="")


def gap_heatmap(scen: pd.DataFrame, metric: str = "gap_median_bps") -> dict:
    p = scen.pivot(index="amount", columns="tenor_days", values=metric).sort_index(axis=0).sort_index(axis=1)
    lbl = {
        "gap_median_bps": "Sberbank vs market median, by amount and period (bps)",
        "gap_best_bps": "Sberbank vs best other bank (bps)",
        "bps_to_lead": "Increase needed to be #1 (bps)",
    }[metric]
    vals = scen[metric].dropna()
    facts = []
    if len(vals):
        w = scen.loc[vals.idxmin()] if metric != "bps_to_lead" else scen.loc[vals.idxmax()]
        facts.append(
            f"{'Biggest gap below the market' if metric != 'bps_to_lead' else 'Largest increase needed'}: {abs(float(vals.min() if metric != 'bps_to_lead' else vals.max())):g} bps at {w.scenario_id}."
        )
        facts.append(
            f"{int((scen[metric] >= 0).sum()) if metric != 'bps_to_lead' else int((scen[metric] == 0).sum())} of {len(vals)} cases Sberbank is at or above the market."
        )
    missing = int(scen.sb_rate.isna().sum()) if "sb_rate" in scen else 0
    if missing == len(scen) and len(scen):  # an empty heatmap must say why - never an unexplained blank
        facts.insert(0, "No Sberbank rate to compare in this view: the bank's page could not be read in the last refresh, so its older rates are hidden. Switch 'Older rates' on to see its last verified rates.")
    elif missing:
        facts.insert(0, f"{missing} of {len(scen)} cells are N/A: Sberbank publishes no rate for that amount and period, and no rate is estimated.")
    return _spec(
        "heatmap",
        lbl,
        [fmt_day(int(d)) for d in p.columns],
        [dict(name=_band(scen, a), values=[_n(v) for v in row]) for a, row in zip(p.index, p.values)],
        "Deposit period",
        "Deposit size",
        facts,
        unit="bps",
    )


def lead_cost(scen: pd.DataFrame, amount: float) -> dict:
    amt = _band(scen, amount)  # the common bucket's label, e.g. '₹5–7.5 Cr'
    s = scen[(scen.amount == amount) & scen.bps_to_lead.notna()].sort_values("tenor_days")
    facts = []
    if len(s):
        need = s[s.bps_to_lead > 0]
        facts.append(
            f"At {amt}, Sberbank is already #1 at {int((s.bps_to_lead == 0).sum())} of {len(s)} periods."
            + (
                f" The largest increase needed to be #1 is {need.bps_to_lead.max():g} bps at {need.loc[need.bps_to_lead.idxmax(), 'tenor_label']}."
                if len(need)
                else ""
            )
        )
    return _spec(
        "bar",
        f"Increase needed to be #1, by period ({amt})",
        list(s.tenor_label),
        [dict(name="bps to the best other bank", values=[_n(v) for v in s.bps_to_lead])],
        "Deposit period",
        "Basis points",
        facts,
        unit="bps",
    )


def sim_rank(scen: pd.DataFrame, amount: float, adj_bps: float) -> dict:
    amt = _band(scen, amount)  # the common bucket's label, e.g. '₹5–7.5 Cr'
    s = scen[(scen.amount == amount) & scen.sb_rate.notna()].sort_values("tenor_days")
    imp = s[s.rank_improvement.fillna(0) > 0]
    facts = [
        f"Adding {adj_bps:+g} bps to Sberbank at {amt} improves its rank at {len(imp)} of {len(s)} periods."
        if adj_bps
        else "Move the slider above to test a rate change."
    ]
    if len(imp):
        b = imp.loc[imp.rank_improvement.idxmax()]
        facts.append(f"Biggest gain: {b.tenor_label}, from rank {int(b.sb_rank)} to {int(b.proj_rank)} of {int(b.ranked)}.")
    return _spec(
        "line",
        f"Sberbank rank today and after {adj_bps:+g} bps ({amt})",
        list(s.tenor_label),
        [dict(name="Rank today", values=[_n(v) for v in s.sb_rank]), dict(name="Rank after change", values=[_n(v) for v in s.proj_rank])],
        "Deposit period",
        "Rank (1 = highest rate)",
        facts,
        unit="",
    )


def sim_cost(scen: pd.DataFrame, amount: float, adj_bps: float) -> dict:
    amt = _band(scen, amount)  # the common bucket's label, e.g. '₹5–7.5 Cr'
    s = scen[(scen.amount == amount) & scen.sb_rate.notna()].sort_values("tenor_days")
    facts = []
    if len(s):
        facts.append(f"Extra interest cost of {adj_bps:+g} bps on {amt}: up to ₹{s.adj_cost_lakh.max():g} lakh per deposit over the full period.")
        lead = s[s.cost_to_lead_lakh > 0]
        if len(lead):
            facts.append(
                f"Cost to match the best other bank ranges ₹{lead.cost_to_lead_lakh.min():g}–{lead.cost_to_lead_lakh.max():g} lakh across the periods that need it."
            )
    return _spec(
        "bar_line",
        f"Extra interest cost vs cost to be #1 (₹ lakh, {amt})",
        list(s.tenor_label),
        [
            dict(name="Cost of this change", values=[_n(v) for v in s.adj_cost_lakh], type="bar"),
            dict(name="Cost to be #1", values=[_n(v) for v in s.cost_to_lead_lakh], type="line"),
        ],
        "Deposit period",
        "₹ lakh",
        facts,
        unit=" lakh",
    )


def bank_bars(rows: pd.DataFrame, amount: float, tenor: int) -> dict:
    amt = _band(rows, amount)  # the common bucket's label, e.g. '₹5–7.5 Cr'
    r = rows[(rows.amount == amount) & (rows.tenor_days == tenor) & rows.rate.notna()].sort_values("rate", ascending=False)
    names = [S.SBER if b == "Sberbank" else b for b in r.bank]
    facts = []
    if len(r):
        top = r.iloc[0]
        best = [n for n, v in zip(names, r.rate) if abs(v - top.rate) < 1e-9]  # joint leaders are all named
        who = f"{', '.join(best[:-1])} and {best[-1]} pay" if len(best) > 1 else f"{best[0]} pays"
        facts.append(f"At {amt} for {fmt_day(tenor)}, {who} the highest rate: {top.rate:g}%.")
        s = r[r.bank == "Sberbank"]
        if len(s):
            facts.append(f"Sberbank pays {s.rate.iloc[0]:g}% (rank {1 + int((r.rate > s.rate.iloc[0]).sum())} of {len(r)}).")
    return _spec(
        "bar",
        f"Rates by bank: {amt}, {fmt_day(tenor)}",
        names,
        [dict(name="Rate (% p.a.)", values=[float(v) for v in r.rate])],
        "",
        "Interest rate (% p.a.)",
        facts,
    )


def all_banks_curve(rows: pd.DataFrame, amount: float) -> dict:
    """Every selected bank's exact rate at every deposit period for one amount range - one line per bank, Sberbank highlighted."""
    amt = _band(rows, amount)
    r = rows[(rows.amount == amount) & rows.rate.notna()]
    p = r.pivot_table(index="bank", columns="tenor_days", values="rate", aggfunc="first").sort_index(axis=1)
    order = sorted(p.index, key=lambda b: (b != "Sberbank", -float(p.loc[b].mean())))  # Sberbank first, then highest-paying banks
    p = p.loc[order]
    facts = []
    if "Sberbank" in p.index and len(p) > 1:
        top = p.max()
        lead = int(((p.loc["Sberbank"] >= top) & p.loc["Sberbank"].notna()).sum())
        facts.append(f"At {amt}, Sberbank pays the highest rate of all {len(p)} banks at {lead} of {int(p.loc['Sberbank'].notna().sum())} periods.")
        winners = p.idxmax().value_counts()
        others = winners.drop("Sberbank", errors="ignore")
        if len(others):
            facts.append(f"Most often highest among the other banks: {others.index[0]} ({int(others.iloc[0])} periods).")
    return _spec(
        "line",
        f"All banks by period, {amt}",
        [fmt_day(int(d)) for d in p.columns],
        [dict(name=S.SBER if b == "Sberbank" else b, values=[_n(v) for v in p.loc[b]]) for b in p.index],
        "Deposit period",
        "Interest rate (% p.a.)",
        facts,
    )


# --------------------------------------------------------------------------- rate ladder (every original slab, no averaging)
OPEN_CR = 1e8  # amt_hi at or above this = "and above"


def _edge(x: float) -> float:
    return round(float(x), 2)  # Rs 1 lakh: "up to 25 Cr" (25.000000001) and "below 25 Cr" (25) are the same edge


def slab_ladder(df: pd.DataFrame, lo: float, hi: float, tenor: int, statuses, policy: str = "callable", banks=None, title_range: str = "") -> dict:
    """Every bank's ORIGINAL slabs between lo and hi (Rs crore) at one tenor, as flat steps: a bank with three slabs inside the range shows
    three steps with their exact rates - never averaged or merged. Open-ended slabs ("Rs 3 Cr and above") are drawn up to the highest finite
    boundary among the banks shown (or hi when the range itself is finite) and marked as open. Returns a chart spec of kind 'slabs' plus
    the slab table."""
    from src.domain.market import product_class

    d = df[df.status.isin(list(statuses)) & (df.d_lo <= tenor) & (tenor <= df.d_hi)]
    if banks:
        d = d[d.bank.isin(set(banks) | {"Sberbank"})]
    if policy != "best":
        d = d[d["product"].map(product_class).isin([policy, "any"])]
    finite_hi = [_edge(v) for v in d.amt_hi if v < OPEN_CR] + [_edge(v) for v in d.amt_lo]
    open_range = math.isinf(hi)
    top = hi if not open_range else max([v for v in finite_hi if v > lo] or [lo * 2 or 10])
    series, table = [], []
    for name, g in sorted(d.groupby("series"), key=lambda kv: (kv[0] != S.SBER, kv[0])):
        segs = []
        for r in g.sort_values("amt_lo").itertuples():
            a, b = max(lo, _edge(r.amt_lo)), (min(top, _edge(r.amt_hi)) if r.amt_hi < OPEN_CR else top)
            is_open = open_range and r.amt_hi >= OPEN_CR  # "and above" only matters when the view itself is open-ended
            if b - a <= 0.01:  # outside the range (or only an edge-encoding sliver)
                continue
            last = segs[-1] if segs else None
            if last and abs(last["hi"] - a) <= 0.01 and last["rate"] == float(r.rate):  # back-to-back slabs with the SAME rate: one step
                last.update(hi=b, open=bool(is_open and b == top), slabs=last["slabs"] + 1, label=f"{last['label']} + {r.amt_label}")
            else:
                segs.append(dict(lo=a, hi=b, rate=float(r.rate), open=bool(is_open and b == top), label=str(r.amt_label), slabs=1))
            table.append(
                dict(
                    bank=str(r.bank),
                    series=name,
                    product=str(r.product),
                    slab=str(r.amt_label),
                    from_cr=_edge(r.amt_lo),
                    to_cr=None if r.amt_hi >= OPEN_CR else _edge(r.amt_hi),
                    rate_pct=float(r.rate),
                    tenor=str(r.tenor_label),
                )
            )
        if segs:
            series.append(dict(name=name, segments=segs, values=[s["rate"] for s in segs]))
    rng = title_range or (f"₹{lo:g} Cr+" if open_range else f"₹{lo:g}–{hi:g} Cr")
    facts = []

    def _span(x):
        n = f" ({x['slabs']} published slabs)" if x["slabs"] > 1 else ""
        if x["open"]:
            where = "for all amounts" if x["lo"] == 0 else f"for ₹{x['lo']:g} Cr and above"
        else:
            where = f"below ₹{x['hi']:g} Cr" if x["lo"] == 0 else f"for ₹{x['lo']:g}–{x['hi']:g} Cr"
        return f"{x['rate']:g}% {where}{n}"

    for s in series:
        segs = s["segments"]
        head = "one rate" if len(segs) == 1 else f"{len(segs)} different rate steps"
        facts.append(f"{s['name']} ({head}): " + "; ".join(_span(x) for x in segs) + ".")
    if open_range and any(x["open"] for s in series for x in s["segments"]):
        facts.append(f"Open-ended slabs ('and above') are drawn up to ₹{top:g} Cr, the highest boundary any bank shown publishes.")
    spec = _spec("slabs", f"Each bank's published rates across {rng}, {fmt_day(tenor)}", [], series, "Deposit amount (₹ Cr)", "Interest rate (% p.a.)", facts)
    spec.update(x_range=[lo, top], log_x=bool(open_range and lo == 0 and top > 50))
    return spec, table


# ---------- Sberbank's own pricing (the reference workbook's Sheet1 charts) ----------
def detail_curve(rows: pd.DataFrame, amount: float) -> dict:
    """Sberbank and every selected bank at each published period boundary (60, 75, 89, 90, 91, 120 days ...): shows exactly where Sberbank is first overtaken."""
    spec = all_banks_curve(rows, amount)
    amt = _band(rows, amount)
    spec["title"] = f"All banks by period, {amt}"
    r = rows[(rows.amount == amount) & rows.rate.notna()]
    p = r.pivot_table(index="tenor_days", columns="bank", values="rate", aggfunc="first").sort_index()
    facts = []
    if "Sberbank" in p.columns and p.shape[1] > 1:
        others = p.drop(columns="Sberbank")
        best, who = others.max(axis=1), others.idxmax(axis=1)
        sb = p["Sberbank"]
        ahead = (sb > best) & sb.notna()
        over = (best > sb) & sb.notna()
        tie = (best == sb) & sb.notna()
        top = ahead | tie
        if top.any():  # the turning point: Sberbank leads (or ties), then another bank moves ahead
            start = top[top].index[0]
            later = over[(over.index > start) & over]
            if len(later):
                d = int(later.index[0])
                facts.append(
                    f"Sberbank is #1 from {fmt_day(int(start))} and loses the lead at {fmt_day(d)}: {who[d]} pays {best[d]:g}% vs Sberbank {sb[d]:g}%."
                )
        elif over.any():
            d = int(over[over].index[0])
            facts.append(f"Sberbank is behind from {fmt_day(d)}: {who[d]} pays {best[d]:g}% vs Sberbank {sb[d]:g}%.")
        if tie.any():
            facts.append(f"Ties with the best other bank at {', '.join(fmt_day(int(d)) for d in tie[tie].index[:4])}{' ...' if tie.sum() > 4 else ''}.")
        facts.append(f"Sberbank pays strictly more than every other bank at {int(ahead.sum())} of {int(sb.notna().sum())} periods.")
    spec["facts"] = facts
    return spec


def sber_by_size(rows: pd.DataFrame, reps: list[float], tenor: int, labels: dict[float, str]) -> dict:
    """Sberbank's own rate for each deposit size at one period: how strongly pricing favours large balances."""
    s = rows[(rows.bank == "Sberbank") & (rows.tenor_days == tenor) & rows.amount.isin(reps)].set_index("amount").rate
    xs = [labels[a] for a in reps]
    vals = [_n(s.get(a)) for a in reps]
    facts = []
    have = [(x, v) for x, v in zip(xs, vals) if v is not None]
    if len(have) >= 2:
        lo, hi = min(have, key=lambda t: t[1]), max(have, key=lambda t: t[1])
        facts.append(f"At {fmt_day(tenor)}, Sberbank pays {lo[1]:g}% for {lo[0]} and {hi[1]:g}% for {hi[0]} - a gap of {hi[1] - lo[1]:.2f} percentage points.")
        if have[0][1] < have[1][1]:
            facts.append(f"The smallest deposits ({have[0][0]}) earn {have[1][1] - have[0][1]:.2f} percentage points less than the next size up.")
    return _spec(
        "bar_size",
        f"Sberbank rate by deposit size, {fmt_day(tenor)}",
        xs,
        [dict(name="Sberbank rate (% p.a.)", values=vals)],
        "Deposit size",
        "Interest rate (% p.a.)",
        facts,
    )


def sber_size_curves(rows: pd.DataFrame, reps: list[float], labels: dict[float, str]) -> dict:
    """Sberbank's rate at every period, one line per deposit size: where small balances lose out and where large-ticket pricing stops."""
    s = rows[(rows.bank == "Sberbank") & rows.amount.isin(reps)]
    p = s.pivot_table(index="tenor_days", columns="amount", values="rate", aggfunc="first").sort_index()
    days = list(p.index)
    series = [dict(name=f"Sberbank {labels[a]}", values=[_n(p.at[d, a]) if a in p.columns else None for d in days]) for a in reps]
    facts = []
    if len(reps) >= 2 and reps[0] in p.columns and reps[1] in p.columns:
        g = (p[reps[1]] - p[reps[0]]).dropna()
        if len(g) and g.max() > 0:
            d = int(g.idxmax())
            facts.append(
                f"Smallest deposits ({labels[reps[0]]}) are furthest behind at {fmt_day(d)}: {p.at[d, reps[0]]:g}% vs {p.at[d, reps[1]]:g}% for {labels[reps[1]]}."
            )
    top = reps[-1]
    if top in p.columns:
        col = p[top].dropna()
        if len(col):
            peak = col.max()
            at_peak = col[col == peak].index
            after = col[col.index > at_peak.max()]
            msg = f"{labels[top]} earns its top rate of {peak:g}% from {fmt_day(int(at_peak.min()))} to {fmt_day(int(at_peak.max()))}"
            facts.append(msg + (f"; after that it drops to {after.iloc[0]:g}%." if len(after) else "."))
    return _spec(
        "line", "Sberbank rate by period, for each deposit size", [fmt_day(int(d)) for d in days], series, "Deposit period", "Interest rate (% p.a.)", facts
    )
