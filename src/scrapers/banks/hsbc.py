#!/usr/bin/env python3
"""HSBC India - fixed deposit rates for residents by amount  ->  standard Excel
HSBC publishes a daily rate sheet: https://www.hsbc.bank.in/content/dam/hsbc/in/documents/accounts/fixed-deposits/rate-sheet.pdf
  "Fixed Deposit Interest Rates for Residents"  (2 pages: INR 30 M - 100 M, 100 M - 5000 M+)  -> callable, customer=general
  "EFFECTIVE RATES (FOR SENIOR CITIZENS)"       (2 pages)                                   -> callable, customer=senior
  "Non Callable Deposits Rates"                                                              -> noncallable
Slabs are in INR million (M): 30 M = Rs 3 Cr. Only slabs of INR 30 M (Rs 3 Cr) and above are kept; 'Below INR 30 M' is a retail rate.
The T-Bill linked spreads are not rates and are not used. HSBC's page is a personal-banking page: the source is marked 'proxy'.
Run:  python -m src.scrapers.banks.hsbc --out-dir out"""

import re

from src.scrapers.common.base import find_effective, run
from src.scrapers.common.pdf_grid import BIG
from src.scrapers.common.pdf_tables import read_grids

NAME, BANK = "hsbc", "HSBC"
URL = "https://www.hsbc.bank.in/content/dam/hsbc/in/documents/accounts/fixed-deposits/rate-sheet.pdf"


BULK_FROM_M = 30  # INR 30 M = Rs 3 Cr: HSBC's own threshold for these slabs


def _bounds(text: str):
    """Explicit (lower, upper, open_ended) in INR M from one jumbled header; any of them may be missing."""
    t = re.sub(r"\d{1,2}-[A-Za-z]{3}-\d{2,4}", " ", text)  # dates
    toks = [(m.group(1), m.start()) for m in re.finditer(r"(?<![\d.])(\d+(?:\.\d+)?)(?![\d.])", t)]
    nums = [float(n) for n, _ in toks]
    open_ended = bool(re.search(r"(?i)\babove\b|>=", t))
    if len(nums) >= 2:
        return nums[0], nums[1], False
    if len(nums) == 1:
        if open_ended:
            return nums[0], None, True
        lt = t.find("<")
        return (None, nums[0], False) if 0 <= lt < toks[0][1] else (nums[0], None, False)
    return None, None, open_ended


def slab_bands(columns, retail_first: bool):
    """Bands for one grid's columns. Missing lower bounds come from the previous column's upper bound and missing upper bounds from the next
    column's lower bound (neighbouring slabs share an edge). The retail 'Below INR 30 M' column is returned as None."""
    raw = [_bounds(c) for c in columns]
    skip = set()
    if retail_first and raw and raw[0][1] is None and raw[0][0] == BULK_FROM_M and not raw[0][2]:
        skip.add(0)  # 'Below INR 30 M' (retail)
    keep = [k for k in range(len(raw)) if k not in skip]
    lows = [raw[k][0] for k in keep]
    highs = [raw[k][1] for k in keep]
    for i in range(len(keep)):
        if lows[i] is None:
            lows[i] = highs[i - 1] if i > 0 and highs[i - 1] is not None else (BULK_FROM_M if i == 0 else None)
    for i in range(len(keep)):
        if highs[i] is None and not raw[keep[i]][2]:
            highs[i] = lows[i + 1] if i + 1 < len(keep) else None
    out = [None] * len(columns)
    for i, k in enumerate(keep):
        lo, hi, open_ = lows[i], highs[i], raw[k][2]
        if lo is None or (hi is None and not open_) or (hi is not None and hi <= lo):
            out[k] = "unreadable"
            continue
        out[k] = dict(
            lo=lo / 10,
            hi=BIG if hi is None else hi / 10,
            amount_min_cr=lo / 10,
            amount_max_cr=BIG if hi is None else hi / 10,
            label=f"INR {lo:g} M and above" if hi is None else f"INR {lo:g} M to < INR {hi:g} M",
        )
    return out


def collect(ctx):
    pdf = ctx.get(URL, "rate-sheet.pdf")
    grids = read_grids(pdf, boundary=lambda t: bool(re.search(r"(?i)revisit later|rate valid for|daily basis", t)))
    eff = next(
        (
            find_effective(g["context"].replace("Rate Valid for", "valid for"))
            for g in grids
            if find_effective(g["context"].replace("Rate Valid for", "valid for"))
        ),
        "",
    )
    parts = {}  # (product, customer) -> [(columns, rows)]
    for g in grids:
        c = g["context"]
        if re.search(r"(?i)t\s*bill|mibor|spread", c):
            continue
        if re.search(r"(?i)non callable", c):
            key = ("noncallable", "general")
        elif re.search(r"(?i)senior citizen", c):
            key = ("callable", "senior")
        elif re.search(r"(?i)interest rates for residents", c):
            key = ("callable", "general")
        else:
            continue
        bands = slab_bands(g["columns"], retail_first=key[0] == "callable")
        bad = [g["columns"][k] for k, b in enumerate(bands) if b == "unreadable"]
        if bad:
            ctx.problem(f"page {g['page']}: unreadable slab header(s) {bad}")
            continue
        keep = [k for k, b in enumerate(bands) if b is not None]
        if key[0] == "noncallable" and _bounds(g["columns"][0])[0] is None:
            ctx.note(f"page {g['page']}: first non-callable slab starts at INR {BULK_FROM_M} M (its lower bound shares a line with the sheet date)")
        parts.setdefault(key, []).append((g["page"], [bands[k] for k in keep], [(t, [v[k] for k in keep]) for t, v in g["rows"]]))
    if ("callable", "general") not in parts:
        ctx.problem("the residents rate table was not found - rate sheet changed")
        return
    for (product, customer), pages in parts.items():
        for page, bands, rows in pages:
            ctx.add_grid(
                product,
                [t for t, _ in rows],
                bands,
                [v for _, v in rows],
                eff,
                URL,
                extra={"customer": customer},
                band_parser=lambda b: b,
                what=f"p{page} {product} {customer}",
            )


if __name__ == "__main__":
    run(NAME, BANK, collect)
