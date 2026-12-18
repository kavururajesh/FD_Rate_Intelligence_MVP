"""A chart for an "Ask the data" answer, chosen from the SHAPE of the SQL result - never by running AI-written code.

The checked, read-only query has already produced `columns` + `rows`. Fixed rules look at which columns are present
(tenor, amount, bank / category, numeric measures) and return a chart spec in the same format as src/domain/charts.py,
so the browser draws it with the same Plotly component as every other chart. Every plotted number is a cell of the result
table shown under it; nothing is computed, averaged or invented here. No suitable shape -> no chart (the table still shows)."""

import re

from src.config import settings as S
from src.domain.parsing import fmt_day

TENOR_KEYS = ("tenor_days", "tenor_from_days")
TENOR_LABELS = ("tenor_label",)
AMOUNT_KEYS = ("amount_cr", "amount_from_cr")
CATEGORY_KEYS = ("bank", "best_peer_bank", "position", "severity", "tenor_group", "freshness", "rate_tier", "match_quality", "status")
NOT_MEASURES = set(TENOR_KEYS + AMOUNT_KEYS + ("tenor_to_days", "amount_to_cr", "scenario_id"))
MAX_SERIES, MAX_POINTS = 12, 60
GAP_LABELS = {"gap_to_sberbank_bps": "Sberbank minus bank", "gap_to_median_bps": "Sberbank minus peer median", "gap_to_best_bps": "Sberbank minus best peer"}
SIGN_NOTES = {
    "gap_to_sberbank_bps": "Negative = that bank pays MORE than Sberbank; positive = it pays less.",
    "gap_to_median_bps": "Negative = Sberbank pays below the peer median.",
    "gap_to_best_bps": "Negative = Sberbank pays below the best peer.",
}
RATE_WORDS = re.compile(r"\d\s*%|rates?|pays?|paying|interest", re.I)
GAP_WORDS = re.compile(r"(gap|gaps|lag|lagging|behind|ahead|bps|basis points?|shortfall)", re.I)


def _unit(col: str) -> str:
    return "%" if col.endswith("_pct") else "bps" if col.endswith("_bps") or col.startswith("bps_") else "lakh" if col.endswith("_lakh") else ""


def _label(col: str) -> str:
    if col == "sberbank_rate_pct":
        return S.SBER  # same name as on the dashboard, so it is drawn as the green Sberbank line
    if col in GAP_LABELS:
        return GAP_LABELS[col]  # the sign is in the name, so nobody reads a gap the wrong way round
    if col in ("peer_max_pct", "peer_min_pct"):
        return "Best peer" if col == "peer_max_pct" else "Lowest peer"  # the dashboard's words
    base = col.replace("_pct", "").replace("_bps", "").replace("_lakh", "").replace("_", " ").strip()
    return base[:1].upper() + base[1:]


def _axis(unit: str, cols: list[str]) -> str:
    return {"%": "Interest rate (% p.a.)", "bps": "Basis points", "lakh": "Rs lakh"}.get(unit) or _label(cols[0])


def _measures(columns: list[str], rows: list[list]) -> list[str]:
    """Numeric columns (every non-empty value is a number), excluding keys. Best first: the rate, then other %, then bps, then the rest."""
    out = []
    for i, c in enumerate(columns):
        if c in NOT_MEASURES:
            continue
        vals = [r[i] for r in rows if r[i] is not None]
        if vals and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals):
            out.append(c)
    order = {"rate_pct": 0}
    return sorted(out, key=lambda c: (order.get(c, 1 if c.endswith("_pct") else 2 if _unit(c) == "bps" else 3), columns.index(c)))


def _same_unit(measures: list[str]) -> list[str]:
    """Only measures that share the first one's unit go on one axis (never % and bps together)."""
    return [m for m in measures if _unit(m) == _unit(measures[0])][:MAX_SERIES] if measures else []


def _num(v):
    return None if v is None else float(v)


def _spec(kind, title, x, series, x_title, y_title, unit, facts, measure=""):
    facts = list(facts) + ([SIGN_NOTES[measure]] if measure in SIGN_NOTES else [])
    if unit == "bps" and "(bps)" not in title:
        title = title.replace(" by ", " (bps) by ", 1)
    return dict(
        kind=kind,
        title=title,
        subtitle="Drawn from the rows of this answer",
        x=[str(v) for v in x],
        series=series,
        x_title=x_title,
        y_title=y_title,
        unit=unit,
        highlight=S.SBER,
        facts=facts,
        source="nl2sql",
    )


def _who(columns, row) -> str:
    """'HDFC withdrawable' - bank plus product when the result has both (Sberbank's row becomes 'Sberbank corporate', as on the dashboard)."""
    b = row[columns.index("bank")] if "bank" in columns else None
    p = row[columns.index("product")] if "product" in columns else None
    if b is not None and str(b).lower().startswith("sberbank"):
        return S.SBER
    return " ".join(str(v) for v in (b, p) if v not in (None, "")) or "?"


def _extremes(names: list[str], values: list[float | None], unit: str, what: str) -> list[str]:
    pts = [(n, v) for n, v in zip(names, values) if v is not None]
    if len(pts) < 2:
        return []
    hi, lo = max(pts, key=lambda p: p[1]), min(pts, key=lambda p: p[1])
    u = "%" if unit == "%" else f" {unit}" if unit else ""
    if unit == "bps" and hi[1] <= 0:  # all shortfalls: say it the way a reader would
        return [f"Widest shortfall ({what}): {lo[0]} ({lo[1]:g}{u}). Narrowest: {hi[0]} ({hi[1]:g}{u})."]
    tied = lambda v: list(dict.fromkeys(n for n, x in pts if x == v))  # joint values: name both, or count them
    say = lambda p: p[0] if len(tied(p[1])) == 1 else " and ".join(tied(p[1])) if len(tied(p[1])) == 2 else f"{len(tied(p[1]))} joint"
    return [f"Highest {what}: {say(hi)} ({hi[1]:g}{u}). Lowest: {say(lo)} ({lo[1]:g}{u})."]


FOCUS = [
    (("gap", "lag", "lead", "behind", "ahead", "bps", "basis"), ("gap_", "bps_")),
    (("cost", "lakh", "expensive", "cheap"), ("cost",)),
    (("fresh", "old", "stale", "age"), ("days_old",)),
    (("how many", "count", "number of"), ("count", "banks_ranked")),
    (("median",), ("median",)),
    (("rank",), ("rank",)),
]


def _focus(measures: list[str], question: str) -> list[str]:
    """Put the measure the question is about first (e.g. 'where do we lag' -> the gap in bps), otherwise keep the default order."""
    q = question.lower()
    if "rate_pct" in measures and RATE_WORDS.search(q) and not GAP_WORDS.search(q):
        return ["rate_pct"] + [m for m in measures if m != "rate_pct"]  # "which banks pay more than 6.5%": plot the rate
    for words, parts in FOCUS:
        if any(w in q for w in words):
            hit = [m for m in measures if any(p in m for p in parts)]
            if hit:
                return hit + [m for m in measures if m not in hit]
    return measures


def suggest(columns: list[str], rows: list[list], question: str = "", name_hint: str = "") -> dict | None:
    """name_hint: the bank the reviewed query was filtered on (its line is named after it instead of 'Rate')."""
    if not rows or len(rows) < 2 or not columns:
        return None
    measures = _focus(_measures(columns, rows), question)
    if not measures:
        return None
    col = {c: i for i, c in enumerate(columns)}
    tkey = next((k for k in TENOR_KEYS if k in col), None) or next((k for k in TENOR_LABELS if k in col), None)
    akey = next((k for k in AMOUNT_KEYS if k in col), None)
    if tkey in TENOR_KEYS:
        tenors = sorted({r[col[tkey]] for r in rows if r[col[tkey]] is not None})
    else:  # text labels ('7d', '1y'): keep the query's own order
        tenors = list(dict.fromkeys(r[col[tkey]] for r in rows if r[col[tkey]] is not None)) if tkey else []
    amounts = sorted({r[col[akey]] for r in rows if r[col[akey]] is not None}) if akey else []
    has_who = "bank" in col
    whos = list(dict.fromkeys(_who(columns, r) for r in rows)) if has_who else []
    m = measures[0]
    tfmt = (lambda t: fmt_day(int(t))) if tkey in TENOR_KEYS else str

    # 1) amount x tenor with one value per cell -> heatmap
    if tkey and akey and len(tenors) > 1 and len(amounts) > 1 and len(whos) <= 1:
        grid = {(r[col[akey]], r[col[tkey]]): _num(r[col[m]]) for r in rows}
        if len(grid) == len(rows):  # exactly one row per cell, so nothing is merged
            series = [dict(name=f"₹{a:g} Cr", values=[grid.get((a, t)) for t in tenors[:MAX_POINTS]]) for a in amounts[:MAX_SERIES]]
            return _spec(
                "heatmap",
                f"{_label(m)} by amount and tenor",
                [tfmt(t) for t in tenors[:MAX_POINTS]],
                series,
                "Deposit period",
                "Deposit amount",
                _unit(m),
                [],
                m,
            )

    # 2) across tenors -> line (one line per bank, or one line per measure)
    for key, points, fmt, xt in ((tkey, tenors, tfmt, "Deposit period"), (akey, amounts, lambda a: f"₹{a:g} Cr", "Deposit amount (Rs crore)")):
        if not key or len(points) < 2:
            continue
        other = akey if key == tkey else tkey
        if other and len({r[col[other]] for r in rows}) > 1 and not has_who:
            continue  # two moving keys and no bank: handled by the heatmap or not chartable
        pts = points[:MAX_POINTS]
        if has_who and len(whos) > 1:
            if other and len({(_who(columns, r), r[col[other]]) for r in rows}) > len(whos):
                continue  # a bank has several values per point (another key varies): ambiguous
            cells = {(_who(columns, r), r[col[key]]): _num(r[col[m]]) for r in rows}
            if len(cells) != len(rows):
                continue  # duplicate (bank, point): would need merging - no chart
            names = ([S.SBER] if S.SBER in whos else []) + [w for w in whos if w != S.SBER]
            series = [dict(name=w, values=[cells.get((w, p)) for p in pts]) for w in names[:MAX_SERIES]]
            facts = []
            if S.SBER in names:
                sb = dict(zip(pts, series[0]["values"]))
                ahead = [
                    p
                    for p in pts
                    if sb.get(p) is not None
                    and all(cells.get((w, p)) is None or sb[p] >= cells[(w, p)] for w in names[1:])
                    and any(cells.get((w, p)) is not None for w in names[1:])
                ]
                both = [p for p in pts if sb.get(p) is not None and any(cells.get((w, p)) is not None for w in names[1:])]
                if both:
                    facts.append(f"Sberbank is highest or joint-highest at {len(ahead)} of {len(both)} points shown.")
            return _spec("line", f"{_label(m)} by {xt.split(' (')[0].lower()}", [fmt(p) for p in pts], series, xt, _axis(_unit(m), [m]), _unit(m), facts, m)
        if len({r[col[key]] for r in rows}) != len(rows):
            continue  # repeated points without a bank column: ambiguous
        by = {r[col[key]]: r for r in rows}
        ms = _same_unit(measures)
        ms = [c for c in ms if c == "sberbank_rate_pct"] + [c for c in ms if c != "sberbank_rate_pct"]  # Sberbank first, as on every chart
        if name_hint and len(whos) <= 1 and "bank" not in col:
            names_ = {c: (str(name_hint) if c == "rate_pct" else _label(c)) for c in ms}
        else:
            names_ = {c: (whos[0] if c == "rate_pct" and len(whos) == 1 else _label(c)) for c in ms}
        series = [dict(name=names_[c], values=[_num(by[p][col[c]]) for p in pts]) for c in ms]
        facts = _extremes([fmt(p) for p in pts], series[0]["values"], _unit(ms[0]), series[0]["name"])
        return _spec(
            "line",
            f"{', '.join(names_[c] for c in ms[:3])} by {xt.split(' (')[0].lower()}",
            [fmt(p) for p in pts],
            series,
            xt,
            _axis(_unit(ms[0]), ms),
            _unit(ms[0]),
            facts,
            ms[0],
        )

    # 3) one value per bank / category -> bar
    cat = "bank" if has_who else "scenario_id" if "scenario_id" in col else next((k for k in CATEGORY_KEYS if k in col), None)
    if cat:
        names = whos if has_who else [str(r[col[cat]]) for r in rows]
        if len(set(names)) == len(rows) and len(rows) <= MAX_POINTS:
            vals = [_num(r[col[m]]) for r in rows]
            what = "bank" if has_who else "amount and tenor" if cat == "scenario_id" else _label(cat).lower()
            return _spec(
                "bar",
                f"{_label(m)} by {what}",
                names,
                [dict(name=_label(m), values=vals)],
                "",
                _axis(_unit(m), [m]),
                _unit(m),
                _extremes(names, vals, _unit(m), _label(m).lower()),
                m,
            )
    return None
