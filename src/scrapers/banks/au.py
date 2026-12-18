#!/usr/bin/env python3
"""AU Small Finance Bank - bulk FD rates (Rs 3 Cr and above)  ->  standard Excel
Page: https://www.au.bank.in/interest-rates/bulk-fixed-deposit-interest-rates
  "Non-Financial Callable Rates"                      -> callable    (companies, trusts ... = non-financial depositors)
  "Financial Callable Rates"                          -> callable, customer=financial  (kept, but sources select non-financial)
  "Non-Callable (Non-Financial and Financial) Rates"  -> noncallable
13 amount slabs from 3 Cr to 200 Cr and above. The monthly-payout tables are not used (they are a payout option, not a different deposit).
Run:  python -m src.scrapers.banks.au --out-dir out"""

import re

from src.scrapers.common import html as H
from src.scrapers.common.base import find_effective, run

NAME, BANK = "au", "AU SFB"
URL = "https://www.au.bank.in/interest-rates/bulk-fixed-deposit-interest-rates"
WANTED = [
    (r"^non-financial callable rates$", "callable", "non_financial"),
    (r"^financial callable rates$", "callable", "financial"),
    (r"^non-callable \(non-financial and financial\) rates$", "noncallable", "non_financial"),
]


def collect(ctx):
    page = ctx.get_text(URL, "page.html")
    found = {}
    for t in H.tables(page):
        title = re.sub(r"\s+", " ", t["rows"][0][0]).strip().lower()
        for rx, product, customer in WANTED:
            if re.match(rx, title):
                found.setdefault((product, customer), t)
    missing = [f"{p}/{c}" for _, p, c in WANTED if (p, c) not in found]
    if missing:
        ctx.problem(f"table(s) not found on the page: {', '.join(missing)} - page changed")
        return
    for (product, customer), t in found.items():
        rows = t["rows"]
        h = H.find_row(rows, r"^tenure$")
        eff = find_effective(" ".join(rows[H.find_row(rows, r"^w\.e\.f")]).replace("W.e.f.", "w.e.f.")) if H.find_row(rows, r"^w\.e\.f") >= 0 else ""
        cols = [c for c in range(1, len(rows[h])) if re.search(r"(?i)\d.*\bcr\b", rows[h][c])]
        labels, heads, values = H.grid(rows, h, 0, cols)
        ctx.add_grid(product, labels, heads, values, eff, URL, extra={"customer": customer}, what=f"{product} {customer}")


if __name__ == "__main__":
    run(NAME, BANK, collect)
