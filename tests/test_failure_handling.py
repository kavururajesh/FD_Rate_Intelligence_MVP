"""Failure handling of the extraction: a bank whose page cannot be read must never vanish silently and never be invented.
Business-confirmed rates (Sberbank), carry-forward of the newest earlier rates, and their limits."""

import json
from datetime import date, timedelta

import pytest

from src.agent.state import Trace
from src.agent.supervisor import Supervisor
from src.config import settings as S
from src.domain import confirmed_rates as CR
from src.domain.schema import COLUMNS
from src.llm.offline import OfflineLLM
from src.service import FDService
from src.tools.sources import load_sources


def _confirmed_folder(tmp_path, df, on):
    d = tmp_path / "confirmed"
    d.mkdir()
    df[COLUMNS].to_csv(d / "sber_corporate.csv", index=False)
    (d / "sber_corporate.json").write_text(json.dumps(dict(confirmed_on=on.isoformat(), confirmed_by="tester", evidence="checked the official page")))
    return d


@pytest.fixture()
def first_run(store, browser, fixture_site, files):
    sup = Supervisor(OfflineLLM(), store, browser, Trace("run1", store), files)
    return sup.run("run1", load_sources(), "local")


def _break(srcs, site, source_id, url="/missing.html"):
    for s in srcs:
        if s.id == source_id:
            s.url = site + url
    return srcs


def test_confirmed_rates_valid_expired_future_and_broken(tmp_path, first_run):
    sb = first_run.df[first_run.df.source_id == "sber_corporate"]
    today = date.today()
    d = _confirmed_folder(tmp_path, sb, today)
    df, meta, why = CR.load("sber_corporate", folder=d)
    assert why == "" and len(df) == len(sb) and set(df.status) == {"current"} and meta["confirmed_by"] == "tester"
    assert CR.load("sber_corporate", today=today + timedelta(days=S.CONFIRMED_MAX_AGE_DAYS + 1), folder=d)[0] is None   # expires
    assert "future" in CR.load("sber_corporate", today=today - timedelta(days=1), folder=d)[2]
    assert "no business-confirmed" in CR.load("sbi_bulk", folder=d)[2]
    bad = sb.copy()
    bad.loc[bad.index[0], "rate"] = 99
    bad.to_csv(d / "sber_corporate.csv", index=False)
    assert CR.load("sber_corporate", folder=d)[0] is None and "rate checks" in CR.load("sber_corporate", folder=d)[2]
    (d / "sber_corporate.json").write_text("{not json")
    assert CR.load("sber_corporate", folder=d)[0] is None   # unreadable confirmation never crashes a run


def test_confirm_stamps_today_and_needs_a_name(tmp_path, first_run):
    sb = first_run.df[first_run.df.source_id == "sber_corporate"]
    d = _confirmed_folder(tmp_path, sb, date.today() - timedelta(days=5))
    assert CR.load("sber_corporate", folder=d)[0] is None   # old
    with pytest.raises(CR.ConfirmedRatesError):
        CR.confirm("sber_corporate", "  ", folder=d)
    meta = CR.confirm("sber_corporate", "A. Person", "page checked", folder=d)
    assert meta["confirmed_on"] == date.today().isoformat() and CR.load("sber_corporate", folder=d)[0] is not None


def test_sber_page_down_with_fresh_confirmation_waits_for_approval_not_blocked(store, browser, fixture_site, files, first_run, tmp_path, monkeypatch):
    FDService(store, OfflineLLM(), files).approve("run1")
    sb = first_run.df[first_run.df.source_id == "sber_corporate"]
    monkeypatch.setattr(S, "CONFIRMED_DIR", _confirmed_folder(tmp_path, sb, date.today()))
    ctx = Supervisor(OfflineLLM(), store, browser, Trace("run2", store), files).run("run2", _break(load_sources(), fixture_site, "sber_corporate"), "local")
    assert ctx.status == "pending_review" and "sber_corporate" in ctx.confirmed
    assert any("confirmed by tester" in r and "approve to publish" in r for r in ctx.reasons)   # never published silently
    out = ctx.df[ctx.df.source_id == "sber_corporate"]
    assert len(out) == len(sb) and set(out.status) == {"current"} and "sber_corporate" not in ctx.carried


def test_sber_page_down_with_expired_confirmation_is_blocked(store, browser, fixture_site, files, first_run, tmp_path, monkeypatch):
    FDService(store, OfflineLLM(), files).approve("run1")
    sb = first_run.df[first_run.df.source_id == "sber_corporate"]
    monkeypatch.setattr(S, "CONFIRMED_DIR", _confirmed_folder(tmp_path, sb, date.today() - timedelta(days=3)))
    ctx = Supervisor(OfflineLLM(), store, browser, Trace("run2", store), files).run("run2", _break(load_sources(), fixture_site, "sber_corporate"), "local")
    assert ctx.status == "blocked" and any("confirmation" in w and "days old" in w for w in ctx.warnings)


def test_a_bank_that_fails_is_carried_forward_even_when_no_run_was_published(store, browser, fixture_site, files, first_run):
    assert store.published_ids() == []   # run1 waits for review: nothing published yet
    ctx = Supervisor(OfflineLLM(), store, browser, Trace("run2", store), files).run("run2", _break(load_sources(), fixture_site, "rbl_callable", "/gone.pdf"), "local")
    assert ctx.last_known.get("rbl_callable") == "run1" and "rbl_callable" in ctx.carried
    rows = ctx.df[ctx.df.source_id == "rbl_callable"]
    assert len(rows) and set(rows.status) == {"stale"}                        # visible, labelled older, never silently dropped
    assert any("carried forward" in w and "run1" in w for w in ctx.warnings)


def test_carry_forward_has_an_age_limit_and_then_uses_the_workbook(store, browser, fixture_site, files, first_run, monkeypatch):
    monkeypatch.setattr(S, "CARRY_MAX_DAYS", -1)   # every stored run counts as too old
    ctx = Supervisor(OfflineLLM(), store, browser, Trace("run2", store), files).run("run2", _break(load_sources(), fixture_site, "rbl_callable", "/gone.pdf"), "local")
    assert "rbl_callable" not in ctx.last_known and "rbl_callable" in ctx.from_workbook
    assert set(ctx.df[ctx.df.source_id == "rbl_callable"].status) == {"stale"}
