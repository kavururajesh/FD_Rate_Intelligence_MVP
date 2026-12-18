"""Deposit types (callable / non-callable never mixed), exact slab mapping, the common slab grid, and the historical date filter."""

from contextlib import closing
from datetime import date, timedelta

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from src.api import web
from src.api.routes import create_app
from src.config import settings as S
from src.domain import market as M
from src.domain import raw_workbook, slab_audit
from src.domain.buckets import amount_buckets
from src.llm.offline import OfflineLLM
from src.scrapers.adapter import to_canonical
from src.scrapers.banks import sber
from src.service import FDService
from src.tools.sources import load_sources

ALL = amount_buckets()
REPS = [b.rep for b in ALL]


def _frame(rows, product="callable", bank="Test", sid="t_callable"):
    """rows: (amt_lo, amt_hi, d_lo, d_hi, rate)"""
    return pd.DataFrame(
        [
            dict(
                source_id=sid,
                bank=bank,
                product=product,
                series=f"{bank} {product}",
                status="current",
                effective="2026-12-03",
                amt_label=f"{a}-{b}",
                tenor_label=f"{x}-{y}",
                amt_lo=a,
                amt_hi=b,
                d_lo=x,
                d_hi=y,
                rate=r,
            )
            for a, b, x, y, r in rows
        ]
    )


# ------------------------------------------------------------------ deposit type per source / URL
def test_every_configured_source_has_one_deposit_type_and_its_own_table():
    srcs = [
        s for s in load_sources(S.BANKS_FILE, include_disabled=True) if s.id not in ("pnbhousing_fd", "sber_tariffs")
    ]  # both switched off: a separate institution, and the Sberbank tariffs page kept for reference only
    by_bank = {}
    for s in srcs:
        cls = M.product_class(s.product)
        assert cls in ("callable", "noncallable"), f"{s.id}: product '{s.product}' is neither callable nor non-callable"
        if s.scrape_filter.get("product"):  # the row filter must ask for this source's own deposit type
            assert M.product_class(s.scrape_filter["product"]) == cls, f"{s.id}: filter {s.scrape_filter} contradicts product {s.product}"
        by_bank.setdefault(s.bank, {}).setdefault(cls, []).append(s)
    for bank, d in by_bank.items():
        if "callable" in d and "noncallable" in d:  # both on one URL is fine - but each must select a different table
            for c in d["callable"]:
                for n in d["noncallable"]:
                    sig = lambda x: (x.url, x.want, x.discover_from, tuple(sorted(x.scrape_filter.items())))  # noqa: E731
                    assert sig(c) != sig(n) or not (c.enabled and n.enabled), f"{bank}: {c.id} and {n.id} would read the same table"


def test_sberbank_non_callable_is_reserved_and_not_collected_until_published():
    s = {x.id: x for x in load_sources(S.BANKS_FILE, include_disabled=True)}
    assert s["sber_noncallable"].enabled is False and M.product_class(s["sber_noncallable"].product) == "noncallable"
    assert "sber_noncallable" not in {x.id for x in load_sources(S.BANKS_FILE)}


# ------------------------------------------------------------------ never mixed; Not Available
def _raw():
    return raw_workbook.load()[1]


def test_callable_and_non_callable_are_never_mixed():
    df = _raw()
    for policy in ("callable", "noncallable"):
        rows = M.scenarios(df, REPS, [90, 365], S.DEFAULT_STATUSES, policy)["rows"]
        have = rows[rows.rate.notna()]
        assert set(have["product"].map(M.product_class)) == {policy}
        # every rate shown is the bank's own published rate of THAT deposit type at that exact amount and period
        for r in have.itertuples():
            g = df[(df.source_id == r.source_id)]
            m = g[(g.amt_lo <= r.amount) & (r.amount < g.amt_hi) & (g.d_lo <= r.tenor_days) & (r.tenor_days <= g.d_hi)]
            assert len(m) and abs(float(m.rate.iloc[0]) - r.rate) < 1e-9


def test_a_bank_without_the_deposit_type_shows_not_available_never_the_other_type():
    df = _raw()
    non = M.scenarios(df, REPS, [90], S.DEFAULT_STATUSES, "noncallable")
    sb = non["rows"][non["rows"].bank == "Sberbank"]
    assert len(sb) == len(REPS) and sb.rate.isna().all() and (sb.match_quality == "Not offered").all() and (sb.product_note == "Not Available").all()
    assert non["scen"].sb_rate.isna().all() and (non["scen"].position == "Not comparable").all()
    hd = non["rows"][non["rows"].bank == "HDFC"]  # HDFC's workbook table is its withdrawable (callable) deposit
    assert hd.rate.isna().all()
    cal = M.scenarios(df, REPS, [90], S.DEFAULT_STATUSES, "callable")
    assert cal["rows"][cal["rows"].bank == "Sberbank"].rate.notna().all() and cal["scen"].sb_rate.notna().all()


def test_future_sberbank_non_callable_appears_automatically_once_published():
    df = _raw()
    sb = df[df.source_id == "sber_corporate"].copy()
    sb["source_id"], sb["product"], sb["series"], sb["rate"] = "sber_noncallable", "noncallable", "Sberbank noncallable", sb.rate + 0.5
    both = pd.concat([df, sb], ignore_index=True)
    non = M.scenarios(both, REPS, [90], S.DEFAULT_STATUSES, "noncallable")["scen"]
    cal = M.scenarios(both, REPS, [90], S.DEFAULT_STATUSES, "callable")["scen"]
    assert non.sb_rate.notna().all() and (non.sb_rate.values - cal.sb_rate.values == pytest.approx(0.5))  # own table per type, not substituted


# ------------------------------------------------------------------ slab mapping
def _sber_two_bands():
    bands = ["Less than INR 3 crore", "INR 3 crore and above"]
    body = [
        ("07 - 14 Days", [0.25, 3.75]),
        ("15 - 30 Days", [0.5, 4.75]),
        ("31 - 90 Days", [0.75, 6.0]),
        ("91 - 180 Days", [5.0, 6.0]),
        ("181 - 240 Days", [1.25, 6.0]),
        ("241 Days to less than 1 Year", [1.25, 4.5]),
        ("1 Year to less than 2 Years", [2.7, 4.0]),
        ("2 Years to less than 3 Years", [2.75, 4.0]),
        ("3 Years to less than 5 Years", [2.75, 4.0]),
        ("5 Years to less than 10 Years", [2.75, 4.0]),
    ]
    src = next(s for s in load_sources(S.BANKS_FILE) if s.id == "sber_corporate")
    return to_canonical(pd.DataFrame(sber.to_rows((bands, body), "2026-12-03", src.url)), src, "sber")


def test_sberbank_3cr_and_above_rate_applies_to_every_higher_slab_including_100cr_plus():
    df = _sber_two_bands()
    rows = M.scenarios(df, REPS, [30, 90, 365, 1825], S.DEFAULT_STATUSES, "callable")["rows"]
    sb = rows[rows.bank == "Sberbank"].pivot_table(index="amount", columns="tenor_days", values="rate")
    want = {30: 4.75, 90: 6.0, 365: 4.0, 1825: 4.0}
    for amt in [b.rep for b in ALL if b.lo >= 3]:  # 3-5 ... 100+ : the one published >= 3 Cr rate, every time
        assert {d: sb.loc[amt, d] for d in want} == want, amt
    assert {d: sb.loc[2.0, d] for d in want} == {30: 0.5, 90: 0.75, 365: 2.7, 1825: 2.75}  # < 3 Cr keeps its own rate
    assert (rows[rows.bank == "Sberbank"].match_quality != "Conflicting overlap").all()


def test_bank_with_one_wide_slab_vs_bank_with_four_narrow_slabs_keeps_every_exact_rate():
    a = _frame([(10, 25, 0, 400, 6.0)], bank="A", sid="a_callable")
    b = _frame([(10, 12.5, 0, 400, 6.1), (12.5, 15, 0, 400, 6.2), (15, 20, 0, 400, 6.3), (20, 25, 0, 400, 6.4)], bank="B", sid="b_callable")
    df = pd.concat([a, b])
    out = M.scenarios(df, [11.5, 13.75, 17.5, 22.5], [90], ["current"], "callable")["rows"]
    got = {(r.bank, r.amount): r.rate for r in out.itertuples()}
    assert [got[("A", x)] for x in (11.5, 13.75, 17.5, 22.5)] == [6.0] * 4  # A's one rate applies to each smaller slab
    assert [got[("B", x)] for x in (11.5, 13.75, 17.5, 22.5)] == [6.1, 6.2, 6.3, 6.4]  # B's four exact rates, never averaged
    atoms = slab_audit.common_grid(df)
    assert atoms == [(0.0, 10.0), (10.0, 12.5), (12.5, 15.0), (15.0, 20.0), (20.0, 25.0), (25.0, float("inf"))]  # complete, no overlaps


def test_boundaries_belong_to_the_slab_that_starts_there_and_gaps_are_not_available():
    df = _frame([(3, 10, 7, 90, 5.0), (10, 25, 7, 90, 6.0), (25, 1e9, 7, 90, 6.5), (3, 10, 92, 365, 5.5)])  # tenor 91 is not published
    r = {(a, d): slab_audit.direct_lookup(df, a, d)[0] for a in (2.99, 3, 9.99, 10, 24.99, 25, 5000) for d in (7, 90, 91, 92)}
    assert r[(2.99, 90)] is None and r[(3, 90)] == 5.0 and r[(9.99, 90)] == 5.0 and r[(10, 90)] == 6.0 and r[(24.99, 90)] == 6.0 and r[(25, 90)] == 6.5
    assert r[(5000, 90)] == 6.5  # open-ended top
    out = M.series_rows(df, [9.99, 10.0], [90, 91], ["current"])
    got = {(x.amount, x.tenor_days): x.rate for x in out.itertuples()}
    assert got[(9.99, 90)] == 5.0 and got[(10.0, 90)] == 6.0 and pd.isna(got[(10.0, 91)]) and pd.isna(got[(9.99, 91)])  # a gap is empty, never filled
    finds = slab_audit.audit_source(df)
    assert any(f["check"] == "tenor gap" for f in finds)


def test_audit_catches_conflicting_overlaps():
    df = _frame([(3, 10, 7, 90, 5.0), (5, 15, 30, 120, 5.5)])
    assert any(f["check"] == "conflict" for f in slab_audit.audit_source(df))


def test_raw_data_passes_the_boundary_audit_for_every_bank_and_deposit_type():
    summary, finds = slab_audit.audit(_raw())
    assert finds.empty, finds.to_string()
    assert set(summary.deposit_type) <= {"callable", "noncallable"}  # nothing is 'any'


def test_bands_report_keeps_the_two_deposit_types_apart():
    rep = slab_audit.bands_report(_raw())
    assert set(rep.deposit_type) == {"callable", "noncallable"} and rep.groupby(["bank", "deposit_type"]).size().max() == 1
    assert rep[rep.bank == "Sberbank"].deposit_type.tolist() == ["callable"]


# ------------------------------------------------------------------ dates (history, freshness, retention)
def _seed(store, back_days, hdfc_step=0.05, blocked_back=None):
    raw = _raw()
    ids = {}
    for back in back_days:
        d = date.today() - timedelta(days=back)
        df = raw.copy()
        df.loc[df.bank == "HDFC", "rate"] = (df.loc[df.bank == "HDFC", "rate"] - hdfc_step * back).round(4)  # each day has its own rates
        rid = f"{d:%Y%m%d}-120000"
        store.save_run(rid, "published", "live", df, [])
        with closing(store._conn()) as con, con:
            con.execute("UPDATE runs SET created=? WHERE run_id=?", (f"{d}T12:00:00", rid))
        ids[back] = rid
    if blocked_back is not None:
        d = date.today() - timedelta(days=blocked_back)
        store.save_run(f"{d:%Y%m%d}-130000", "blocked", "live", _raw(), [])
        with closing(store._conn()) as con, con:
            con.execute("UPDATE runs SET created=? WHERE run_id=?", (f"{d}T13:00:00", f"{d:%Y%m%d}-130000"))
    return ids


def _client(store, files, monkeypatch):
    monkeypatch.setattr(web, "svc", FDService(store, OfflineLLM(), files))
    return TestClient(create_app())


def _hdfc(client, **extra):
    d = client.get("/api/market/compare", params=dict(mode="live", policy="callable", amount=15, tenor=90, **extra))
    assert d.status_code == 200, d.text
    return d


@pytest.fixture()
def history(store, files, monkeypatch):
    _seed(store, [0, 1, 3], blocked_back=2)
    return _client(store, files, monkeypatch), store


def test_options_list_only_days_with_a_validated_snapshot(history):
    c, _ = history
    snap = c.get("/api/market/options", params=dict(mode="live")).json()["snapshot"]
    assert snap["is_today"] and snap["warning"] == "" and snap["data_date"] == date.today().isoformat()
    want = [(date.today() - timedelta(days=b)).isoformat() for b in (0, 1, 3)]
    assert snap["dates"] == want  # the blocked day (2 days ago) and days with no run are not offered


def test_default_is_today_and_a_chosen_day_shows_that_days_exact_rates(history):
    c, _ = history
    today = c.get("/api/market/overview", params=dict(mode="live", policy="callable", amount=15, tenor=90)).json()
    assert today["source"]["data_date"] == date.today().isoformat() and today["source"]["is_today"] and not today["source"]["warning"]
    old = (date.today() - timedelta(days=3)).isoformat()
    h = c.get("/api/market/overview", params=dict(mode="live", policy="callable", amount=15, tenor=90, date=old)).json()
    assert h["source"]["data_date"] == old and h["source"]["is_today"] is False and h["filters"]["date"] == old
    # the day's HDFC rate really is that day's (history was seeded 0.05 lower per day back)
    b_today = {r["bank"]: r["rate"] for r in c.get("/api/market/compare", params=dict(mode="live", policy="callable", amount=15, tenor=90)).json()["table"]}
    b_old = {
        r["bank"]: r["rate"] for r in c.get("/api/market/compare", params=dict(mode="live", policy="callable", amount=15, tenor=90, date=old)).json()["table"]
    }
    assert b_today["HDFC"] is not None and b_old["HDFC"] == pytest.approx(b_today["HDFC"] - 0.15)


def test_a_day_without_a_validated_snapshot_is_never_generated(history):
    c, _ = history
    gap = (date.today() - timedelta(days=2)).isoformat()  # only a blocked run exists that day
    r = c.get("/api/market/overview", params=dict(mode="live", date=gap))
    assert r.status_code == 404 and "No validated rates" in r.json()["detail"] and gap not in r.json()["detail"].split("Available dates:")[1]
    assert c.get("/api/market/overview", params=dict(mode="live", date=(date.today() + timedelta(days=1)).isoformat())).status_code == 404
    assert c.get("/api/market/overview", params=dict(mode="live", date="03-12-2026")).status_code == 422


def test_if_today_is_missing_the_last_verified_data_is_shown_with_its_real_date_and_a_warning(store, files, monkeypatch):
    _seed(store, [1, 4])
    c = _client(store, files, monkeypatch)
    snap = c.get("/api/market/options", params=dict(mode="live")).json()["snapshot"]
    yday = (date.today() - timedelta(days=1)).isoformat()
    assert snap["data_date"] == yday and snap["is_today"] is False and "not available yet" in snap["warning"] and "1 day old" in snap["warning"]
    ov = c.get("/api/market/overview", params=dict(mode="live", policy="callable", amount=15, tenor=90)).json()
    assert ov["source"]["data_date"] == yday and ov["source"]["warning"] and ov["filters"]["warning"]


def test_every_view_accepts_the_date_and_the_deposit_type(history):
    c, _ = history
    old = (date.today() - timedelta(days=1)).isoformat()
    for policy in ("callable", "noncallable"):
        base = dict(mode="live", policy=policy, date=old)
        for ep, extra in [
            ("overview", {}),
            ("heatmap", {}),
            ("curves", dict(amount=15)),
            ("simulate", dict(amount=15, tenor=90, adj_bps=25)),
            ("compare", dict(amount=15, tenor=90)),
            ("pricing", dict(amount=15, tenor=90)),
            ("slabs", dict(amount=15, tenor=90)),
            ("options", {}),
        ]:
            r = c.get(f"/api/market/{ep}", params={**base, **extra})
            assert r.status_code == 200, (ep, policy, r.text[:200])
        ask = c.post("/api/market/ask", json=dict(question="Where does Sberbank stand?", scope="dashboard", amount=15, tenor=90, **base))
        assert ask.status_code == 200 and ask.json()["text"]
        chat = c.post("/api/chat", json=dict(question="What is the best rate for 10 cr for 90 days?", mode="live", date=old))
        assert chat.status_code == 200 and chat.json()["text"]
    ov = c.get("/api/market/overview", params=dict(mode="live", policy="noncallable", amount=15, tenor=90)).json()
    assert ov["headline"]["sb_rate"] is None and ov["headline"]["position"] == "Not comparable"  # Sberbank: Not Available
    assert c.get("/api/market/options", params=dict(mode="live")).json()["sber_offers"] == ["callable"]


def test_daily_snapshots_are_kept_forever_while_working_runs_are_pruned(store):
    ids = _seed(store, [0, 1, 2, 3, 4, 5, 6], blocked_back=0)
    for i in range(5):
        store.save_run(f"29990101-0000{i}", "blocked", "live", None, [])
    store.prune(keep=2)
    kept = {r for r in store.list_runs(100).run_id}
    assert set(ids.values()) <= kept  # all 7 daily snapshots survive
    assert len([d for d in store.snapshot_days()]) == 7
    assert len(kept) < 7 + 6  # the surplus working runs were pruned
    # a day's later run does not overwrite the earlier snapshots of other days
    assert store.load_rates(ids[3]).query("bank == 'HDFC'").rate.max() < store.load_rates(ids[0]).query("bank == 'HDFC'").rate.max()
