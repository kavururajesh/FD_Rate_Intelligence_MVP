"""SBI bulk-deposit scraper: amount bands (25 / 60 / 100 Cr boundaries), PDF discovery from the page, per-band effective dates,
commented-out old tables ignored, PDF row parsing. Texts below are copied from the SBI page and PDFs of 14-Nov-2026."""

import pandas as pd
import pytest

from src.scrapers.banks import sbi

PDF_25_60 = """Interest Rate on Domestic Bulk Term Deposits of above ₹25Cr to ₹60Cr w.e.f. 14.11.2026
Callable Deposits Non-Callable Deposits
General Public Tenors General Public
5.40 5.40 7 days to 14 days NA NA
5.75 5.75 15 days to 30 days NA NA
6.00 6.00 31 days to 45 days NA NA
6.25 6.15 46 days to 90 days 6.30 6.30
6.70 6.60 91 days to 120 days 6.80 6.80
6.70 6.60 121 days to 179 days 6.80 6.80
6.75 6.65 180 days to 210 days 6.85 6.85
6.70 6.60 211 days to less than 300 days 6.85 6.85
6.70 6.60 300 days to less than 1 year 6.85 6.85
6.85 6.75 1 year to 15 months 7.00 7.00
6.25 6.25 Above 15 months to less than 18 months 6.25 6.25
6.25 6.25 18 months to less than 21 months 6.25 6.25
6.25 6.25 21 months to less than 2 years 6.25 6.25
6.15 6.15 2 years to less than 3 years 6.15 6.15
6.00 6.00 3 years to less than 5 years 6.00 6.00
6.00 6.00 5 years and up to 10 years 6.00 6.00
Premature penalty for Bulk Term Deposits for all tenors will be 1%."""
PDF_100 = PDF_25_60.replace("above ₹25Cr to ₹60Cr", "above ₹100Cr").replace(
    "6.85 6.75 1 year to 15 months 7.00 7.00", "7.60 7.01 1 year to 15 months 7.65 7.65"
)

PAGE = """<html><body>
<ul><li><a href="#menu_0"><span>Interest Rates on Domestic Bulk Term Deposits Rs. 3 Crores to 25 Crores</span></a></li>
    <li><a href="#menu_1"><span>Above 25 Cr to 60 Cr</span></a></li><li><a href="#menu_3"><span>Above 100 Cr</span></a></li></ul>
<h3>Interest Rates on Domestic Bulk Term Deposits Rs. 3 Crores to 25 Crores w.e.f 19.10.2026</h3>
<table><thead>
<tr><th colspan="2">Callable Deposits</th><th></th><th colspan="2">Non-callable Deposits</th></tr>
<tr><th>Public</th><th>Senior Citizen</th><th>Tenors</th><th>Public</th><th>Senior Citizen</th></tr>
<tr><td>4.25</td><td>4.75</td><td>7 days to 14 days</td><td colspan="2" rowspan="2"> </td></tr>
<tr><td>4.75</td><td>5.25</td><td>15 days to 45 days</td></tr>
<tr><td>4.85</td><td>5.35</td><td>46 days to 179 days</td><td>4.95</td><td>5.45</td></tr>
</thead></table>
<h3>Interest Rate on Domestic Bulk Term Deposits of above ₹25Cr to ₹60Cr w.e.f. 14.11.2026</h3>
<ul><li><a href="/documents/1/Rates+for+Abv25Cr+to+Rs+60+Cr.pdf/abc?t=1">Please click here to view the interest rates</a></li></ul>
<!-- <table><tr><td>Callable</td><td>Tenors</td></tr><tr><td>6.05</td><td>5.95</td><td>46 days to 90 days</td><td>6.15</td><td>6.15</td></tr></table> -->
<h3>Interest Rate on Domestic Bulk Term Deposits of above ₹100Cr w.e.f. 14.11.2026</h3>
<ul><li><a href="/documents/1/Rates+for+Abv100Cr.pdf/def?t=2">Please click here to view the interest rates</a></li></ul>
<h3>Related links</h3><a href="/documents/9/Service-charges_in_english.pdf">Service charges</a>
</body></html>"""


@pytest.mark.parametrize(
    "title, lo, hi, label",
    [
        ("Interest Rates on Domestic Bulk Term Deposits Rs. 3 Crores to 25 Crores w.e.f 19.10.2026", 3, 25 + sbi.EPS_CR, "₹3Cr to ₹25Cr"),
        ("Interest Rate on Domestic Bulk Term Deposits of above ₹25Cr to ₹60Cr w.e.f. 14.11.2026", 25 + sbi.EPS_CR, 60 + sbi.EPS_CR, "Above ₹25Cr to ₹60Cr"),
        ("Interest Rate on Domestic Bulk Term Deposits of above ₹100Cr w.e.f. 14.11.2026", 100 + sbi.EPS_CR, sbi.BIG, "Above ₹100Cr"),
        ("Deposits of above ₹100Cr to below ₹400Cr", 100 + sbi.EPS_CR, 400, "Above ₹100Cr to below ₹400Cr"),
        ("Deposits of ₹400Cr and above", 400, sbi.BIG, "₹400Cr and above"),
    ],
)
def test_amount_bands_follow_the_bank_wording(title, lo, hi, label):
    b = sbi.parse_band(title)
    assert b["amount_min_cr"] == pytest.approx(lo, abs=1e-12) and b["amount_max_cr"] == pytest.approx(hi, abs=1e-12) and b["label"] == label


def test_boundary_amounts_fall_in_the_band_sbi_publishes():
    bands = [sbi.parse_band(t) for t in ("Rs. 3 Crores to 25 Crores", "above ₹25Cr to ₹60Cr", "above ₹60Cr to ₹100Cr", "above ₹100Cr")]

    def pick(x):
        return next(b["label"] for b in bands if b["amount_min_cr"] <= x < b["amount_max_cr"])

    assert pick(25) == "₹3Cr to ₹25Cr" and pick(25.01) == "Above ₹25Cr to ₹60Cr"
    assert pick(60) == "Above ₹25Cr to ₹60Cr" and pick(100) == "Above ₹60Cr to ₹100Cr" and pick(100.01) == "Above ₹100Cr"
    for a, b in zip(bands, bands[1:]):
        assert round(a["amount_max_cr"], 6) == round(b["amount_min_cr"], 6)  # no gap, no overlap (also after the app's rounding)


def test_page_sections_find_every_band_its_pdf_and_its_own_date():
    secs = sbi.page_sections(PAGE, "https://sbi.bank.in/web/x")
    assert [s["band"]["label"] for s in secs] == ["₹3Cr to ₹25Cr", "Above ₹25Cr to ₹60Cr", "Above ₹100Cr"]
    assert [s["effective"] for s in secs] == ["2026-10-19", "2026-11-14", "2026-11-14"]  # not the newest date of the whole page
    assert secs[0]["pdf_urls"] == [] and len(sbi.html_rows(secs[0]["tables"])) == 3
    assert secs[1]["pdf_urls"] == ["https://sbi.bank.in/documents/1/Rates+for+Abv25Cr+to+Rs+60+Cr.pdf/abc?t=1"]
    assert secs[2]["pdf_urls"] == ["https://sbi.bank.in/documents/1/Rates+for+Abv100Cr.pdf/def?t=2"]  # footer PDF not attached
    assert secs[1]["tables"] == []  # commented-out old table ignored


def test_collect_reads_table_and_pdfs(monkeypatch):
    texts = {"Abv25Cr": PDF_25_60, "Abv100Cr": PDF_100}
    monkeypatch.setattr(sbi, "pdf_to_text", lambda data: texts[data.decode()])

    def get(url):
        return b"Abv25Cr" if "Abv25Cr" in url else b"Abv100Cr"

    blocks, secs = sbi.collect(PAGE, get, "https://sbi.bank.in/web/x")
    assert [(b["band"]["label"], b["kind"], len(b["rows"]), b["effective"]) for b in blocks] == [
        ("₹3Cr to ₹25Cr", "html", 3, "2026-10-19"),
        ("Above ₹25Cr to ₹60Cr", "pdf", 16, "2026-11-14"),
        ("Above ₹100Cr", "pdf", 16, "2026-11-14"),
    ]
    rows = pd.DataFrame([r for b in blocks for r in sbi.to_rows(b["band"], b["rows"], b["kind"], b["effective"], b["source"])])

    def one(band, tenor, prod, who):
        return rows[(rows.amount_band == band) & (rows.tenor_label == tenor) & (rows["product"] == prod) & (rows.customer == who)].rate_pct.tolist()

    assert one("Above ₹25Cr to ₹60Cr", "46 days to 90 days", "callable", "public") == [6.25]  # PDF value, not the stale 6.05
    assert one("Above ₹100Cr", "1 year to 15 months", "callable", "public") == [7.60]
    assert one("Above ₹100Cr", "1 year to 15 months", "noncallable", "fi") == [7.65]
    assert one("Above ₹25Cr to ₹60Cr", "7 days to 14 days", "noncallable", "public") == []  # NA = not offered
    assert all(not sbi.checks(b["rows"]) for b in blocks)  # tenors join up, rates sane


def test_pdf_rows_and_tenor_days():
    rows = sbi.pdf_rows(PDF_25_60)
    assert len(rows) == 16 and rows[3] == ("46 days to 90 days", [6.25, 6.15, 6.30, 6.30])
    days = [sbi.parse_tenor(t) for t, _ in rows]
    assert days[7] == (211, 299) and days[9] == (365, 450) and days[10] == (451, 539) and days[-1] == (1825, 3650)


def test_checks_flag_gaps_and_odd_rates():
    probs = sbi.checks([("7 days to 14 days", [5.0, None, None, None]), ("20 days to 45 days", [55.0, None, None, None])])
    assert any("gap" in p for p in probs) and any("suspicious" in p for p in probs)


def test_pdf_title_wins_over_a_wrong_page_heading(monkeypatch):
    monkeypatch.setattr(sbi, "pdf_to_text", lambda data: PDF_100)
    b = sbi.block_from_pdf(b"x", "u", heading="Interest Rate on Domestic Bulk Term Deposits of above ₹60Cr to ₹100Cr w.e.f. 14.11.2026")
    assert b["band"]["label"] == "Above ₹100Cr" and any("PDF is used" in n for n in b["notes"])


# ---------------------------------------------------------------- page of 28-Dec-2026: bands as tabs, all PDFs under one heading, scanned PDFs
TAB_PAGE = """<html><body>
<h3>Interest Rates on Domestic Bulk Term Deposits Rs. 3 Crores to 25 Crores w.e.f 19.10.2026</h3>
<table><thead>
<tr><th colspan="2">Callable Deposits</th><th></th><th colspan="2">Non-callable Deposits</th></tr>
<tr><th>Public</th><th>Senior Citizen</th><th>Tenors</th><th>Public</th><th>Senior Citizen</th></tr>
<tr><td>4.25</td><td>4.75</td><td>7 days to 14 days</td><td colspan="2" rowspan="2"> </td></tr>
<tr><td>4.75</td><td>5.25</td><td>15 days to 45 days</td></tr>
<tr><td>4.85</td><td>5.35</td><td>46 days to 179 days</td><td>4.95</td><td>5.45</td></tr>
</thead></table>
<ul><li><a class="nav-link" href="/documents/1/Rates+for+Abv25CrTo60Cr+w.e.f.+14.11.26+Bank+Web+Site.pdf/a?t=1">Please click here to view the interest rates</a></li>
    <li><a class="nav-link" href="/documents/1/Rates+for+Abv100CrToBelow300Cr+w.e.f.+14.11.26+Bank+Web+Site.pdf/b?t=2">Please click here to view the interest rates</a></li>
    <li><a class="nav-link" href="/documents/1/Rates+for+400Cr%26Abv+w.e.f.+14.11.26+Bank+Web+Site.pdf/c?t=3">Please click here to view the interest rates</a></li></ul>
<p>Green deposit <a href="/documents/1/Green-Rupee-circular.pdf">details</a></p>
</body></html>"""


def _ocr(title):
    return PDF_25_60.replace("Interest Rate on Domestic Bulk Term Deposits of above ₹25Cr to ₹60Cr", title)


def test_ocr_words_are_spaced_again():
    assert sbi.respace("211daystolessthan300days") == "211 days to less than 300 days"
    assert sbi.respace("5yearsandupto10years") == "5 years and up to 10 years"
    assert sbi.respace("Above15monthstolessthan18months") == "Above 15 months to less than 18 months"
    title = sbi.respace("InterestRateonDomesticBulkTermDepositsofabove25Crto60Crw.e.f.14.11.2026")
    assert sbi.title_line(title) and sbi.parse_band(title)["label"] == "Above ₹25Cr to ₹60Cr" and sbi.find_effective(title) == "2026-11-14"


@pytest.mark.parametrize(
    "name, label",
    [
        ("Rates+for+Abv25CrTo60Cr+w.e.f.+28.12.26+Bank+Web+Site.pdf", "Above ₹25Cr to ₹60Cr"),
        ("Rates+for+Abv100CrToBelow300Cr+w.e.f.+28.12.26+Bank+Web+Site.pdf", "Above ₹100Cr to below ₹300Cr"),
        ("Rates+for+300CrToBelow400Cr+w.e.f.+28.12.26+Bank+Web+Site.pdf", "₹300Cr to below ₹400Cr"),
        ("Rates+for+400Cr%26Abv+w.e.f.+28.12.26+Bank+Web+Site.pdf", "₹400Cr and above"),
        ("Rates+for+Abv25Cr+to+Rs+60+Cr.pdf", "Above ₹25Cr to ₹60Cr"),
    ],
)
def test_band_is_read_from_the_pdf_file_name(name, label):
    assert sbi.band_from_link(f"https://sbi.bank.in/documents/1/{name}/uuid?t=1")["label"] == label


def test_band_from_file_name_is_none_for_other_pdfs():
    assert sbi.band_from_link("https://sbi.bank.in/documents/9/Green-Rupee-circular.pdf") is None


def test_tabbed_page_reads_the_table_and_every_scanned_pdf(monkeypatch):
    titles = {
        "a": "Interest Rate on Domestic Bulk Term Deposits of above ₹25Cr to ₹60Cr",
        "b": "Interest Rate on Domestic Bulk Term Deposits of above ₹100Cr to below ₹300Cr",
        "c": "Interest Rate on Domestic Bulk Term Deposits of ₹400Cr and above",
    }
    got = []
    monkeypatch.setattr(sbi, "pdf_to_text", lambda data: "")  # scanned: no text layer
    monkeypatch.setattr(sbi, "ocr_text", lambda data: (_ocr(titles[data.decode()]), 0.95))

    def get(url):
        got.append(url)
        return url.split("/")[-1].split("?")[0].encode()

    blocks, _ = sbi.collect(TAB_PAGE, get, "https://sbi.bank.in/web/x")
    assert [(b["band"]["label"], b["kind"], len(b["rows"])) for b in blocks] == [
        ("₹3Cr to ₹25Cr", "html", 3),
        ("Above ₹25Cr to ₹60Cr", "pdf", 16),
        ("Above ₹100Cr to below ₹300Cr", "pdf", 16),
        ("₹400Cr and above", "pdf", 16),
    ]
    assert not any("Green" in u for u in got)  # a PDF without a band is not a rate sheet: never downloaded
    assert all(any("OCR" in n for n in b["notes"]) for b in blocks[1:])


def test_uncertain_ocr_is_never_used(monkeypatch):
    monkeypatch.setattr(sbi, "pdf_to_text", lambda data: "")
    monkeypatch.setattr(sbi, "ocr_text", lambda data: (PDF_25_60, 0.5))
    b = sbi.block_from_pdf(b"x", "u", link_band=sbi.parse_band("above 25 Cr to 60 Cr"))
    assert b["rows"] == [] and any("NOT used" in n for n in b["notes"])


def test_ocr_rows_that_fail_the_checks_are_never_used(monkeypatch):
    bad = PDF_25_60.replace("6.25 6.15 46 days to 90 days", "62.5 6.15 46 days to 90 days")  # a dropped decimal point
    monkeypatch.setattr(sbi, "pdf_to_text", lambda data: "")
    monkeypatch.setattr(sbi, "ocr_text", lambda data: (bad, 0.99))
    assert sbi.block_from_pdf(b"x", "u")["rows"] == []


def test_title_and_file_name_must_agree(monkeypatch):
    monkeypatch.setattr(sbi, "pdf_to_text", lambda data: PDF_25_60)
    b = sbi.block_from_pdf(b"x", "u", link_band=sbi.parse_band("above 60 Cr to 100 Cr"))
    assert b["rows"] == [] and any("file name" in n for n in b["notes"])


def test_scanned_pdf_without_an_ocr_engine_is_reported(monkeypatch):
    monkeypatch.setattr(sbi, "pdf_to_text", lambda data: "")
    monkeypatch.setattr(sbi, "ocr_text", lambda data: ("", 0.0))
    b = sbi.block_from_pdf(b"x", "u", link_band=sbi.parse_band("above 25 Cr to 60 Cr"))
    assert b["rows"] == [] and any("rapidocr" in n for n in b["notes"])


def test_sbi_saves_nothing_when_one_band_cannot_be_read(monkeypatch, tmp_path):
    monkeypatch.setattr(sbi, "pdf_to_text", lambda data: "")
    monkeypatch.setattr(sbi, "ocr_text", lambda data: ((_ocr("Interest Rate on Domestic Bulk Term Deposits of above ₹25Cr to ₹60Cr"), 0.95) if data == b"a" else ("", 0.0)))
    html = tmp_path / "page.html"
    html.write_text(TAB_PAGE, encoding="utf-8")
    monkeypatch.setattr(sbi, "run_browser", lambda *a: sbi.collect(TAB_PAGE, lambda u: u.split("/")[-1].split("?")[0][:1].encode() if "Abv25" in u else b"z", "https://sbi.bank.in/web/x") + (TAB_PAGE, None))
    with pytest.raises(SystemExit) as e:
        sbi.main(["--out-dir", str(tmp_path)])
    assert "not every amount band" in str(e.value) and not list(tmp_path.glob("*.xlsx"))
