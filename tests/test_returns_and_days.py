"""Returns calculator and two-day comparison: exact slabs (edges included), correct arithmetic, nothing estimated."""

import math
from datetime import date

import numpy as np
import pandas as pd
import pytest

from src.config import settings as S
from src.domain import confirmed_rates, day_compare, market, returns
from src.domain.returns import CR, calculate, earnings
from src.domain.schema import COLUMNS

RAW = pd.read_csv(S.ROOT / "samples" / "raw_standard.csv").assign(effective=lambda d: d.effective.fillna("").astype(str))
SBER = [  # days, under Rs 3 Cr, Rs 3 Cr and above - the official page (photo of 16 Dec 2026)
    ((7, 14), 0.25, 3.75),
    ((15, 30), 0.50, 4.75),
    ((31, 90), 0.75, 6.00),
    ((91, 180), 5.00, 6.00),
    ((181, 240), 1.25, 6.00),
    ((241, 364), 1.25, 4.50),
    ((365, 729), 2.70, 4.00),
    ((730, 1094), 2.75, 4.00),
    ((1095, 1824), 2.75, 4.00),
    ((1825, 3649), 2.75, 4.00),
]


def rows(*items):
    """(bank, product, amt_lo, amt_hi, d_lo, d_hi, rate, status)"""
    out = [
        dict(source_id=b.lower() + p, bank=b, product=p, series=f"{b} {p}", status=st, effective="2026-12-16", amt_label=f"{lo}-{hi}", tenor_label=f"{a}-{z}", amt_lo=lo, amt_hi=hi, d_lo=a, d_hi=z, rate=r)
        for b, p, lo, hi, a, z, r, st in items
    ]
    return pd.DataFrame(out, columns=COLUMNS)


# ------------------------------------------------------------------ arithmetic
def test_matches_sberbanks_own_calculator_example():
    """The bank's page: Rs 1,00,00,000 for 7 days at 0.25% -> interest 479, TDS 48, net 431, maturity 1,00,00,431."""
    assert earnings(CR, 0.25, 7) == dict(interest=479, tds=48, net=431, maturity=10_000_431)
    s = calculate(RAW, CR, 7)["sberbank"]
    assert (s["rate"], s["interest"], s["tds"], s["net"], s["maturity"]) == (0.25, 479, 48, 431, 10_000_431)


@pytest.mark.parametrize("method", returns.METHODS)
@pytest.mark.parametrize("days", [7, 90, 180, 181, 365, 730, 3650])
def test_parts_always_add_up(method, days):
    for amt in (5_000_000, 29_999_999, 30_000_000, 230_000_000, 12_345_678_901):
        e = earnings(amt, 6.85, days, method)
        assert e["maturity"] == amt + e["interest"] - e["tds"] and e["net"] == e["interest"] - e["tds"] and all(isinstance(v, int) for v in e.values())


def test_quarterly_compounding_only_after_180_days_and_by_the_textbook_formula():
    assert earnings(CR, 7, 180, "quarterly") == earnings(CR, 7, 180)
    assert earnings(CR, 7, 365, "quarterly")["interest"] == math.floor(CR * ((1 + 0.07 / 4) ** 4 - 1) + 0.5)
    assert earnings(CR, 7, 1095, "quarterly")["interest"] > earnings(CR, 7, 1095)["interest"]


# ------------------------------------------------------------------ Sberbank's two slabs
@pytest.mark.parametrize("span,small,large", SBER)
def test_sberbank_has_exactly_two_slabs_split_at_3_crore(span, small, large):
    own = RAW[RAW.bank == "Sberbank"]
    for day in (span[0], span[1]):
        for amt in (5_000_000, CR, 2 * CR, 29_999_999):  # 50 lakh, 1 Cr, 2 Cr, one rupee below 3 Cr
            assert calculate(own, amt, day)["sberbank"]["rate"] == small, (amt, day)
        for amt in (3 * CR, 3 * CR + 1, 23 * CR, 100 * CR, 1000 * CR):
            s = calculate(own, amt, day)["sberbank"]
            assert (s["rate"], s["slab_min"], s["slab_max"]) == (large, large, large), (amt, day)


def test_the_confirmed_table_equals_the_official_page():
    d, meta, why = confirmed_rates.load("sber_corporate", today=date.fromisoformat(_stamp()))
    assert not why and len(d) == 20
    for (lo, hi), small, large in SBER:
        assert list(d[(d.d_lo == lo) & (d.d_hi == hi)].sort_values("amt_lo").rate) == [small, large]


def _stamp():
    import json

    return json.loads((S.ROOT / "config" / "confirmed" / "sber_corporate.json").read_text(encoding="utf-8"))["confirmed_on"]


def test_exactly_10_years_is_not_published_by_sberbank_and_nothing_is_substituted():
    r = calculate(RAW, 23 * CR, 3650)
    assert r["sberbank"] is None and "No published rate" in r["sberbank_reason"]
    assert calculate(RAW, 23 * CR, 3649)["sberbank"]["rate"] == 4.0
    assert all(x["vs_sberbank"] is None for x in r["eligible"])


# ------------------------------------------------------------------ every bank, every edge
def _expected(g, amount, day):
    """The one published rate for this cell, read straight from the bank's own rows (None = nothing published, or two rates that disagree)."""
    m = (g["lo"] <= amount) & (amount < g["hi"]) & (g["a"] <= day) & (day <= g["z"])
    vals = set(np.round(g["rate"][m], 4))
    return vals.pop() if len(vals) == 1 else None


@pytest.mark.parametrize("policy,products", [("callable", ("callable", "withdrawable", "corporate")), ("noncallable", ("noncallable", "nonwithdrawable"))])
def test_every_bank_is_exact_at_its_own_slab_edges(policy, products):
    """One rupee below, at, and one rupee above EVERY amount at which any bank changes its slab, on the first and last days of common periods."""
    d = RAW[RAW["product"].isin(products) & RAW.status.isin(S.DEFAULT_STATUSES)]
    edges = sorted({round(v * CR) for v in pd.concat([d.amt_lo, d.amt_hi]) if 0.01 <= v <= 1000})
    amounts = sorted({a + k for a in edges for k in (-1, 0, 1)} | {5_000_000, 230_000_000})
    days = [7, 90, 91, 180, 364, 365, 1825, 3650]
    got = market.pick_products(market.series_rows(d, [a / CR for a in amounts], days, S.DEFAULT_STATUSES), policy)
    seen = {(r.bank, r.amount, r.tenor_days): (None if pd.isna(r.rate) else r.rate) for r in got.itertuples()}
    bank = {b: dict(lo=g.amt_lo.to_numpy(), hi=g.amt_hi.to_numpy(), a=g.d_lo.to_numpy(), z=g.d_hi.to_numpy(), rate=g.rate.to_numpy()) for b, g in d.groupby("bank")}
    wrong = [(b, a, t) for b, g in bank.items() for a in amounts for t in days if seen[b, a / CR, t] != _expected(g, a / CR, t)]
    assert not wrong, wrong[:5]
    assert len(seen) > 5000
    for a in (edges[3], edges[3] - 1, 230_000_000):  # and the calculator itself gives exactly those rates
        calc = {x["bank"]: x["rate"] for x in calculate(RAW, a, 365, policy)["eligible"]}
        assert calc == {b: r for b, g in bank.items() if (r := _expected(g, a / CR, 365)) is not None}


def test_range_shows_the_lowest_and_highest_rate_inside_the_standard_slab():
    d = rows(("Sberbank", "corporate", 3, 1e9, 7, 400, 4.0, "current"), ("A", "callable", 20, 24, 7, 400, 7.0, "current"), ("A", "callable", 24, 25, 7, 400, 6.5, "current"), ("A", "callable", 25, 90, 7, 400, 9.0, "current"))
    a = next(x for x in calculate(d, 23 * CR, 365)["eligible"] if x["bank"] == "A")
    assert (a["rate"], a["slab_min"], a["slab_max"]) == (7.0, 6.5, 7.0)  # the 9% slab starts at 25 Cr: another standard slab


def test_not_eligible_banks_are_listed_with_the_reason_and_ties_share_a_rank():
    d = rows(
        ("Sberbank", "corporate", 3, 1e9, 7, 400, 7.0, "current"),
        ("Tie", "callable", 3, 1e9, 7, 400, 7.0, "current"),
        ("Short", "callable", 3, 1e9, 7, 90, 7.5, "current"),
        ("Locked", "noncallable", 3, 1e9, 7, 400, 8.0, "current"),
        ("Clash", "callable", 3, 50, 7, 400, 6.0, "current"),
        ("Clash", "callable", 20, 50, 7, 400, 6.5, "current"),
        ("Old", "callable", 3, 1e9, 7, 400, 9.9, "stale"),
    )
    r = calculate(d, 23 * CR, 365)
    assert [(x["bank"], x["rank"]) for x in r["eligible"]] == [("Sberbank", 1), ("Tie", 1)]
    why = {x["bank"]: x["reason"] for x in r["not_eligible"]}
    assert set(why) == {"Short", "Locked", "Clash", "Old"} and "deposit type" in why["Locked"] and "two different" in why["Clash"] and "older" in why["Old"]


@pytest.mark.parametrize("amt,days", [(0, 365), (99_999, 365), (10_001 * CR, 365), (CR, 6), (CR, 3651), (CR, 0)])
def test_impossible_input_is_refused(amt, days):
    with pytest.raises(ValueError):
        calculate(RAW, amt, days)


# ------------------------------------------------------------------ two days
def test_two_days_up_down_same_new_removed_and_not_read():
    day = lambda x, y, z, w, st="current": rows(  # noqa: E731
        ("Sberbank", "corporate", 3, 1e9, 7, 400, 6.0, "current"),
        *[(b, "callable", 3, 1e9, 7, 400, r, "current") for b, r in (("Up", x), ("Down", y), ("Same", 5.0)) if r],
        *([("Gone", "callable", 3, 1e9, 7, 400, z, "current")] if z else [("Gone", "callable", 3, 1e9, 7, 90, 5.5, "current")]),
        ("Unread", "callable", 3, 1e9, 7, 400, w, st),
    )
    res = day_compare.compare(day(6.0, 7.0, 5.5, 6.2), day(6.5, 6.5, None, 6.9, "stale"), 23, 365)
    st = {t["bank"]: (t["state"], t["change_bps"]) for t in res["table"]}
    assert st == {"Sberbank": ("same", 0.0), "Up": ("up", 50.0), "Down": ("down", -50.0), "Same": ("same", 0.0), "Gone": ("removed", None), "Unread": ("not_read", None)}
    assert res["not_read"] == ["Unread"] and "Unread" not in {m["bank"] for m in res["moves"]}
    assert res["sberbank"]["before"]["rank"] == 3 and res["sberbank"]["after"]["rank"] == 3
    spec = day_compare.chart(res, "t", "2026-12-16", "2026-12-17")
    assert [s["name"] for s in spec["series"]] == ["2026-12-16", "2026-12-17"] and any("Not read" in f for f in spec["facts"])


def test_the_same_day_twice_has_no_changes():
    r = day_compare.compare(RAW, RAW, 22.5, 450)
    assert r["totals"]["changed"] == 0 and not r["moves"] and r["totals"]["compared"] > 1000


# ------------------------------------------------------------------ the AI assistant follows the dashboard's rules
@pytest.fixture()
def ask(monkeypatch):
    from src.agent.analyst import AnalystAgent
    from src.agent.memory import ConversationMemory
    from src.llm.offline import OfflineLLM

    later = RAW.copy()
    later.loc[later.bank == "RBL", "rate"] += 0.25
    days = [("r1", "2026-12-16T12:00:00", RAW), ("r2", "2026-12-17T09:00:00", later)]
    mem = ConversationMemory()
    return lambda q: AnalystAgent(OfflineLLM(), later, RAW, mem, history=lambda: days).ask(q)


def test_one_client_question_gives_the_same_rate_and_rank_as_the_calculator(ask):
    a = ask("Which bank offers the highest rate for a 23 crore callable deposit for exactly one year, and where does Sberbank rank?")
    n = len(calculate(RAW, 23 * CR, 365)["eligible"])
    assert a.grounded and f"of {n})" in a.text and "noncallable" not in a.text and a.chart["kind"] == "bar" and len(a.chart["x"]) == n


def test_a_follow_up_keeps_the_amount_and_the_type(ask):
    ask("Best rate for 23 crore non-callable for 1 year?")
    a = ask("And for 90 days?")
    assert "Rs 23 Cr at 90d (non-callable deposits)" in a.text and "Sberbank has no published rate" in a.text


def test_questions_about_two_days_use_the_stored_days_at_the_exact_period(ask):
    was = next(x["rate"] for x in calculate(RAW, 23 * CR, 365)["eligible"] if x["bank"] == "RBL")
    a = ask("Which rates changed between 2026-12-16 and 2026-12-17 at 23 cr for 1 year?")
    assert f"- RBL: {was:g}% to {was + 0.25:g}%" in a.text and "1 other banks changed" in a.text and a.chart["kind"] == "bar_group"
    assert "2 stored days: 2026-12-17, 2026-12-16" in ask("Which days have stored data?").text
    assert "no stored snapshot on or before 2026-11-01" in ask("What was the best rate on 2026-11-01 at 10 cr for 1 year?").text


@pytest.mark.parametrize("q,want", [("10 cr callable", "callable"), ("10 cr non-callable", "noncallable"), ("10 cr noncallable", "noncallable"), ("callable vs non callable", "best"), ("10 cr 90 days", None)])
def test_deposit_type_is_read_from_the_question(q, want):
    from src.nl2sql import params

    assert params.deposit_type(q) == want


# ------------------------------------------------------------------ history is only ever added to
def _day(store, day, df, run_id):
    import sqlite3

    store.save_run(run_id, "published", "live", df, [dict(source_id="x", ok=True, method="scraper", detail={})])
    with sqlite3.connect(store.path) as con:
        con.execute("UPDATE runs SET created=? WHERE run_id=?", (f"{day}T10:00:00", run_id))


def test_import_adds_missing_days_and_never_overwrites_one(tmp_path):
    from src.memory.store import Store

    here, there, changed = Store(tmp_path / "here.db"), Store(tmp_path / "there.db"), RAW.assign(rate=RAW.rate + 1)
    _day(here, "2026-12-16", RAW, "mine")
    _day(there, "2026-12-09", RAW, "old")
    _day(there, "2026-12-16", changed, "other")
    _day(there, "2026-12-17", changed, "new")
    assert [d["date"] for d in here.import_days(there.path)] == ["2026-12-09", "2026-12-17"]
    assert [(d["date"], d["run_id"]) for d in here.snapshot_days()] == [("2026-12-17", "new"), ("2026-12-16", "mine"), ("2026-12-09", "old")]
    assert here.load_rates("mine").rate.tolist() == RAW.rate.tolist() and len(here.load_rates("new")) == len(RAW)
    assert here.import_days(there.path) == []  # a second import changes nothing
    with pytest.raises(FileNotFoundError):
        here.import_days(tmp_path / "missing.db")


def test_a_value_supplied_later_never_drops_the_exact_period_already_added():
    """GigaChat may supply the amount while the period was read from the question: both must stay exact."""
    from src.nl2sql import datasets
    from src.nl2sql.engine import Engine

    e, t = Engine(None), datasets.build(RAW)
    e.builder = t.rebuild
    out = e._exact(e._exact(t, None, 365), 25, 365)
    assert len(out["bank_rates"].query("amount_cr == 25 and tenor_days == 365 and rate_pct.notna()")) >= 14


@pytest.mark.parametrize("text", ["between 9 and 16 December 2026", "from 9 to 16 Dec 2026", "9-16 December 2026", "9th and 16th of December 2026", "9 Dec 2026 and 16 Dec 2026", "December 9 and 16, 2026", "Dec 9, 2026 and Dec 16, 2026", "2026-12-09 and 2026-12-16"])
def test_two_days_that_share_one_month_are_both_read(text):
    from src.nl2sql import params

    assert params.dates(f"Which banks changed their rates {text} for a 23 crore deposit for exactly 365 days?") == ["2026-12-09", "2026-12-16"]


def test_numbers_that_are_not_dates_are_not_read_as_dates():
    from src.nl2sql import params

    for q in ("compare the 16 market banks at 23 crore", "between 20 and 25 crore for 30 to 90 days", "top 3 banks for 1 year"):
        assert params.dates(q) == [], q

