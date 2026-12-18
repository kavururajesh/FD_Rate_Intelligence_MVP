"""Bank registry, safe PDF discovery and administrator source management."""

import pytest

from src.tools import discover
from src.tools import sources as src

ALLOWED = ["axis.bank.in", "rbl.bank.in"]
PAGE = """<html><a href="/docs/domestic-fixed-deposit-interest-rates-3-crores-and-above-12-november-2026.pdf">Rates 3 crore and above</a>
<a href="/docs/domestic-fixed-deposit-interest-rates-3-crores-and-above-05-october-2026.pdf">Rates 3 crore and above (old)</a>
<a href="/docs/senior-citizen-tax-saver.pdf">Senior citizen tax saver</a>
<a href="https://evil.example/bulk-rates.pdf">Bulk rates</a><a href="/about">About us</a></html>"""


def mk(html, ct="text/html"):
    return lambda u: dict(url=u, content_type=ct, body=html.encode())


def test_picks_latest_dated_pdf_and_ignores_other_hosts_and_irrelevant_links():
    r = discover.resolve("https://www.axis.bank.in/fd", ALLOWED, "callable", fetch=mk(PAGE))
    assert r["status"] == "found" and r["url"].endswith("12-november-2026.pdf")
    assert all("evil.example" not in c["url"] for c in r["candidates"])


def test_two_equal_undated_pdfs_are_ambiguous_not_guessed():
    html = '<a href="/a/bulk-rates-one.pdf">Bulk rates</a><a href="/b/bulk-rates-two.pdf">Bulk rates</a>'
    r = discover.resolve("https://www.axis.bank.in/fd", ALLOWED, "", fetch=mk(html))
    assert r["status"] == "ambiguous" and r["url"] is None and len(r["candidates"]) == 2


def test_callable_vs_noncallable_steering():
    html = '<a href="/callable-bulk-fd-rates.pdf">Callable bulk FD</a><a href="/non-callable-bulk-fd-rates.pdf">Non-callable bulk FD</a>'
    assert discover.resolve("https://www.rbl.bank.in/x", ALLOWED, "callable", fetch=mk(html))["url"].endswith("/callable-bulk-fd-rates.pdf")
    assert discover.resolve("https://www.rbl.bank.in/x", ALLOWED, "noncallable", fetch=mk(html))["url"].endswith("/non-callable-bulk-fd-rates.pdf")


def test_page_without_rate_pdf_reports_none():
    assert discover.resolve("https://www.axis.bank.in/fd", ALLOWED, fetch=mk('<a href="/about">About</a>'))["status"] == "none"


@pytest.mark.parametrize(
    "url",
    ["http://www.axis.bank.in/x", "https://evil.example/x", "https://user:pw@www.axis.bank.in/x", "https://axis.bank.in.evil.example/x", "file:///etc/passwd"],
)
def test_unsafe_addresses_are_refused(url):
    with pytest.raises(discover.FetchRefused):
        discover.check_url(url, ALLOWED)


def test_private_addresses_are_refused(monkeypatch):
    monkeypatch.setattr(discover.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("169.254.169.254", 0))])
    with pytest.raises(discover.FetchRefused):
        discover.check_url("https://www.axis.bank.in/x", ALLOWED)
    monkeypatch.setattr(discover.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("127.0.0.1", 0))])
    with pytest.raises(discover.FetchRefused):
        discover.check_url("https://www.axis.bank.in/x", ALLOWED)


def test_file_date_formats():
    assert discover.file_date("rates-12-november-2026.pdf") == "2026-11-12"
    assert discover.file_date("fd-plus-01-november-26.pdf") == "2026-11-01"
    assert discover.file_date("2026110709362284544.pdf") == "2026-11-07"
    assert discover.file_date("callable-bulk-fd-rates.pdf") is None


def test_refusal_message_when_site_blocks_us():
    def blocked(u):
        raise discover.FetchRefused("the site refused automated access (HTTP 403)")

    r = discover.resolve("https://www.axis.bank.in/fd", ALLOWED, fetch=blocked)
    assert r["status"] == "refused" and "403" in r["reason"]


def test_registry_has_all_banks_and_new_ones_start_disabled():
    names = {b["name"] for b in __import__("src.tools.banks", fromlist=["x"]).banks()}
    assert len(names) == 17 and {"Axis", "Canara", "HSBC", "PNB Housing Finance", "Punjab & Sind", "Bank of Baroda"} <= names
    allsrc = {s.id: s for s in src.load_sources(include_disabled=True)}
    active = {s.id for s in src.load_sources()}
    assert "axis_callable" in allsrc and "rbl_callable" in active
    assert "pnbhousing_fd" in allsrc and "pnbhousing_fd" not in active  # separate institution: registered, never collected
    assert all(s.status == "proxy" for s in allsrc.values() if s.bank == "HSBC")  # personal page is never presented as corporate
