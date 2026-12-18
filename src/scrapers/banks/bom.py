#!/usr/bin/env python3
"""Bank of Maharashtra - bulk term deposit rates  ->  standard Excel
Page: https://bankofmaharashtra.bank.in/domestic-term-deposits
  "Bulk Term Deposit Rate (Rs. 3 Cr to Rs. 10 CR)"  one slab,    callable + non-callable columns
  "Bulk Term Deposit Rate (above 10CR)"             three slabs, callable + non-callable column per slab
'xx' = not offered. The open last row 'Above 5 years' is taken up to 10 years (reported in the run info).
Run:  python -m src.scrapers.banks.bom --out-dir out"""

import re

from src.scrapers.common import html as H
from src.scrapers.common.base import find_effective, run

NAME, BANK = "bom", "Bank of Maharashtra"
URL = "https://bankofmaharashtra.bank.in/domestic-term-deposits"


def collect(ctx):
    page = ctx.get_text(URL, "page.html")
    bulk = [t for t in H.tables(page) if re.search(r"(?i)bulk term deposit rate", t["context"][-160:]) and H.find_row(t["rows"], r"(?i)callable rates") >= 0]
    if len(bulk) != 2:
        ctx.problem(f"expected the 3-10 Cr and the above-10 Cr bulk tables, found {len(bulk)} - page changed")
        return
    for t in bulk:
        rows = t["rows"]
        eff = find_effective(t["context"][-160:].replace("Dated", "w.e.f."))
        a = H.find_row(rows, r"^amount$")
        d = H.find_row(rows, r"^duration$")
        for product, rx in (("callable", r"^callable rates$"), ("noncallable", r"^non-callable rates$")):
            cols = [c for c in range(1, len(rows[d])) if re.match(rx, rows[d][c].strip(), re.I)]
            labels, _, values = H.grid(rows, d, 0, cols)
            heads = [rows[a][c] for c in cols]  # the slab is in the 'Amount' row above
            ctx.add_grid(product, labels, heads, values, eff, URL, extra={"customer": "general"}, what=f"{product} {heads[0]}..")


if __name__ == "__main__":
    run(NAME, BANK, collect)
