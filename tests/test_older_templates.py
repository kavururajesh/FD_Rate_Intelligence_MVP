"""Older layouts the banks actually used (copies from the Internet Archive). The scrapers must read them, or refuse them cleanly."""

from pathlib import Path

import pandas as pd

from src.scrapers.banks import pnb, rbl, sbi
from src.scrapers.common.base import run

FIX = Path(__file__).parent / "fixtures" / "history"


def test_rbl_october_2025_pdf_with_bracket_notes_and_valid_for_date():
    rows, cover, product, eff = rbl.read_pdf((FIX / "rbl_noncallable_2025-10-29.pdf").read_bytes(), "x")
    assert product == ["noncallable"] and eff == "2025-10-29" and len(rows) == 23 * 17
    first_year = [r for r in rows if r["tenor_label"].startswith("365 - 452 days")]
    assert first_year and {(r["tenor_min_days"], r["tenor_max_days"]) for r in first_year} == {(365, 452)}  # '(12 months to less than 15 months)' ignored


def test_pnb_2025_html_tables(tmp_path):
    path = run(pnb.NAME, pnb.BANK, pnb.collect, argv=["--offline", str(FIX / "pnb_2025"), "--out-dir", str(tmp_path)])
    df = pd.read_excel(path, sheet_name="Rates")
    assert df.groupby("product").size().to_dict() == {"callable": 72, "noncallable": 24} and set(df.effective.astype(str)) == {"2025-09-30"}

    def pick(p, amt, day):
        return df[
            (df["product"] == p) & (df.amount_min_cr <= amt) & (amt < df.amount_max_cr) & (df.tenor_min_days <= day) & (day <= df.tenor_max_days)
        ].rate_pct.tolist()

    assert pick("noncallable", 50, 100) == [5.03] and pick("callable", 50, 365) == [6.25] and pick("callable", 50, 10) == [6.0]
    assert pick("callable", 10, 365) == []  # exactly 10 Cr is not in an 'Above 10 Crore' card


def test_sbi_revision_notice_layout_is_refused_not_guessed():
    html = (
        "<h3>Revision in Interest Rates on Domestic Bulk Term Deposits (Rs. 3 Crores and above)</h3><table>"
        "<tr><td>Tenors</td><td>Existing Rates for Public</td><td>Revised Rates for Public</td></tr>"
        "<tr><td>7 days to 14 days</td><td>4.50</td><td>4.25</td></tr><tr><td>15 days to 45 days</td><td>5.00</td><td>4.75</td></tr></table>"
    )
    blocks, secs = sbi.collect(html, lambda u: b"", sbi.URL)
    assert len(secs) == 1 and not any(b["rows"] for b in blocks)  # existing vs revised, no callable split: nothing is saved
