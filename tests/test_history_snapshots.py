"""Daily snapshots: one approved snapshot per day, never overwritten, retention, constraints, and date-wise questions in the AI engine."""

import sqlite3

import pandas as pd
import pytest

from src.config import settings as S
from src.domain.schema import COLUMNS
from src.memory import store as store_mod
from src.memory.store import Store
from src.nl2sql import datasets, params as P
from src.nl2sql.engine import Engine


TENOR_BANDS = [(7, 14), (15, 30), (31, 90), (91, 180), (181, 240), (241, 364), (365, 729), (730, 1094), (1095, 1824), (1825, 3649)]
BANKS = [("Sberbank", "corporate", "sber_corporate", 4.0), ("HDFC", "callable", "hdfc_callable", 6.6), ("AU SFB", "callable", "au_callable", 8.1), ("Axis", "callable", "axis_callable", 6.0)]


@pytest.fixture(scope="module")
def base():
    """A small made-up rate table in the standard format (4 banks), so the tests do not depend on any real data."""
    rows = []
    for bank, product, sid, rate in BANKS:
        for lo, hi in ((0.0, 3.0), (3.0, 1e9)):
            for d_lo, d_hi in TENOR_BANDS:
                rows.append((sid, bank, product, f"{bank} {product}", "current", "2026-12-09", f"{lo:g}-{hi:g}", f"{d_lo}-{d_hi}", lo, hi, d_lo, d_hi, rate - (0.5 if lo == 0 else 0)))
    return pd.DataFrame(rows, columns=COLUMNS)


def _save(st, monkeypatch, run_id, when, df, status="published"):
    monkeypatch.setattr(store_mod, "now_iso", lambda: when)
    st.save_run(run_id, status, "live", df, [dict(source_id="x", ok=True, method="html", detail={"url": "https://example.test/rates"})], ["a note"], dict(errors=[], warnings=["w"]))


def _lower(df, by):
    d = df.copy()
    d["rate"] = (d["rate"] - by).clip(lower=0.1)
    return d


@pytest.fixture
def store(tmp_path, monkeypatch, base):
    st = Store(tmp_path / "t.db")
    _save(st, monkeypatch, "r1", "2026-12-07T09:00:00", _lower(base, 0.25))
    _save(st, monkeypatch, "r2a", "2026-12-08T09:00:00", _lower(base, 0.2))
    _save(st, monkeypatch, "r2b", "2026-12-08T17:00:00", _lower(base, 0.1))  # a second published run on the same day
    _save(st, monkeypatch, "r3", "2026-12-09T09:00:00", base)
    return st


def test_one_approved_snapshot_per_day_and_none_overwritten(store):
    days = store.snapshot_days()
    assert [d["date"] for d in days] == ["2026-12-09", "2026-12-08", "2026-12-07"]
    assert days[1]["run_id"] == "r2b" and days[1]["snapshot_id"] == "SNAP-20261208"  # the last published run of the day
    assert store.snapshot_on("2026-12-07")[0] == "r1" and store.snapshot_on("2026-12-02") == (None, None)  # exactly that day, never a neighbour
    assert len(store.load_rates("r2a")) > 0  # the earlier run of the day is still stored


def test_rate_history_has_every_day_with_the_same_columns(store, base):
    h = store.rate_history()
    assert set(h.snapshot_date) == {"2026-12-07", "2026-12-08", "2026-12-09"}
    assert set(COLUMNS) <= set(h.columns) and len(h[h.snapshot_date == "2026-12-09"]) == len(base)
    assert set(store.rate_history(since="2026-12-08").snapshot_date) == {"2026-12-08", "2026-12-09"}


def test_checks_and_indexes_exist(store):
    con = sqlite3.connect(store.path)
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("INSERT INTO rates VALUES('r','s','b','p','se','current','2026-12-09','a','t',5,1,0,10,7)")  # amt_lo >= amt_hi
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("INSERT INTO rates VALUES('r','s','b','p','se','current','2026-12-09','a','t',1,5,0,10,99)")  # rate above 25
    names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"idx_rates_run_source", "idx_runs_status_created", "idx_validation_run"} <= names
    assert con.execute("SELECT COUNT(*) FROM validation_results WHERE run_id='r1'").fetchone()[0] == 2  # one warning + one review note
    con.close()


def test_old_database_without_checks_is_upgraded_without_losing_rows(tmp_path, base):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE rates(run_id TEXT, source_id TEXT, bank TEXT, product TEXT, series TEXT, status TEXT, effective TEXT, amt_label TEXT, tenor_label TEXT, amt_lo REAL, amt_hi REAL, d_lo INTEGER, d_hi INTEGER, rate REAL)")
    con.execute("CREATE TABLE runs(run_id TEXT PRIMARY KEY, created TEXT, status TEXT, mode TEXT, reasons TEXT, qa TEXT, brief TEXT, decided_by TEXT, decided_at TEXT)")
    con.execute("INSERT INTO runs(run_id, created, status) VALUES('old1', '2026-12-01T09:00:00', 'published')")
    base.head(50).assign(run_id="old1").to_sql("rates", con, if_exists="append", index=False)
    con.commit(); con.close()
    st = Store(path)
    assert len(st.load_rates("old1")) == 50 and st.snapshot_days()[0]["date"] == "2026-12-01"


def test_retention_keeps_one_month_and_expires_older_days(store):
    store.prune(retention_days=0)  # 0 = keep for ever
    assert len(store.snapshot_days()) == 3
    from datetime import date

    store.prune(retention_days=(date.today() - date(2026, 12, 8)).days)  # a limit that ends on 8 Dec, whatever day the test runs: only 7 Dec expires
    assert [d["date"] for d in store.snapshot_days()] == ["2026-12-09", "2026-12-08"] and store.snapshot_on("2026-12-07") == (None, None)


def test_retention_never_removes_the_newest_day(store):
    store.prune(retention_days=1)  # every stored day is older than one day ...
    assert [d["date"] for d in store.snapshot_days()] == ["2026-12-09"]  # ... but the newest stays: it is what the screens show


def _tables(store, base):
    days = store.snapshot_days()[::-1]
    snaps = [(d["date"], d["run_id"], store.load_rates(d["run_id"])) for d in days]
    return datasets.build(base, snapshots=snaps)


@pytest.fixture(scope="module")
def engine():
    return Engine(None)


def test_dates_are_read_from_a_question():
    from datetime import date

    t = date(2026, 12, 9)
    assert P.dates("rate on 5 Dec 2026", t) == ["2026-12-05"]
    assert P.dates("between 1 December and 8 December", t) == ["2026-12-01", "2026-12-08"]
    assert P.dates("since yesterday", t) == ["2026-12-08"] and P.dates("3 days ago vs today", t) == ["2026-12-06", "2026-12-09"]
    assert P.dates("no date here", t) == [] and P.dates("31 Feb", t) == []  # an impossible day is ignored, not guessed


def test_trend_and_change_questions_use_the_stored_days(store, base, engine):
    tb = _tables(store, base)
    out = engine.ask("How has Sberbank trended over time at 10 Cr for 1 year?", tb, user="h1")
    assert out["tier"] == "verified" and [r[0] for r in out["rows"]] == ["2026-12-07", "2026-12-08", "2026-12-09"]
    sber = [r[1] for r in out["rows"]]
    assert sber[0] < sber[1] < sber[2]  # the stored days were lowered by 0.25, 0.10, 0
    out = engine.ask("Which rates changed since 7 Dec at 10 Cr 1 year?", tb, user="h2")
    assert out["tier"] == "verified" and out["rows"] and all(abs(r[3] - 0.25) < 0.011 for r in out["rows"] if r[3] is not None)


def test_a_day_without_a_snapshot_is_never_invented(store, base, engine):
    tb = _tables(store, base)
    early = engine.ask("what was the rate on 2 Dec at 10 Cr 1 year", tb, user="h3")
    assert early["tier"] == "clarify" and "no stored snapshot" in early["answer"]
    gap = engine.ask("what was HDFC's rate on 7 Dec at 10 Cr 1 year", tb, user="h4")
    assert gap["tier"] == "verified" and {r[0] for r in gap["rows"]} == {"2026-12-07"}


def test_only_one_day_stored_says_so(tmp_path, monkeypatch, base, engine):
    st = Store(tmp_path / "one.db")
    _save(st, monkeypatch, "only", "2026-12-09T09:00:00", base)
    tb = datasets.build(base, snapshots=[("2026-12-09", "only", base)])
    out = engine.ask("how has Sberbank trended over time", tb, user="h5")
    assert out["tier"] == "clarify" and "at least 2 stored daily snapshots" in out["answer"]


def test_generated_sql_cannot_reach_other_tables(store, base):
    from src.nl2sql import validator
    from src.nl2sql.validator import SqlRejected

    schema = engine_schema()
    with pytest.raises(SqlRejected):
        validator.check("SELECT * FROM daily_snapshots", schema)
    with pytest.raises(SqlRejected):
        validator.check("SELECT * FROM runs", schema)
    assert validator.check("SELECT snapshot_date, bank FROM rate_history", schema).views == ["rate_history"]


def engine_schema():
    from src.nl2sql import semantic

    return semantic.load().schema()


def test_daily_report_is_built_from_the_snapshots(store, tmp_path):
    from src.tools import daily_report

    res = daily_report.build(out_root=tmp_path, store=store)
    page = open(res["html"], encoding="utf-8").read()
    assert "Daily rate report" in page and "SNAP-20261209" in page and "Where Sberbank stands today" in page
    assert "rates up" in page and "<script" not in page  # compared with 8 Dec; no scripts in a mail
    assert res["data"]["prev"]["date"] == "2026-12-08" and open(res["text"], encoding="utf-8").read().startswith("FD rate daily report")


def test_daily_report_refuses_to_send_without_settings(store, tmp_path):
    from src.tools import daily_report

    res = daily_report.build(out_root=tmp_path, store=store)
    with pytest.raises(RuntimeError, match="cannot send"):
        daily_report.send(res)
