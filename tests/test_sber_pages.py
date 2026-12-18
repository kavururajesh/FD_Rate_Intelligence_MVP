"""Sberbank's corporate FD page (two amount categories) is read by the same reader as the tariffs page.
The HTML below is modelled on the page as photographed on 3 Dec 2026; the real HTML must still be confirmed with src/tools/diagnose_sber.py."""

from src.scrapers import adapter
from src.scrapers.banks import sber as S
from src.tools import diagnose_sber as D

ROWS = [
    ("07 - 14 Days", "0.25%", "3.75%"), ("15 - 30 Days", "0.50%", "4.75%"), ("31 - 90 Days", "0.75%", "6.00%"),
    ("91 - 180 Days", "5.00%", "6.00%"), ("181 - 240 Days", "1.25%", "6.00%"), ("241 Days to less than 1 Year", "1.25%", "4.50%"),
    ("1 Year to less than 2 Years", "2.70%", "4.00%"), ("2 Years to less than 3 Years", "2.75%", "4.00%"),
    ("3 Years to less than 5 Years", "2.75%", "4.00%"), ("5 Years to less than 10 Years", "2.75%", "4.00%"),
]


def page(rows=ROWS):
    body = "".join(f"<tr><td>{t}</td><td>{a}</td><td>{b}</td></tr>" for t, a, b in rows)
    return (
        "<html><body><h2>Deposit rates</h2><table><tr><th>Tenor</th><th>Less than INR 3 crore</th><th>INR 3 crore and above</th></tr>"
        + body + "</table><p>Acceptance of bulk deposits of more than INR 250 million will be at sole discretion of the bank.</p></body></html>"
    )


def read(html):
    tables, text = S.tables_from_html(html)
    return S.tables_to_card(tables) or S.text_to_card(text)


def test_two_band_page_gives_20_rates_with_exact_boundaries():
    rows = S.to_rows(read(page()), "", "u")
    assert len(rows) == 20
    assert {(r["amount_min_cr"], r["amount_max_cr"]) for r in rows} == {(0.0, 3.0), (3.0, S.BIG)}  # the 3 Cr+ band stays open-ended
    assert {(r["tenor_min_days"], r["tenor_max_days"]) for r in rows} >= {(7, 14), (91, 180), (241, 364), (365, 729), (1825, 3649)}
    assert not any(r["tenor_max_days"] >= 3650 for r in rows)  # exactly 10 years is never assumed from the 5-to-under-10-years row


def test_the_page_matches_the_published_table_and_a_changed_rate_is_reported():
    assert D.compare_with_expected(read(page())) == []
    changed = [(t, a, "6.25%" if t.startswith("31") else b) for t, a, b in ROWS]
    diff = D.compare_with_expected(read(page(changed)))
    assert len(diff) == 1 and "31-90" in diff[0] and "6.25" in diff[0]
    assert D.compare_with_expected(None) == ["no rate table could be read"]


def test_a_cached_copy_of_another_page_is_never_reused(monkeypatch, tmp_path):
    import pandas as pd

    monkeypatch.setattr(adapter.S, "SCRAPER_CACHE_DIR", tmp_path)
    raw = adapter.ScrapeRaw(pd.DataFrame({"a": [1]}), tmp_path)
    monkeypatch.delenv("SBER_RATE_URL", raising=False)
    adapter._save_cache("sber", raw)
    assert adapter._load_cache("sber") is not None
    monkeypatch.setenv("SBER_RATE_URL", "https://sber.bank.in/customer-information/tariffs-and-conditions")
    assert adapter._load_cache("sber") is None  # the settings now point at another page


def test_export_matrix_gives_sberbank_its_120_published_cells(tmp_path, store):
    from src.tools import export_matrix

    from src.domain import raw_workbook

    store.save_run("20261207-100000", "published", "live", raw_workbook.load()[1], [])  # the two-band Sberbank table
    res = export_matrix.build(out_root=tmp_path, store=store)
    s = res["summary"]
    row = s[(s.bank == "Sberbank") & (s.deposit_type == "callable")].iloc[0]
    assert row.original_records == 20 and row.cells_with_a_rate == 120  # 12 slabs x 10 published periods; exactly 10 years stays N/A
    assert s[(s.bank == "Sberbank") & (s.deposit_type == "noncallable")].iloc[0].cells_with_a_rate == 0  # not published: never invented
    assert len(res["summary"]) >= 12 and (tmp_path / res["folder"].split("\\")[-1] / res["workbook"].split("\\")[-1]).exists()
