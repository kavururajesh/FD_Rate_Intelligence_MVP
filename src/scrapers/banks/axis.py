#!/usr/bin/env python3
"""Axis Bank - domestic FD rates of Rs 3 Cr and above  ->  standard Excel
The rate page https://www.axis.bank.in/deposits/fixed-deposits/fd-interest-rates links one PDF per deposit type; the file names carry the date
and change with every revision, so the current files are found on the page each time:
  domestic-fixed-deposit-interest-rates-3-crores-and-above-<date>.pdf   page 1 general, page 2 senior   -> callable
  domestic-fixed-deposits-plus-<date>.pdf  "PREMATURE WITHDRAWAL IS NOT PERMITTED"                       -> noncallable
(The '-for-fi-' file is for financial institutions and the 'nri-' files are for non-residents; they are not used.)
If two files of the same kind are linked, the newest date in the file name wins; if that is not clear nothing is saved.
Run:  python -m src.scrapers.banks.axis --out-dir out"""

import re
from urllib.parse import urljoin

from src.scrapers.common.bands import slab_in
from src.scrapers.common.base import find_effective, run
from src.scrapers.common.pdf_tables import read_grids
from src.tools.discover import file_date

NAME, BANK = "axis", "Axis"
PAGE = "https://www.axis.bank.in/deposits/fixed-deposits/fd-interest-rates"
KINDS = {"bulk": r"/domestic-fixed-deposit-interest-rates-3-crores-and-above-[^\"'?#]+\.pdf", "plus": r"/domestic-fixed-deposits-plus-[^\"'?#]+\.pdf"}


def pick(page: str, kind: str):
    links = sorted({urljoin(PAGE, m.group(0).split('"')[-1]) for m in re.finditer(r"[\"']([^\"']*" + KINDS[kind][1:] + r")", page)})
    links = sorted({link.split("?")[0] for link in links})
    if len(links) <= 1:
        return links[0] if links else None, ""
    dated = sorted(((file_date(link.rsplit("/", 1)[-1]) or "", link) for link in links), reverse=True)
    if not dated[0][0] or dated[0][0] == dated[1][0]:
        return None, f"{len(links)} '{kind}' PDFs linked and the newest is not clear: {', '.join(link.rsplit('/', 1)[-1] for link in links)}"
    return dated[0][1], ""


def collect(ctx):
    page = ctx.get_text(PAGE, "page.html")
    for kind in ("bulk", "plus"):
        url, why = pick(page, kind)
        if not url:
            ctx.problem(why or f"no '{kind}' PDF link on the rate page - page changed")
            continue
        grids = [g for g in read_grids(ctx.get(url, f"{kind}.pdf"), boundary=lambda t: bool(re.search(r"(?i)percent per annum", t))) if len(g["columns"]) >= 6]
        if not grids:
            ctx.problem(f"{kind}: no rate table found in {url}")
            continue
        for g in grids:
            product = "noncallable" if re.search(r"(?i)premature withdrawal is not permitted", g["context"]) else "callable"
            if (kind == "plus") != (product == "noncallable"):
                ctx.problem(f"{kind} PDF page {g['page']}: title does not match the file ({product})")
                continue
            customer = "senior" if re.search(r"(?i)senior citizen", g["context"]) else "general"
            ctx.add_grid(
                product,
                [t for t, _ in g["rows"]],
                g["columns"],
                [v for _, v in g["rows"]],
                find_effective(g["context"]),
                url,
                extra={"customer": customer},
                band_parser=slab_in,
                what=f"{kind} p{g['page']} {product} {customer}",
            )


if __name__ == "__main__":
    run(NAME, BANK, collect)
