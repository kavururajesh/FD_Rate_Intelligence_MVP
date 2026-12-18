"""ICICI, RBL and IDFC FIRST scrapers on the real bank documents of 13/14-Nov-2026 (tests/fixtures/scrapers). Values below were checked
cell by cell against the bank pages with an independent parser before they were written here."""

from pathlib import Path

import pandas as pd
import pytest

from src.domain.parsing import parse_tenor as generic_tenor
from src.scrapers import adapter
from src.scrapers.banks import icici, idfc, rbl
from src.scrapers.common import pdf_grid

FIX = Path(__file__).parent / "fixtures" / "scrapers"


# ---------------------------------------------------------------- ICICI: side-by-side table, tenor in the MIDDLE column
def _icici(name):
    tables, _ = icici.tables_from_html((FIX / name).read_text(encoding="utf-8"))
    rows, _ = icici.table_rows(tables)
    return pd.DataFrame(icici.to_rows("5 - < 5.10 Cr.", "callable", rows, "2026-11-13", "x"))


def test_icici_columns_follow_their_headers_not_their_position():
    df = _icici("icici_table_5_to_5.10cr_2026-11-13.html")

    def one(t, p, c):
        return df[(df.tenor_label == t) & (df["product"] == p) & (df.citizen == c)].rate_pct.tolist()

    assert one("151 to 184 Days", "callable", "general") == [4.00]  # WITH premature withdrawal = left of the tenor
    assert one("151 to 184 Days", "noncallable", "general") == [6.00]  # WITHOUT = right of the tenor
    assert one("5 Years 1 Day to 10 Years", "callable", "senior") == [7.10]
    assert one("5 Years 1 Day to 10 Years", "noncallable", "general") == [6.95]  # the last row has a non-callable rate too
    assert len(df) == 60 and set(df.groupby("tenor_label").size()) == {4}


def test_icici_single_product_tab_below_3_cr():
    tables, _ = icici.tables_from_html((FIX / "icici_table_below_3cr_2026-11-13.html").read_text(encoding="utf-8"))
    rows, _ = icici.table_rows(tables)
    df = pd.DataFrame(icici.to_rows("Less than ₹3 Cr.", "callable", rows, "", "x"))
    assert set(df["product"]) == {"callable"} and len(df) == 20
    assert df[(df.tenor_label == "7 to 45 Days") & (df.citizen == "general")].rate_pct.tolist() == [2.75]


def test_icici_text_fallback_reads_side_by_side_and_refuses_what_does_not_add_up():
    text = (
        "Less than ₹3 Cr.\n3 - < 5 Cr.\nWith premature withdrawal facility\nTenure\nWithout premature withdrawal facility\n"
        "General citizen\nSenior citizen\nGeneral citizen\nSenior citizen\n"
        "6.25%\n6.25%\n151 to 184 Days\n6.75%\n6.75%\n6.25%\n6.25%\n185 to 270 Days\n6.8%\nHIGHEST\n6.8%\nFD with premature withdrawal option"
    )
    rows, _ = icici.region_rows(text)
    assert rows[0] == ("151 to 184 Days", {"callable_general": 6.25, "callable_senior": 6.25, "noncallable_general": 6.75, "noncallable_senior": 6.75})
    assert rows[1][1]["noncallable_general"] == 6.8
    broken = text.replace("6.8%\nHIGHEST\n6.8%\n", "6.8%\n")  # one rate missing -> refuse, never shift
    assert icici.region_rows(broken)[0] == []


# ---------------------------------------------------------------- RBL
@pytest.mark.parametrize("fname, prod", [("rbl_callable_2026-11-13.pdf", "callable"), ("rbl_noncallable_2026-11-13.pdf", "noncallable")])
def test_rbl_pdf_full_grid(fname, prod):
    rows, cover, p, eff = rbl.read_pdf((FIX / fname).read_bytes(), fname)
    assert p == [prod] and eff == "2026-11-13" and len(rows) == 23 * 17 and not any("NOT SAVED" in c for c in cover)
    df = pd.DataFrame(rows)

    def pick(amt, day):
        return df[(df.amount_min_cr <= amt) & (amt < df.amount_max_cr) & (df.tenor_min_days <= day) & (day <= df.tenor_max_days)].rate_pct.tolist()

    if prod == "callable":
        assert pick(5.60, 30) == [4.90] and pick(5.65, 30) == [3.50] and pick(5.75, 30) == [3.50] and pick(5.76, 30) == [4.90]  # trap slab edges
        assert pick(3.50, 400) == [7.35] and pick(200, 100) == [7.10] and pick(500, 1900) == [6.90]
    else:
        assert pick(5.65, 30) == [4.95] and pick(10, 400) == [7.50]
    assert df.groupby("amount_band").size().nunique() == 1


# ---------------------------------------------------------------- IDFC FIRST
def test_idfc_four_tables_by_product():
    rows, cover, eff = idfc.read_pdf((FIX / "idfc_3cr_and_above_2026-04-30.pdf").read_bytes(), "x")
    df = pd.DataFrame(rows)
    assert eff == "2026-04-30" and len(df) == 468 and not any("NOT SAVED" in c for c in cover)
    assert df.groupby("product").size().to_dict() == {"callable": 234, "noncallable": 234}

    def pick(prod, amt, day):
        return df[
            (df["product"] == prod) & (df.amount_min_cr <= amt) & (amt < df.amount_max_cr) & (df.tenor_min_days <= day) & (day <= df.tenor_max_days)
        ].rate_pct.tolist()

    assert pick("noncallable", 10, 380) == [7.45] and pick("callable", 10, 380) == [6.85]
    assert pick("callable", 27.6, 100) == [4.75] and pick("callable", 27.8, 100) == [6.50]  # the 27.50-27.75 Cr slab
    assert pick("noncallable", 27.50, 100) == [6.90] and pick("noncallable", 1000, 3000) == [7.00]
    assert pick("callable", 5, 1095) == [6.50] and pick("callable", 5, 1096) == [6.50]  # '3 years - 5 years' starts on day 1096


# ---------------------------------------------------------------- shared rules
@pytest.mark.parametrize(
    "label, lo, hi",
    [
        ("Rs.3 Cr to Rs. 3.50 Cr", 3, 3.5 + 1e-6),
        ("Above Rs.3.50 Cr to Rs. 4 Cr", 3.5 + 1e-6, 4 + 1e-6),
        ("Above Rs. 225 Cr", 225 + 1e-6, 1e9),
        ("FD Rates** (Rs. 3 crore – 5 crore)", 3, 5 + 1e-6),
        ("FD Rates** (> Rs. 27.50 crs. <= 27.75 crs.)", 27.5 + 1e-6, 27.75 + 1e-6),
        ("FD Rates** (> Rs. 750 crs)", 750 + 1e-6, 1e9),
    ],
)
def test_pdf_slab_edges(label, lo, hi):
    b = pdf_grid.parse_band(label)
    assert b["amount_min_cr"] == pytest.approx(lo, abs=1e-12) and b["amount_max_cr"] == pytest.approx(hi, abs=1e-12)


@pytest.mark.parametrize(
    "label, days",
    [
        ("36 M 1D to less than 60 M", (1096, 1824)),
        ("546 days to 24 months", (546, 730)),
        ("500 days", (500, 500)),
        ("5 Year 1 Day - 8 Years", (1826, 2920)),
        ("15 days to 22days", (15, 22)),
    ],
)
def test_pdf_tenors(label, days):
    assert pdf_grid.parse_tenor(label) == days


def test_generic_reader_honours_less_than():
    assert generic_tenor("36 M 1D to less than 60 M") == (1096, 1824)
    assert generic_tenor("211 days to less than 1 year") == (211, 364)


def test_new_scrapers_are_wired_into_the_live_config():
    from src.config import settings as S
    from src.tools.sources import load_sources

    by = {s.id: s for s in load_sources(S.BANKS_FILE)}
    assert {"rbl", "idfc"} <= set(adapter.NAMES)
    assert by["rbl_callable"].scraper == "rbl" and by["idfc_noncallable"].scraper == "idfc"
    assert by["idfc_callable"].status == "current" and by["idfc_callable"].discover_from == idfc.RATE_PAGE  # newest sheet found on the rate page


# ---------------------------------------------------------------- ICICI: official Corporate FD page (business banking), read live on 01-Dec-2026
CORP_BELOW_3 = """<table><tr><th>Tenure</th><th>Callable FD</th></tr><tr><td>7 to 45 Days</td><td>2.75%</td></tr>
<tr><td>46 to 90 Days</td><td>4%</td></tr><tr><td>3 Years 1 Day to 5 Years</td><td>6.6%<br>HIGHEST</td></tr>
<tr><td>5Y (Tax Saver FD)</td><td>6.6%<br>HIGHEST</td></tr></table>
<table><tr><th>Original Tenure of Deposit</th><th colspan="2">Penal Rates*</th></tr><tr><td>Less than 1 year</td><td>0.50%</td><td>0.50%</td></tr></table>"""
CORP_5_10_TO_24_90 = """<table><tr><th>Callable FD</th><th>Tenure</th><th>Non Callable FD</th></tr>
<tr><td>4.5%</td><td>61 to 90 Days</td><td>5%</td></tr><tr><td>5.25%</td><td>91 to 150 Days</td><td>6%</td></tr>
<tr><td>6.7%<br>HIGHEST</td><td>5 Years 1 Day to 10 Years</td><td>6.95%<br>HIGHEST</td></tr></table>"""
CORP = "https://www.icici.bank.in/business-banking/fixed-deposit/fd-interest-rates"


def _corp(html, band):
    tables, _ = icici.tables_from_html(html)
    rows, _ = icici.table_rows(tables)
    return pd.DataFrame(icici.to_rows(band, "callable", rows, "2026-12-01", CORP))


def test_icici_corporate_page_is_the_configured_source():
    from src.config import settings as S
    from src.tools.sources import load_sources

    urls = {s.url for s in load_sources(S.BANKS_FILE) if s.scraper == "icici"}
    assert urls == {icici.URL} == {CORP}  # the scraper reads exactly the page the config names


def test_icici_corporate_callable_and_noncallable_columns():
    df = _corp(CORP_5_10_TO_24_90, "5.10 - < 24.90 Cr.")

    def one(t, p):
        return df[(df.tenor_label == t) & (df["product"] == p)].rate_pct.tolist()

    assert one("61 to 90 Days", "callable") == [4.5] and one("61 to 90 Days", "noncallable") == [5.0]
    assert one("91 to 150 Days", "noncallable") == [6.0] and one("5 Years 1 Day to 10 Years", "callable") == [6.7]
    assert set(df.citizen) == {"general"} and len(df) == 6  # corporate rates: no senior column
    assert (df.amount_min_cr == 5.10).all() and (df.amount_max_cr == 24.90).all()


def test_icici_corporate_below_3_cr_skips_penalty_table_and_tax_saver():
    df = _corp(CORP_BELOW_3, "Less than ₹3 Cr.")
    assert set(df["product"]) == {"callable"} and len(df) == 3  # tax saver (individuals only) and penal rates are not read
    assert df[df.tenor_label == "46 to 90 Days"].rate_pct.tolist() == [4.0]
    assert not df.tenor_label.str.contains("Tax Saver").any()


def test_rbl_combined_nonfinancial_pdf_splits_callable_and_noncallable():
    """Official PDF of 01-Dec-2026 (www.rbl.bank.in/interest-rates, 'For Non-Financial Customers'): one grid, callable | non-callable."""
    rows, cover, prods, eff = rbl.read_pdf((FIX / "rbl_nonfinancial_2026-12-01.pdf").read_bytes(), "x")
    df = pd.DataFrame(rows)
    assert prods == ["callable", "noncallable"] and eff == "2026-12-01" and not any("NOT SAVED" in c for c in cover)
    assert df.groupby("product").size().to_dict() == {"callable": 230, "noncallable": 230}

    def one(p, t, lo):
        return df[(df["product"] == p) & (df.tenor_label == t) & (df.amount_min_cr.round(4) == lo)].rate_pct.tolist()

    assert one("callable", "76 days to 90 days", 10.0) == [6.35] and one("noncallable", "76 days to 90 days", 10.0) == [6.5]
    assert one("callable", "365 - 452 days", 3.0) == [7.35] and one("noncallable", "91 days to 120 days", 500.0) == [6.9]
    assert set(df.amount_band) >= {"₹3 Cr to ₹10 Cr", "Above ₹500Cr"} and not df.amount_band.str.startswith("+").any()


def test_rbl_scraper_reads_the_configured_pdf():
    from src.config import settings as S
    from src.tools.sources import load_sources

    assert {s.url for s in load_sources(S.BANKS_FILE) if s.scraper == "rbl"} == {rbl.COMBINED_URL}


def test_idfc_sheet_of_02_dec_2026_uses_the_non_financial_tables():
    """Official sheet wef 02-Dec-2026: 12 tables (Individual / Non Financial / Financial customers); corporates = Non Financial (V-VIII)."""
    rows, cover, eff = idfc.read_pdf((FIX / "idfc_rates_2026-12-02.pdf").read_bytes(), "x")
    df = pd.DataFrame(rows)
    assert eff == "2026-12-02" and not any("NOT SAVED" in c for c in cover) and "Non Financial" in cover[0]
    assert df.groupby("product").size().to_dict() == {"callable": 119, "noncallable": 119}

    def at(p, lo, t):
        return df[(df["product"] == p) & (df.amount_min_cr.round(4) == lo) & (df.tenor_label.str.replace("–", "-") == t)].rate_pct.tolist()

    assert at("callable", 3.0, "61 - 91 days") == [6.70] and at("noncallable", 3.0, "61 - 91 days") == [6.95]
    assert at("callable", 400.0, "8 Year 1 day - 10 Years") == [6.65] and at("noncallable", 27.5, "61 - 91 days") == [6.95]
    assert not df.amount_band.str.contains("crore:|amounts above", regex=True).any()  # slab = the bracketed text, never the title


def test_idfc_finds_the_current_sheet_on_the_rate_page():
    html = (
        '<a href="/content/dam/idfcfirstbank/interest-rate/Interest-rates-on-deposits-Rs-3-crs-and-above-wef-30042026.pdf">old</a>'
        '<a href="/content/dam/idfcfirstbank/interest-rate/Interest-rates-on-deposits-Rs-3-crs-and-above-wef-02-12-2026.pdf">new</a>'
        '<a href="/content/dam/idfcfirstbank/interest-rate/Interest-Rates-on-FCNR-Deposits-wef-1st-October-2026.pdf">fcnr</a>'
    )
    assert idfc.current_sheet_url(html) == idfc.URL  # newest 'wef' date wins; other products ignored
    assert idfc.current_sheet_url("<p>no links</p>") == ""


def test_sber_reads_only_the_fixed_deposit_rates_table_of_the_tariffs_page():
    """The business's Sources sheet: the tariffs page is the 'full Sber matrix'. Only its 'Fixed Deposit Rates' table is read -
    a bigger table elsewhere on the page must never be picked instead."""
    from src.config import settings as S
    from src.domain import market as M
    from src.scrapers.adapter import to_canonical
    from src.scrapers.banks import sber
    from src.tools.sources import load_sources

    src = next(s for s in load_sources(S.BANKS_FILE) if s.id == "sber_corporate")
    assert sber.URL == src.url == "https://sber.bank.in/bank-services/fixed-deposit-for-corporate-clients"  # the page with the two corporate slabs
    html = (FIX / "sber_tariffs_2026-10-21.html").read_text(encoding="utf-8")
    tables, _ = sber.tables_from_html(html)
    assert len(sber.tables_to_card(tables)[0]) == 8  # without the section rule the bigger, unrelated table would win
    bands, body = sber.section_card_from_html(html)
    assert len(bands) == 6 and bands[0] == "Less than INR 3 crore" and len(body) == 10
    df = to_canonical(pd.DataFrame(sber.to_rows((bands, body), "2026-10-21", src.url)), src, "sber")
    assert len(df) == 60
    r = M.scenarios(df, [11.5, 175], [90, 365], S.DEFAULT_STATUSES, "callable")["rows"]
    at = {(x.amount, x.tenor_days): x.rate for x in r[r.bank == "Sberbank"].itertuples()}
    assert at[(11.5, 365)] == 7.0 and at[(175, 90)] == 8.5  # as published: 10-25 Cr 1 year 7.00%; 100 Cr+ 31-90 days 8.50%
    full = M.scenarios(df, None, S.MARKET_TENORS, S.DEFAULT_STATUSES, "callable")["rows"]
    assert int((full.match_quality == "Conflicting overlap").sum()) == 0
