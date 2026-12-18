#!/usr/bin/env python3
"""Punjab National Bank - bulk deposits above Rs 10 Cr  ->  standard Excel
https://pnb.bank.in/interest-rates-bulk-deposit.html shows a PDF that the page loads from /downloadprocess.aspx?fid=... (the id changes with
each revision, so it is read from the page every time). The PDF ("Annexure-I") has three customer groups, each one grid of
    5 callable slabs (above 10 Cr ... above 1000 Cr) | 5 non-callable slabs (same) [| NRE column, Retail only - not used]
  Retail Customers -> customer=retail      Non-Financial Entity -> customer=non_financial      Other Legal Entity -> customer=other_legal
'XXX' = not offered. Deposits of 3-10 Cr are not on this page. The FCNR and MIBOR tables are not used.
Run:  python -m src.scrapers.banks.pnb --out-dir out"""

import re
from urllib.parse import urljoin

from src.scrapers.common.bands import slab_in
from src.scrapers.common.base import find_effective, run
from src.scrapers.common.pdf_tables import read_grids

NAME, BANK = "pnb", "PNB"
PAGE = "https://pnb.bank.in/interest-rates-bulk-deposit.html"
GROUPS = [(r"retail customers", "retail"), (r"non-financial entity", "non_financial"), (r"other legal entity", "other_legal")]


def html_tables(ctx, page) -> bool:
    """The layout PNB used in 2025: 'Rate of Interest for Single deposit of Above Rs. 10 Crore (Callable) w.e.f ...' and '(Non-Callable)' as HTML
    tables, 4 slabs, one card for all customers (stored as customer=non_financial, the group the sources select). Returns True if both were read."""
    from src.scrapers.common import html as H

    got = {}
    for t in H.tables(page):
        title = t["rows"][0][0] if t["rows"] and t["rows"][0] else ""
        m = re.search(r"(?i)single deposit of above rs\.?\s*10 crore\s*\((non-)?callable\)", title)
        if not m:
            continue
        product = "noncallable" if m.group(1) else "callable"
        rows = t["rows"]
        h = max(i for i, r in enumerate(rows[:4]) if sum(bool(re.search(r"(?i)above rs\.?\s*\d+\s*crore to", c)) for c in r) >= 2)
        cols = [c for c in range(1, len(rows[h])) if re.search(r"(?i)^above rs\.?\s*\d+\s*crore to", rows[h][c].strip())]
        labels, heads, values = H.grid(rows, h, 0, cols)
        if ctx.add_grid(product, labels, heads, values, find_effective(title), PAGE, extra={"customer": "non_financial"}, what=f"{product} (HTML table)"):
            got[product] = True
    if got:
        ctx.note("older page layout (HTML tables, one card for all customers) - read as the non-financial card")
    return len(got) == 2


def collect(ctx):
    page = ctx.get_text(PAGE, "page.html")
    # the rate PDF is the one the page's PDF viewer loads (fileUrl = ...); the page's menus link ~100 other documents the same way
    ids = list(dict.fromkeys(urljoin(PAGE, m) for m in re.findall(r"fileUrl\s*=\s*[`'\"]([^`'\"]*downloadprocess\.aspx\?fid=[^`'\"]+)", page)))
    if not ids:
        if not html_tables(ctx, page):  # the 2025 layout: two HTML tables on the page
            ctx.problem("no rate PDF and no bulk rate table on the page - page changed")
        return
    # every PDF the viewer loads is read (one today); the bulk grids are taken from all of them
    grids, eff, url = [], "", ""
    for k, fid in enumerate(ids):
        u = urljoin(PAGE, fid)
        pdf = ctx.get(u, "bulk.pdf" if len(ids) == 1 else f"bulk{k}.pdf")
        if not pdf.startswith(b"%PDF"):
            ctx.problem(f"file {k + 1} of the page is not a PDF")
            return
        gs = read_grids(pdf, boundary=lambda t: bool(re.search(r"(?i)rate in % p\.a|effective from", t)))
        for g in gs:
            g["url"] = u
        grids += gs
        eff = eff or next((find_effective(g["context"]) for g in gs if find_effective(g["context"])), "")
        url = url or u
    seen = set()
    for g in grids:
        url = g["url"]
        if len(g["columns"]) < 10:
            continue  # FCNR / MIBOR tables
        group = next((c for rx, c in GROUPS if re.search(rx, g["context"], re.I)), None)
        if group is None or not re.search(r"\(callable\)", g["context"], re.I) or not re.search(r"\(non-callable\)", g["context"], re.I):
            ctx.problem(f"page {g['page']}: a 10-column grid without a recognised customer group / callable+non-callable heading")
            continue
        cols = g["columns"]
        call, non = [slab_in(c) for c in cols[:5]], [slab_in(c) for c in cols[5:10]]
        if None in call + non or [b["label"] for b in call] != [b["label"] for b in non]:
            ctx.problem(f"page {g['page']} {group}: the callable and non-callable slabs do not match")
            continue
        if group in seen:
            ctx.problem(f"customer group '{group}' appears in more than one grid - cannot tell which is current")
            continue
        labels = [t for t, _ in g["rows"]]
        ctx.add_grid(
            "callable", labels, cols[:5], [v[:5] for _, v in g["rows"]], eff, url, extra={"customer": group}, band_parser=slab_in, what=f"{group} callable"
        )
        ctx.add_grid(
            "noncallable",
            labels,
            cols[5:10],
            [v[5:10] for _, v in g["rows"]],
            eff,
            url,
            extra={"customer": group},
            band_parser=slab_in,
            what=f"{group} noncallable",
        )
        seen.add(group)
    missing = [c for _, c in GROUPS if c not in seen]
    if missing:
        ctx.problem(f"customer group(s) not found in the PDF: {', '.join(missing)}")


if __name__ == "__main__":
    run(NAME, BANK, collect)
