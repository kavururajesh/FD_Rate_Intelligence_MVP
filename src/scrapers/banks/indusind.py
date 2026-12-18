#!/usr/bin/env python3
"""IndusInd Bank - deposit card rates of Rs 3 Cr and above for non-financial entities (companies, trusts, firms)  ->  standard Excel
The FD rate page only shows deposits below Rs 3 Cr. The bulk card rates are PDFs linked from https://www.indusind.bank.in/in/en/personal/rates.html :
  withdrawable-fixed-deposit-rate-applicable-to-non-financial-institutes-...pdf       -> callable
  non-withdrawable-fixed-deposit-rate-applicable-to-non-financial-institutes-...pdf   -> noncallable
Each sheet is valid for a short window printed at its top (e.g. 13-Nov-26 to 15-Nov-26) and is refreshed by the bank every few days.
Tenors are in two columns (From / To); 'Below X' in the To column excludes X. 11 slabs from 3 Cr to above 1000 Cr.
Run:  python -m src.scrapers.banks.indusind --out-dir out"""

import re
from urllib.parse import urljoin

import pandas as pd

from src.scrapers.common.bands import slab_in
from src.scrapers.common.base import run
from src.scrapers.common.pdf_tables import read_grids

NAME, BANK = "indusind", "IndusInd"
PAGE = "https://www.indusind.bank.in/in/en/personal/rates.html"
KINDS = {
    "callable": r"/withdrawable-fixed-deposit-rate-applicable-to-non-financial[^\"']*\.pdf",
    "noncallable": r"/non-withdrawable-fixed-deposit-rate-applicable-to-non-financial[^\"']*\.pdf",
}


def from_to(label: str) -> str:
    """'7 days 14 days' -> '7 days to 14 days';  '365 days Below 1 Year 3 Months' -> '365 days to Below 1 Year 3 Months'."""
    if re.search(r"(?i)\b(below|upto|up to)\b", label):
        return re.sub(r"(?i)\s+(below|upto|up to)\b", r" to \1", label, count=1)
    return re.sub(r"(?i)^(.*?\b(?:days?|months?|years?|yrs?))\s+", r"\1 to ", label, count=1)


def collect(ctx):
    page = ctx.get_text(PAGE, "rates.html")
    for product, rx in KINDS.items():
        found = sorted(
            {urljoin(PAGE, m) for m in re.findall(r"[\"']([^\"']*" + rx[1:] + r")", page) if product == "noncallable" or "/non-withdrawable" not in m}
        )
        if not found:  # older naming (early 2026): .../interest-rates/Callable.pdf, Non-Callable.pdf
            old = r"/interest-rates/Non-Callable\.pdf" if product == "noncallable" else r"/interest-rates/Callable\.pdf"
            found = sorted({urljoin(PAGE, m) for m in re.findall(r"[\"']([^\"']*" + old + r")", page, re.I)})
            if found:
                ctx.note(f"{product}: using the older file name {found[0].rsplit('/', 1)[-1]} (accepted only if its title is the non-financial card)")
        if len(found) != 1:
            ctx.problem(f"{product}: expected one PDF link, found {len(found)} - page changed")
            continue
        url = found[0]
        grids = [g for g in read_grids(ctx.get(url, f"{product}.pdf")) if len(g["columns"]) >= 8]
        if len(grids) != 1:
            ctx.problem(f"{product}: expected one rate grid in the PDF, found {len(grids)}")
            continue
        g = grids[0]
        title_product = "noncallable" if re.search(r"(?i)non[- ]?(withdrawable|callable)", g["context"]) else "callable"
        if title_product != product:
            ctx.problem(f"{product}: the PDF title says {title_product}")
            continue
        if not re.search(r"(?i)non[- ]?financial", g["context"]):
            ctx.problem(f"{product}: the PDF is not the card for non-financial entities (companies) - not used")
            continue
        dates = [pd.to_datetime(d, dayfirst=True).date().isoformat() for d in re.findall(r"\b\d{1,2}-[A-Za-z]{3}-\d{2}\b", g["context"])[:2]]
        if len(dates) == 2:
            ctx.note(f"{product}: sheet valid from {dates[0]} to {dates[1]}")
        ctx.add_grid(
            product,
            [from_to(t) for t, _ in g["rows"]],
            g["columns"],
            [v for _, v in g["rows"]],
            dates[0] if dates else "",
            url,
            extra={"customer": "non_financial"},
            band_parser=slab_in,
            what=product,
        )


if __name__ == "__main__":
    run(NAME, BANK, collect)
