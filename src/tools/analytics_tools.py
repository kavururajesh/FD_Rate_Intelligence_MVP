"""Tools the Analyst agent may call. Thin wrappers over domain.analytics - the LLM never calculates, it only reads these results."""

import pandas as pd

from src.config import settings as S
from src.domain import analytics as A
from src.domain import charts as C
from src.domain import day_compare
from src.domain.market import of_type
from src.domain.parsing import fmt_day, parse_days_arg
from src.domain.validation import diff_runs
from src.tools.registry import ToolRegistry


def _amount(x):
    v = float(str(x).lower().replace("cr", "").replace("₹", "").strip())
    if v <= 0:
        raise ValueError("amount must be > 0 (Rs crore)")
    return v


def _day(x):
    return int(parse_days_arg(str(x))) if not isinstance(x, (int, float)) else int(x)


def two_day_chart(cols: list, rows: list, used: dict) -> dict | None:
    """Grouped bars when a result holds banks' rates on two stored days."""
    if not used.get("amount"):
        return None
    if {"bank", "rate_from_pct", "rate_to_pct"} <= set(cols):
        i, a, b = cols.index("bank"), cols.index("rate_from_pct"), cols.index("rate_to_pct")
        cells = {r[i]: (r[a], r[b]) for r in rows}
        d1, d2 = used.get("date_from"), used.get("date_to")
    elif {"bank", "snapshot_date", "rate_pct"} <= set(cols) and len({r[cols.index("snapshot_date")] for r in rows}) == 2:
        i, t, v = cols.index("bank"), cols.index("snapshot_date"), cols.index("rate_pct")
        d1, d2 = sorted({r[t] for r in rows})
        at = {(r[i], r[t]): r[v] for r in rows}
        cells = {b: (at.get((b, d1)), at.get((b, d2))) for b in dict.fromkeys(r[i] for r in rows)}
    else:
        return None
    names = sorted(cells, key=lambda n: -(cells[n][1] or 0))
    moved = [n for n in names if None not in cells[n] and cells[n][0] != cells[n][1]]
    where = f"₹{float(used['amount']):g} Cr, {fmt_day(int(used.get('tenor', 365)))}"
    return dict(
        kind="bar_group",
        title=f"Rates on two days: {where}",
        x=[S.SBER if n == "Sberbank" else n for n in names],
        series=[dict(name=str(d1), values=[cells[n][0] for n in names]), dict(name=str(d2), values=[cells[n][1] for n in names])],
        x_title="",
        y_title="Interest rate (% p.a.)",
        facts=[f"{len(moved)} of {len(names)} banks changed their rate between {d1} and {d2}."],
    )


def build_analytics_tools(
    df: pd.DataFrame, prev: pd.DataFrame = None, include_stale: bool = False, sink: list = None, history=None, llm=None, fallback: list = None, kind: str = "callable"
) -> ToolRegistry:
    """sink: charts the agent asked for (plot / query_data). fallback: the matching chart for each data tool used,
    so every answer from data can show a chart. Both are built by Python from the data - the AI never draws.
    kind: the deposit type df holds (callable | noncallable | best); stored days are read with the same type."""
    statuses = S.STATUSES if include_stale else S.DEFAULT_STATUSES
    reg = ToolRegistry()
    WORDS = {"callable": "callable", "noncallable": "non-callable", "best": "callable and non-callable"}

    def stored_days():
        """[(day, run id, rates of this deposit type)], oldest first: the latest published run of each calendar day."""
        snaps = {}
        for rid, created, d in history() if history else []:
            if d is not None and len(d):
                snaps[str(created or rid)[:10]] = (str(created or rid)[:10], f"{rid}|{kind}", of_type(d, kind))
        return [snaps[k] for k in sorted(snaps)]

    def offer(build):
        if fallback is not None:
            fallback.append(build)  # built only if the agent did not draw a chart itself

    def get_rates(amount_cr, days):
        amount, day = _amount(amount_cr), _day(days)
        r = A.rates_at(df, amount, day, statuses)
        if r.empty:
            return dict(note=f"no rates cover Rs {amount:g} Cr at {fmt_day(day)}")
        offer(lambda: C.bank_ranking(df, amount, day, statuses))
        return dict(
            amount_cr=amount,
            tenor=fmt_day(day),
            days=day,
            deposit_type=WORDS[kind],
            banks_compared=len(r),
            ranking=[dict(rank=int(x.rank), bank=x.name, rate_pct=x.rate, vs_sber_pp=x.vs_sber_pp, status=x.status) for x in r.itertuples()],
        )

    def get_findings(amount_cr):
        offer(lambda: C.lead_share(df, _amount(amount_cr), statuses))
        return dict(amount_cr=_amount(amount_cr), findings=A.key_findings(df, _amount(amount_cr), statuses))

    def compare_tenors(amount_cr):
        amount = _amount(amount_cr)
        c = A.comparison(df, [amount], S.TENOR_GRID, statuses).dropna(subset=["gap"]).sort_values("day")
        offer(lambda: C.rate_curve(df, amount, statuses))
        return dict(
            amount_cr=amount,
            rows=[dict(tenor=fmt_day(r.day), sber_pct=r.sber, best_peer=r.best_peer, peer_pct=r.best_rate, sber_minus_peer_pp=r.gap) for r in c.itertuples()],
        )

    def size_sensitivity(days):
        day = _day(days)
        band = A.amount_points(df, statuses)[1]
        c = A.comparison(df, None, [day], statuses).dropna(subset=["sber"])
        offer(lambda: C.deposit_size(df, day, statuses))
        return dict(
            tenor=fmt_day(day),
            rows=[
                dict(amount_bucket=band.get(r.amount), sber_pct=r.sber, best_peer=r.best_peer, peer_pct=r.best_rate, sber_minus_peer_pp=r.gap)
                for r in c.itertuples()
            ],
        )

    def scorecard():
        offer(lambda: C.gap_heatmap(df, statuses))
        return dict(sber_win_share_pct=A.scorecard(df, statuses).to_dict("index"))

    def data_quality():
        s = A.source_status(df)
        return dict(sources=s.to_dict("records"), non_current=sorted({A._label(a, b) for a, b in zip(df.series, df.status) if b != "current"}))

    def recent_changes():
        days = stored_days()
        if len(days) > 1:  # the two latest stored days, compared exactly like the 'Compare dates' screen
            (d1, _, a), (d2, _, b) = days[-2:]
            t = day_compare.compare(a, b, 10, 365, "best" if kind == "best" else kind, statuses)
            return dict(
                earlier_day=d1,
                later_day=d2,
                rates_changed=t["totals"]["changed"],
                rates_compared=t["totals"]["compared"],
                up=t["totals"]["up"],
                down=t["totals"]["down"],
                banks_changed=t["totals"]["banks_changed"],
                largest=[dict(bank=m["bank"], amount=m["slab"], period=m["period"], rate_from=m["rate_from"], rate_to=m["rate_to"]) for m in t["moves"][:8]],
            )
        d = diff_runs(df, prev)
        if d.empty:
            return dict(note="no changes versus the previous published data (or no previous data)")
        return dict(n_changes=len(d), top=d.head(10).to_dict("records"))

    SUBJECTS = ("rate_curve", "bank_ranking", "deposit_size", "lead_share", "heatmap", "history")

    def plot(subject, amount_cr=5, days=90, banks=""):
        if subject not in SUBJECTS:
            raise ValueError(f"subject must be one of {list(SUBJECTS)}")
        a, d = _amount(amount_cr), _day(days)
        names = [b.strip().lower() for b in (banks if isinstance(banks, list) else str(banks or "").split(",")) if b.strip() and "sber" not in b.lower()]
        series = sorted(set(df.series)) if names else []
        chosen = [x for x in series if any(n in x.lower() for n in names)]
        if names and not chosen:
            raise ValueError(f"no bank matches {banks!r}; banks in the data: {sorted(set(df.bank))}")
        build = {
            "rate_curve": lambda: C.rate_curve(df, a, statuses, banks=[S.SBER] + chosen) if chosen else C.rate_curve(df, a, statuses),
            "bank_ranking": lambda: C.bank_ranking(df, a, d, statuses),
            "deposit_size": lambda: C.deposit_size(df, d, statuses),
            "lead_share": lambda: C.lead_share(df, a, statuses),
            "heatmap": lambda: C.gap_heatmap(df, statuses),
            "history": lambda: C.history(history() if history else [], a, d, statuses),
        }
        spec = build[subject]()
        if not spec["series"] or not spec["x"]:
            return dict(note="no data available for this chart")
        if sink is not None:
            sink.append(spec)
        return dict(chart_created=spec["title"], facts=spec["facts"])

    reg.register(
        "plot",
        "draw a chart that is shown next to the answer; use it for comparison, trend or analytical questions; a simple lookup gets its matching chart automatically. "
        "subjects: rate_curve (Sber vs peers across tenors), bank_ranking (all banks at one amount and tenor), deposit_size (rate by deposit size at one tenor), "
        "lead_share (pie of where Sber leads or trails), heatmap (gap grid), history (rate over time)",
        plot,
        {
            "subject": "one of the subjects above",
            "amount_cr": "Rs crore (default 5)",
            "days": "tenor (default 90)",
            "banks": "rate_curve only, optional: bank names to compare with Sberbank, comma separated (e.g. 'HDFC' or 'HDFC,SBI'); leave out for all banks",
        },
        required=["subject"],
    )

    def query_data(question):
        """New questions the fixed tools do not cover: the same checked, read-only SQL engine as 'Ask the data',
        plus a chart chosen from the result's shape by fixed rules (no AI-written code ever runs)."""
        from src.nl2sql import datasets, semantic
        from src.nl2sql import params as P
        from src.nl2sql.engine import Engine

        q = str(question or "").strip()
        if not q:
            raise ValueError("question is required")
        amt, ten = P.amount(q), P.tenor(q)
        tables = datasets.cached(
            df, stored_days(), policy=kind, statuses=list(statuses), extra_amounts=[amt] if amt else None, extra_tenors=[ten] if ten else None
        )
        r = Engine(llm, summarize=False).ask(q, tables, user="assistant")
        if r["tier"] not in ("verified", "generated") or not r["rows"]:
            why = (r["answer"] or "the data has no answer to this question").replace(" Please include what is missing, or pick one of these:", "")
            if "could not match that" in why:
                why = "I could not match that to the FD rate data. Try for example: best rate for 10 crore for 1 year, or what changed since yesterday at 10 crore for 1 year."
            return dict(note=why, suggestions=r.get("suggestions", [])[:4])
        used = r.get("params") or {}
        two = two_day_chart(r["columns"], r["rows"], used)
        if two:
            r["chart"] = two  # both days side by side, not only the first one
        if r.get("chart") and sink is not None:
            sink.append(r["chart"])
        meanings = {c: m for v in semantic.load().views.values() for c, m in v["columns"].items()}
        return dict(
            query=r["title"],
            deposit_type=WORDS[kind],
            used={k: v for k, v in used.items() if k in ("amount", "tenor", "date", "date_from", "date_to", "bank")},
            date_note=r.get("date_note", ""),
            columns=r["columns"],
            column_meanings={c: meanings[c] for c in r["columns"] if c in meanings},
            rows=r["rows"][:25],
            total_rows=len(r["rows"]),
            chart_created=(r["chart"] or {}).get("title"),
            chart_facts=(r["chart"] or {}).get("facts", []),
        )

    reg.register(
        "query_data",
        "for questions the other tools cannot answer: counts, lists or filters across amounts, tenors or banks (such as 'which amounts and tenors have "
        "High severity'), and EVERY question about a past day or change over time (a date, 'yesterday', 'last week', 'since 3 Dec', a trend, a rank history, "
        "'what changed'): runs a checked read-only query on the approved data including the stored daily snapshots, returns the rows and draws a chart from them automatically",
        query_data,
        {"question": "the user's question in plain English, with amount / tenor / bank if known"},
        required=["question"],
    )
    reg.register(
        "get_rates",
        "all banks' rates for one deposit amount and tenor, best first, with rank and gap vs Sberbank; each bank once, for the deposit type of the question (callable unless it says non-callable)",
        get_rates,
        {"amount_cr": "Rs crore, e.g. 5", "days": "tenor, e.g. 90, '1y', '6m'"},
    )
    reg.register("get_findings", "key findings for one deposit amount (where Sber leads / trails)", get_findings, {"amount_cr": "Rs crore"})
    reg.register("compare_tenors", "Sberbank vs best peer at every tenor for one amount", compare_tenors, {"amount_cr": "Rs crore"})
    reg.register("size_sensitivity", "Sberbank vs best peer at every deposit size for one tenor", size_sensitivity, {"days": "tenor"})
    reg.register("scorecard", "share of points where Sberbank is highest, by deposit size and tenor group", scorecard, {})
    reg.register("data_quality", "which sources are current / stale / proxy and their effective dates", data_quality, {})
    reg.register("recent_changes", "which rates changed between the two latest stored days", recent_changes, {})
    return reg
