#!/usr/bin/env python3
"""Bank of Baroda - domestic FD rates of Rs 3 Cr and above  ->  standard Excel
Two pages:
  up to 10 Cr   .../fixed-deposits-callable-and-non-callable-upto-ten-crores
      "Domestic Term Deposits & NRO Deposits Rs 3.00 Crores to Rs 10.00 Crores"   7 slabs (3-4, 4-5 ... 9-10 Cr)  -> callable
      "Baroda Advantage Fixed Deposit ... Rs 3.00 Crores to Rs 10.00 Crores"      same slabs                       -> noncallable
  above 10 Cr   .../fixed-deposits-callable-and-non-callable-above-ten-crores
      "Domestic Term Deposits including NRO Deposits of Above Rs 10 Crores ..."    8 slabs (10 Cr to above 1000 Cr) -> callable
      "Baroda Advantage Fixed Deposit (Domestic) ... Above Rs. 10 crores ..."       same slabs                       -> noncallable
NRE and below-3-Cr tables are not used. '-' and '**' = not offered. Run:  python -m src.scrapers.banks.bob --out-dir out"""

import re

from src.scrapers.common import html as H
from src.scrapers.common.base import find_effective, run

NAME, BANK = "bob", "Bank of Baroda"
PAGES = {
    "upto10": "https://bankofbaroda.bank.in/interest-rate-and-service-charges/deposits-interest-rates/fixed-deposits-callable-and-non-callable-upto-ten-crores",
    "above10": "https://bankofbaroda.bank.in/interest-rate-and-service-charges/deposits-interest-rates/fixed-deposits-callable-and-non-callable-above-ten-crores",
}


def _heading(ctx_text: str) -> str:
    """The table's own heading: the last 'Domestic Term Deposits ...' / 'Baroda Advantage ...' / 'NRE ...' sentence before it."""
    hits = list(re.finditer(r"(?i)(domestic (nre )?term deposits|baroda advantage fixed deposit|nre term)", ctx_text))
    return ctx_text[hits[-1].start() :] if hits else ""


def collect(ctx):
    for key, url in PAGES.items():
        try:
            page = ctx.get_text(url, f"{key}.html")
        except Exception as e:  # the site resets plain connections now and then (10054); a real browser is not reset
            ctx.note(f"{key} page: plain download failed ({str(e)[:80]}); read through the browser instead")
            page = ctx.render(url, f"{key}.html")
        got = {}
        for t in H.tables(page):
            head = _heading(t["context"])
            if not head or re.match(r"(?i)(domestic\s+)?nre\b", head) or re.search(r"(?i)below\s*₹?\s*3", head[:200]):  # NRE-only / retail tables
                continue
            if not re.search(r"(?i)3\.00 crores to|above rs\.?\s*10 crores?", head):
                continue
            product = "noncallable" if re.search(r"(?i)baroda advantage", head) else "callable"
            got.setdefault(product, (t, head))
        if set(got) != {"callable", "noncallable"}:
            ctx.problem(f"{key} page: callable/non-callable tables not both found (found: {sorted(got)}) - page changed")
            continue
        for product, (t, head) in got.items():
            rows = t["rows"]
            h = max(i for i, r in enumerate(rows) if sum(bool(re.search(r"(?i)\d.*\b(cr|crs|crores?)\b", c)) for c in r[1:]) >= 3)  # the most detailed slab row
            cols = [c for c in range(1, len(rows[h])) if re.search(r"(?i)\d", rows[h][c]) and re.search(r"(?i)\b(cr|crs|crores?)\b", rows[h][c])]
            labels, heads, values = H.grid(rows, h, 0, cols)
            ctx.add_grid(product, labels, heads, values, find_effective(head), url, extra={"customer": "general"}, what=f"{key} {product}")


if __name__ == "__main__":
    run(NAME, BANK, collect)
