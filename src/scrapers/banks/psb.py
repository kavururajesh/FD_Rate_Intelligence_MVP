#!/usr/bin/env python3
"""Punjab & Sind Bank - bulk deposits of Rs 3 Cr and above  ->  standard Excel
https://punjabandsind.bank.in/module/bulk-deposit-rates links the current PDF (.../uploads/bulk_deposit_rate/<yyyymmddhhmmss...>.pdf; the
name changes with every revision, so it is read from the page each time). The PDF has an English title per table
("Callable ..." / "Non-Callable ...", w.e.f.) but Hindi row and column labels; numbers and units are read from them:
    ददन = days, वर्ष (printed 'वष ि') = years, से = to/from, से अधिक = above (lower bound excluded), तक = up to (upper bound included)
8 slabs: 3-5, above 5-10, 10-15, 15-25, 25-50, 50-75, 75-100, above 100 Cr. Excluding financial institutions.
Run:  python -m src.scrapers.banks.psb --out-dir out"""

import re
from urllib.parse import urljoin

from src.scrapers.common.base import find_effective, run
from src.scrapers.common.pdf_grid import BIG, EPS_CR
from src.scrapers.common.pdf_tables import read_grids

NAME, BANK = "psb", "Punjab & Sind"
PAGE = "https://punjabandsind.bank.in/module/bulk-deposit-rates"
_CR = re.compile(r"(\d+(?:\.\d+)?)\s*करोड़")


def band(text: str):
    """'₹5 करोड़ से अधिक ₹10 करोड़ तक' -> above 5 .. 10 included;  '₹3 करोड़ से ₹5 करोड़ तक' -> 3 .. 5 included;  '₹100 करोड़ से अधिक' -> above 100."""
    ms = list(_CR.finditer(text))
    if not ms:
        return band_en(text)
    if len(ms) >= 2:
        a, b = ms[-2], ms[-1]
        lo, hi = float(a.group(1)), float(b.group(1))
        lo_excl = "अधिक" in text[a.end() : b.start()]
        if hi <= lo:
            return None
        return dict(
            lo=lo,
            hi=hi,
            amount_min_cr=lo + EPS_CR if lo_excl else lo,
            amount_max_cr=hi + EPS_CR,
            label=f"{'Above ' if lo_excl else ''}Rs {lo:g} Cr to Rs {hi:g} Cr",
        )
    lo = float(ms[-1].group(1))
    if "अधिक" not in text[ms[-1].end() :]:
        return None
    return dict(lo=lo, hi=BIG, amount_min_cr=lo + EPS_CR, amount_max_cr=BIG, label=f"Above Rs {lo:g} Cr")


def band_en(text: str):
    """English slab headers the bank now prints ('3 Cr to 5 Cr', 'Above 5 Cr. to 10 Cr.', 'Above 50 to 75 Cr', 'Above 100 Cr'; a stray 'Cr' or quote
    mark from the PDF layout may precede them). 'Above' excludes the lower bound; the upper bound is included."""
    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", text)]
    above = bool(re.search(r"(?i)above", text))
    if len(nums) >= 2:
        lo, hi = nums[0], nums[1]
        if hi <= lo:
            return None
        return dict(
            lo=lo,
            hi=hi,
            amount_min_cr=lo + EPS_CR if above else lo,
            amount_max_cr=hi + EPS_CR,
            label=f"{'Above ' if above else ''}Rs {lo:g} Cr to Rs {hi:g} Cr",
        )
    if len(nums) == 1 and above:
        lo = nums[0]
        return dict(lo=lo, hi=BIG, amount_min_cr=lo + EPS_CR, amount_max_cr=BIG, label=f"Above Rs {lo:g} Cr")
    return None


def tenor(label: str) -> str:
    """Hindi tenor label -> English words the shared tenor parser reads ('2 वषिसेअधिकव 3 वष ितक' -> 'above 2 years to 3 years')."""
    t = re.sub(r"^\s*\d+\s+", "", label)  # serial number column
    above = "अधिक" in t
    t = t.replace("ददन", " days ")
    t = re.sub(r"वष\s*ि?|वर्ष", " years ", t)
    t = re.sub(r"स\s*े|से", " to ", t)
    t = re.sub(r"अधिक\s*व?|तक|त\s*क", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^to\s+", "", t)
    return ("above " + t) if above else t


def collect(ctx):
    page = ctx.get_text(PAGE, "page.html")
    links = sorted({urljoin(PAGE, m) for m in re.findall(r"[\"']([^\"']*/bulk_deposit_rate/[^\"']+\.pdf)", page)})
    if not links:
        ctx.problem("no bulk-deposit PDF link on the page - page changed")
        return

    def stamp(u):
        return re.sub("\\D", "", u.rsplit("/", 1)[-1])[:14]

    url = max(links, key=stamp)
    if len(links) > 1:
        ctx.note(f"{len(links)} bulk PDFs linked; the newest by upload stamp is used: {url.rsplit('/', 1)[-1]}")
    grids = read_grids(ctx.get(url, "bulk.pdf"), boundary=lambda t: bool(re.search(r"(?i)w\.e\.f|^क्र", t)))
    got = set()
    for g in grids:
        title = g["context"]
        if not re.search(r"(?i)interest rates on domestic", title) or len(g["columns"]) != 8:
            continue
        product = "noncallable" if re.search(r"(?i)non-callable", title) else "callable"
        labels = [tenor(t) for t, _ in g["rows"]]
        n = ctx.add_grid(
            product, labels, g["columns"], [v for _, v in g["rows"]], find_effective(title), url, extra={"customer": "general"}, band_parser=band, what=product
        )
        if n:
            got.add(product)
    for p in ("callable", "noncallable"):
        if p not in got and not any(p in x for x in ctx.problems):
            ctx.problem(f"no {p} table read from {url}")


if __name__ == "__main__":
    run(NAME, BANK, collect)
