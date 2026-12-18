#!/usr/bin/env python3
"""Kotak Mahindra Bank - domestic FD rates of Rs 3 Cr and above  ->  standard Excel (src/scrapers/common/schema.py)
Page: https://www.kotak.bank.in/en/rates.html  (the rate tables are in the page, inside collapsed sections)
  "PREMATURE WITHDRAWAL ALLOWED" table 1   Regular / Senior x (< 3 Cr, 3 Cr - < 5 Cr)   -> callable, the Regular 3 - < 5 Cr column
  "PREMATURE WITHDRAWAL ALLOWED" table 2   5 Cr and above (5 slabs)                    -> callable
  "PREMATURE WITHDRAWAL NOT ALLOWED"       3 Cr and above (6 slabs, NA = not offered)  -> noncallable
Regular (non-senior) rates only: they are the rates a company gets. Run:  python -m src.scrapers.banks.kotak --out-dir out"""

import re

from src.scrapers.common import html as H
from src.scrapers.common.base import find_effective, run

NAME, BANK = "kotak", "Kotak Mahindra"
URL = "https://www.kotak.bank.in/en/rates.html"


def collect(ctx):
    page = ctx.render(URL, "page.html")  # the FD tables are built by the page's scripts
    allowed, not_allowed = [], []
    for t in H.tables(page):
        head = " ".join(" ".join(r) for r in t["rows"][:3])
        if not re.search(r"(?i)maturity period", head) or not re.search(r"(?i)crore|\bcr\b", head):
            continue
        if re.search(r"(?i)premature withdrawal not allowed", head):
            not_allowed.append(t)
        elif re.search(r"(?i)premature withdrawal allowed", head):
            allowed.append(t)
    if len(allowed) != 2 or len(not_allowed) != 1:
        ctx.problem(f"expected 2 'premature withdrawal allowed' tables and 1 'not allowed' table, found {len(allowed)} and {len(not_allowed)} - page changed")
        return
    for t, product in ((allowed[0], "callable"), (allowed[1], "callable"), (not_allowed[0], "noncallable")):
        rows = t["rows"]
        eff = find_effective(" ".join(rows[0])) or find_effective(t["context"])  # each table carries its own date in its title row
        h = H.find_row(rows, r"maturity period")
        group = rows[h - 1] if h > 0 else [""] * len(rows[h])
        cols = [
            c
            for c in range(1, len(rows[h]))
            if re.search(r"(?i)\d.*(crore|\bcr\b)", rows[h][c])
            and not re.search(r"(?i)senior", group[c] if c < len(group) else "")
            and not re.search(r"(?i)less than rs\.?\s*3 crore", rows[h][c])
        ]  # retail (< 3 Cr) column is not a bulk rate
        labels, heads, values = H.grid(rows, h, 0, cols)
        ctx.add_grid(product, labels, heads, values, eff, URL, extra={"customer": "general"}, what=f"{product} ({heads[0][:30]}...)")


if __name__ == "__main__":
    run(NAME, BANK, collect)
