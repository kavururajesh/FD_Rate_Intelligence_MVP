#!/usr/bin/env python3
"""Canara Bank - bulk deposit rates (Rs 3 Cr and above)  ->  standard Excel
Page: https://www.canarabank.bank.in/term-deposits-rate-of-interest-p.a.
  "Bulk Deposits (Callable)"      9 slabs from 3 Cr to above 1000 Cr  -> callable
  "Bulk Deposits (Non-Callable)"  same slabs, NA = not offered         -> noncallable
The Green Deposit and Hindi copies of the tables are not used. Run:  python -m src.scrapers.banks.canara --out-dir out"""

import re

from src.scrapers.common import html as H
from src.scrapers.common.base import find_effective, run

NAME, BANK = "canara", "Canara"
URL = "https://www.canarabank.bank.in/term-deposits-rate-of-interest-p.a."


def collect(ctx):
    page = ctx.get_text(URL, "page.html")
    found = {}
    for t in H.tables(page):
        rows = t["rows"]
        if H.find_row(rows, r"^slabs$") < 0 or H.find_row(rows, r"period of deposit") < 0:
            continue
        kind = " ".join(" ".join(r) for r in rows[:3])
        if re.search(r"(?i)green", t["context"][-120:] + kind):
            continue
        if re.search(r"(?i)non\s*-?\s*callable deposits", kind):
            found.setdefault("noncallable", t)
        elif re.search(r"(?i)callable deposits", kind):
            found.setdefault("callable", t)
    if set(found) != {"callable", "noncallable"}:
        ctx.problem(f"bulk callable/non-callable tables not both found (found: {sorted(found)}) - page changed")
        return
    for product, t in found.items():
        rows = t["rows"]
        h = next(i for i, r in enumerate(rows) if sum(bool(re.search(r"(?i)\d.*crore", c)) for c in r) >= 3)
        eff = find_effective(" ".join(rows[h - 1])) or find_effective(t["context"][-200:])
        cols = [c for c in range(2, len(rows[h])) if re.search(r"(?i)\d.*crore", rows[h][c])]
        labels, heads, values = H.grid(rows, h, 1, cols)
        ctx.add_grid(product, labels, heads, values, eff, URL, extra={"customer": "general"}, what=product)


if __name__ == "__main__":
    run(NAME, BANK, collect)
