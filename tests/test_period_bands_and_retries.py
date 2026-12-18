"""Deposit-period bands, Sberbank's two published amount categories, and the reconnect-on-reset behaviour (Bank of Baroda error 10054)."""

import pandas as pd
import pytest
import requests

from src.config import settings as S
from src.domain import periods, raw_workbook
from src.scrapers.common import http


def test_period_bands_are_contiguous_and_unambiguous():
    b = periods.bands()
    assert [(x.lo, x.hi) for x in b][0][0] == 7 and b[-1].label == "Exactly 10 years"
    assert all(y.lo == x.hi + 1 for x, y in zip(b, b[1:]))  # no gap and no overlap between neighbouring periods
    assert len({x.label for x in b}) == len(b) and all(x.lo <= x.at <= x.hi for x in b)
    assert not set(periods.representative_days()) & set(S.TENOR_GRID)  # a band's compare-at day never clashes with an exact-day label
    assert S.MARKET_TENORS == periods.representative_days()


def test_every_boundary_day_belongs_to_the_right_band():
    for day, label in [(14, "7-14 days"), (15, "15-30 days"), (90, "31-90 days"), (91, "91-180 days"), (180, "91-180 days"), (181, "181-240 days"), (241, "241 days to under 1 year"), (364, "241 days to under 1 year"), (365, "1 year to under 2 years"), (3649, "5 years to under 10 years"), (3650, "Exactly 10 years")]:
        assert periods.band_of(day).label == label
    assert periods.band_of(6) is None  # below the shortest published period: no band, so no invented rate


def test_sberbank_raw_has_exactly_the_published_two_categories():
    d = raw_workbook.read_standard(S.RAW_STANDARD)
    s = d[d.source_id == "sber_corporate"]
    assert len(s) == 20 and set(zip(s.amt_lo, s.amt_hi)) == {(0.0, 3.0), (3.0, 1e9)}
    lo = s[s.amt_lo == 0].sort_values("d_lo").rate.tolist()
    hi = s[s.amt_lo == 3].sort_values("d_lo").rate.tolist()
    assert lo == [0.25, 0.5, 0.75, 5.0, 1.25, 1.25, 2.7, 2.75, 2.75, 2.75]
    assert hi == [3.75, 4.75, 6.0, 6.0, 6.0, 4.5, 4.0, 4.0, 4.0, 4.0]
    assert not raw_workbook.validate_standard(d)


def test_a_reset_connection_is_retried_on_a_new_connection(monkeypatch):
    calls = []

    class Ok:
        status_code = 200

    def flaky(self, url, **k):
        calls.append(url)
        if len(calls) < 3:
            raise requests.exceptions.ConnectionError("('Connection aborted.', ConnectionResetError(10054))")
        return Ok()

    monkeypatch.setattr(requests.Session, "get", flaky)
    monkeypatch.setattr(http, "RESET_WAITS_S", (0, 0, 0))
    assert http.fetch("https://bankofbaroda.bank.in/x").status_code == 200 and len(calls) == 3


def test_a_site_that_keeps_resetting_still_fails_loudly(monkeypatch):
    monkeypatch.setattr(requests.Session, "get", lambda self, url, **k: (_ for _ in ()).throw(requests.exceptions.ConnectionError("reset")))
    monkeypatch.setattr(http, "RESET_WAITS_S", (0, 0))
    with pytest.raises(requests.exceptions.ConnectionError):
        http.fetch("https://bankofbaroda.bank.in/x")


def test_connection_check_visits_one_page_at_a_time_per_bank_site(monkeypatch):
    from src.tools import preflight

    seen = []
    monkeypatch.setattr(preflight, "check_one", lambda s: (seen.append(s.url), dict(url=s.url, ok=True))[1])
    monkeypatch.setattr(preflight.time, "sleep", lambda s: None)
    out = preflight.check_all()
    assert [r["url"] for r in out] == list(dict.fromkeys(r["url"] for r in out)) and len(seen) == len(out)


def test_bank_pages_are_read_in_a_hidden_browser_unless_a_bank_is_listed(monkeypatch, tmp_path):
    from src.scrapers import adapter

    assert S.SCRAPER_HEADED is False
    assert "--headed" not in adapter._command("sbi", tmp_path)
    assert S.SCRAPER_HEADED_BANKS == {"hdfc"} and "--headed" in adapter._command("hdfc", tmp_path)  # HDFC refuses a hidden browser (403): its own window by default
    monkeypatch.setattr(S, "SCRAPER_HEADED_BANKS", {"hdfc"})
    assert "--headed" in adapter._command("hdfc", tmp_path) and "--headed" not in adapter._command("sbi", tmp_path)
