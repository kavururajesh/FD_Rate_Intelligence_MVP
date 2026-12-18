"""Two stored days side by side: what every bank paid on day A and on day B for the same deposit, and what moved anywhere in the market.

Both days are read from their own approved snapshot with the same rules as every other screen, so nothing is estimated:
  * a bank that was not read fresh on one of the days is 'not read' - never 'unchanged';
  * a rate that exists on only one day is 'new' or 'no longer published' - never a change from zero."""

import pandas as pd

from src.config import settings as S
from src.domain import market as M
from src.domain.periods import label_for as fmt_day

STATES = ("up", "down", "same", "new", "removed", "not_read", "none")


def _has(v) -> bool:
    return v is not None and not pd.isna(v)


def _state(a, b, read_a: bool, read_b: bool) -> str:
    if not read_a or not read_b:
        return "not_read"
    if _has(a) and _has(b):
        d = round((float(b) - float(a)) * 100, 1)
        return "up" if d > 0 else "down" if d < 0 else "same"
    return "new" if _has(b) else "removed" if _has(a) else "none"


def compare(a: pd.DataFrame, b: pd.DataFrame, amount: float, tenor: int, policy="callable", statuses=None, banks=None, run=None) -> dict:
    """a = the earlier day's rates, b = the later day's. amount / tenor = the selected deposit (any exact value).
    run(which, amounts, tenors) -> scenario tables of day 'a' or 'b' (the API passes its cached version)."""
    statuses = list(statuses or S.DEFAULT_STATUSES)
    run = run or (lambda which, amounts, tenors: M.scenarios(a if which == "a" else b, amounts, tenors, statuses, policy, 0.0, banks))
    sa, sb = run("a", None, None), run("b", None, None)  # every standard slab at its compare-at amount, every period
    one_a, one_b = run("a", [amount], [tenor]), run("b", [amount], [tenor])
    fresh_a, fresh_b = set(a[a.status.isin(statuses)].bank), set(b[b.status.isin(statuses)].bank)

    def cells(res):
        r = res["rows"]
        return {} if r.empty else {(x.bank, float(x.amount), int(x.tenor_days)): (x.rate if _has(x.rate) else None) for x in r.itertuples()}

    ca, cb, la, lb = cells(sa), cells(sb), cells(one_a), cells(one_b)
    names = sorted({k[0] for k in (*la, *lb)} | (fresh_a ^ fresh_b if not banks else set()), key=lambda n: (n != "Sberbank", n))
    key = (float(amount), int(tenor))
    table, moves = [], []
    for n in names:
        ra, rb = la.get((n, *key)), lb.get((n, *key))
        st = _state(ra, rb, n in fresh_a, n in fresh_b)
        tally = dict.fromkeys(STATES, 0)
        for k in {k for k in (*ca, *cb) if k[0] == n}:
            va, vb = ca.get(k), cb.get(k)
            s = _state(va, vb, n in fresh_a, n in fresh_b)
            tally[s] += 1
            if s in ("up", "down"):
                moves.append(dict(bank=n, amount=k[1], tenor=k[2], rate_from=float(va), rate_to=float(vb), change_bps=round((vb - va) * 100, 1)))
        table.append(
            dict(
                bank=n,
                rate_from=ra,
                rate_to=rb,
                change_bps=round((rb - ra) * 100, 1) if st in ("up", "down", "same") else None,
                state=st,
                cells_up=tally["up"],
                cells_down=tally["down"],
                cells_same=tally["same"],
                cells_new=tally["new"],
                cells_removed=tally["removed"],
            )
        )
    from src.domain.buckets import label_for

    moves.sort(key=lambda m: (-abs(m["change_bps"]), m["bank"], m["amount"], m["tenor"]))
    for m in moves:
        m["slab"], m["period"] = label_for(m["amount"]), fmt_day(m["tenor"])

    def head(res):
        s = res["scen"]
        if s.empty:
            return dict(rate=None, rank=None, ranked=0, median=None, best=None, best_bank="", gap_bps=None)
        r = s.iloc[0]
        g = lambda v: None if not _has(v) else (float(v) if not isinstance(v, str) else v)  # noqa: E731
        return dict(rate=g(r.sb_rate), rank=g(r.sb_rank), ranked=int(r.ranked), median=g(r.peer_median), best=g(r.peer_max), best_bank=r.best_peer_bank, gap_bps=g(r.gap_median_bps))

    both = [t for t in table if t["state"] in ("up", "down", "same")]
    total = {s: sum(t[f"cells_{s}"] for t in table) for s in ("up", "down", "same", "new", "removed")}
    return dict(
        sberbank=dict(before=head(one_a), after=head(one_b)),
        table=table,
        moves=moves,
        totals=dict(total, changed=total["up"] + total["down"], compared=total["up"] + total["down"] + total["same"], banks_changed=len({m["bank"] for m in moves}), banks=len(both)),
        not_read=[t["bank"] for t in table if t["state"] == "not_read"],
    )


def chart(res: dict, title: str, day_a: str, day_b: str) -> dict:
    """Grouped bars: every bank's rate on both days, highest later rate first (same spec format as every other chart)."""
    rows = [t for t in res["table"] if _has(t["rate_from"]) or _has(t["rate_to"])]
    rows.sort(key=lambda t: -(t["rate_to"] if _has(t["rate_to"]) else -1))
    t = res["totals"]
    facts = []
    s0, s1 = res["sberbank"]["before"], res["sberbank"]["after"]
    if _has(s0["rate"]) and _has(s1["rate"]):
        moved = "did not change" if s0["rate"] == s1["rate"] else f"moved from {s0['rate']:g}% to {s1['rate']:g}%"
        facts.append(f"Sberbank {moved}; its rank went from {int(s0['rank'])} of {s0['ranked']} to {int(s1['rank'])} of {s1['ranked']}.")
    changed = [x for x in rows if x["state"] in ("up", "down")]
    facts.append(
        f"For this deposit, {len(changed)} of {t['banks']} banks changed their rate: " + ", ".join(f"{x['bank']} {x['change_bps']:+g} bps" for x in changed[:6]) + "."
        if changed
        else f"For this deposit, none of the {t['banks']} banks read on both days changed its rate."
    )
    facts.append(f"Across all standard slabs and periods, {t['changed']:,} of {t['compared']:,} compared rates changed ({t['up']:,} up, {t['down']:,} down).")
    if res["not_read"]:
        facts.append("Not read on one of the days, so not compared: " + ", ".join(res["not_read"]) + ".")
    name = lambda b: S.SBER if b == "Sberbank" else b  # noqa: E731
    return dict(
        kind="bar_group",
        title=title,
        x=[name(x["bank"]) for x in rows],
        series=[dict(name=day_a, values=[x["rate_from"] if _has(x["rate_from"]) else None for x in rows]), dict(name=day_b, values=[x["rate_to"] if _has(x["rate_to"]) else None for x in rows])],
        x_title="",
        y_title="Interest rate (% p.a.)",
        facts=facts,
    )
