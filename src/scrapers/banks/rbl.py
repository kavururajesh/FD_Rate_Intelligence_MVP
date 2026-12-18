#!/usr/bin/env python3
"""
RBL Bank bulk FD rates (Rs 3 Cr and above)  ->  Excel      (same output layout as the HDFC / ICICI / SBI scripts)
=====================================================================================================================
Since 01-Dec-2026: ONE PDF for corporates (official page https://www.rbl.bank.in/interest-rates, "For Non-Financial Customers"):
    https://webassets.rbl.bank.in/document/bulk-fixed-deposit-rates/non-financial-customers.pdf
It is one grid: 23 tenor rows x (10 callable slabs | 10 non-callable slabs), titled "Premature Closure Allowed (Callable)" and
"Premature Closure NOT Allowed (Non-callable)". The grid is split where the amount slabs start again from Rs 3 Cr, and each half gets
its product from the title above it (left-to-right order), never from the file name.
Older one-product PDFs (callable-bulk-fd-rates.pdf / non-callable-bulk-fd-rates.pdf, withdrawn) can still be read with --pdf.

Run:   python -m src.scrapers.banks.rbl --out-dir out                 (downloads both PDFs)
       python -m src.scrapers.banks.rbl --pdf callable.pdf non-callable.pdf --out-dir out
Output: rbl_fd_rates_<date>.xlsx (Rates, Rate card, Run info) + the two PDFs as proof.
Amounts 'Rs.3 Cr to Rs.3.50 Cr' / 'Above Rs.3.50 Cr to Rs.4 Cr' are stored so that exactly 3.50 Cr gets the first slab (see pdf_grid.py).
"""

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

from src.scrapers.common import pdf_grid as G

# Since 01-Dec-2026 RBL publishes ONE bulk-FD PDF per customer type on https://www.rbl.bank.in/interest-rates (Individual / Financial /
# Non-Financial customers), each with callable and non-callable side by side. Corporates = Non-Financial customers.
# (The older per-product PDFs .../pdfs/callable-bulk-fd-rates.pdf and .../pdfs/non-callable-bulk-fd-rates.pdf were withdrawn: HTTP 403.)
COMBINED_URL = "https://webassets.rbl.bank.in/document/bulk-fixed-deposit-rates/non-financial-customers.pdf"  # must match config/banks.yaml
URLS = {"nonfinancial": COMBINED_URL}
PRODUCTS = ("callable", "noncallable")
EXPECT_ROWS, EXPECT_COLS = 20, 8  # sanity floor per product: today 23 tenors x 10 slabs (old per-product PDFs: 23 x 17)


def product_of(title: str):
    t = title.lower()
    if re.search(r"not\s+allowed|not\s+permitted|non[- ]*callable|without premature", t):
        return "noncallable"
    if re.search(r"allowed|permitted|callable|with premature", t):
        return "callable"
    return None


def split_products(g):
    """A combined grid (callable columns, then non-callable columns, the amount slabs starting again from Rs 3 Cr) -> two grids, or None.
    The product of each half is taken from the two titles above the grid, in their left-to-right order - never assumed."""
    ctx = re.sub(r"\s+", " ", g["context"])
    m_c = re.search(r"(?i)closure allowed \(callable\)|withdrawal allowed \(callable\)", ctx)
    m_n = re.search(r"(?i)not allowed \(non-?callable\)", ctx)
    if not (m_c and m_n):
        return None
    bands = [G.parse_band(c.lstrip("+ ")) for c in g["columns"]]
    restart = [i for i in range(1, len(bands)) if bands[i] and bands[i - 1] and bands[i]["amount_min_cr"] < bands[i - 1]["amount_min_cr"]]
    if len(restart) != 1:
        return None
    k = restart[0]
    left, right = ("callable", "noncallable") if m_c.start() < m_n.start() else ("noncallable", "callable")

    def half(a, b, prod):
        return dict(g, columns=[c.lstrip("+ ") for c in g["columns"][a:b]], rows=[(t, v[a:b]) for t, v in g["rows"]], product=prod)

    return [half(0, k, left), half(k, len(g["columns"]), right)]


def read_pdf(data: bytes, source: str):
    """-> (rows for the Rates sheet, coverage lines, [products], effective). Reads a one-product PDF or the combined callable + non-callable PDF."""
    grids = G.read_grids(data)
    if len(grids) != 1:
        return [], [f"{source}: expected ONE rate grid, found {len(grids)} - layout changed, nothing saved"], [], ""
    parts = split_products(grids[0]) or [dict(grids[0], product=product_of(grids[0]["title"]))]
    rows, cover, prods, eff = [], [], [], ""
    for g in parts:
        r, c, p, eff = _read_grid(g, source)
        rows += r
        cover += c
        prods.append(p)
    return rows, cover, prods, eff


def _read_grid(g, source: str):
    cover, out = [], []
    prod, eff = g["product"], G.find_effective(g["context"])
    bands = [G.parse_band(c) for c in g["columns"]]
    problems = list(g["problems"])
    if prod is None:
        problems.append(f"cannot tell callable / non-callable from the title '{g['title']}'")
    if any(b is None for b in bands):
        problems.append("unreadable amount slab header(s): " + ", ".join(repr(c) for c, b in zip(g["columns"], bands) if b is None))
    if len(g["rows"]) < EXPECT_ROWS or len(bands) < EXPECT_COLS:
        problems.append(f"only {len(g['rows'])} tenor rows x {len(bands)} slabs (expected at least {EXPECT_ROWS} x {EXPECT_COLS})")
    problems += G.band_checks(bands) + G.grid_checks(g["rows"])
    if problems:
        return [], [f"{source}: NOT SAVED - " + p for p in problems], prod, eff
    days, notes = G.tenor_days_list(g["rows"])
    for (tenor, vals), (_, lo, hi) in zip(g["rows"], days):
        for b, v in zip(bands, vals):
            if v is None:
                continue  # NA = not offered
            out.append(
                dict(
                    source_id=f"rbl_{prod}",
                    bank="RBL",
                    product=prod,
                    status="official_rate_table",
                    effective=eff,
                    amount_band=b["label"],
                    tenor_label=tenor,
                    amount_min_cr=b["amount_min_cr"],
                    amount_max_cr=b["amount_max_cr"],
                    tenor_min_days=lo,
                    tenor_max_days=hi,
                    rate_pct=v,
                    source_url=source,
                )
            )
    cover.append(f"{prod}: {len(g['rows'])} tenor rows x {len(bands)} amount slabs = {len(out)} rates, effective {eff or 'NOT FOUND'} ('{g['title']}')")
    cover += [f"{prod}: {n}" for n in notes]
    return out, cover, prod, eff


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="Read RBL bulk FD rate PDFs and save to Excel")
    ap.add_argument("--pdf", nargs="*", default=[], help="local PDF files instead of downloading")
    ap.add_argument("--out-dir", default=".")
    ap.add_argument("--headed", action="store_true", help="accepted for compatibility (no browser is needed)")
    ap.add_argument("--channel", default="", help="accepted for compatibility (no browser is needed)")
    a = ap.parse_args(argv)
    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d")
    docs = []
    if a.pdf:
        docs = [(Path(f).read_bytes(), f) for f in a.pdf]
    else:
        for prod, url in URLS.items():
            print(f"Downloading {url} ...")
            try:
                data = G.http_get(url).content
            except Exception as e:
                print(f"  could not download: {str(e).splitlines()[0][:150]}")
                continue
            (out_dir / f"rbl_{prod}_{stamp}.pdf").write_bytes(data)
            docs.append((data, url))
    rows, cover, seen = [], [], []
    for data, src in docs:
        r, c, prods, _ = read_pdf(data, src)
        rows += r
        cover += c
        seen += prods
    missing = [p for p in PRODUCTS if p not in seen or not any(x["product"] == p for x in rows)]
    if missing:
        cover.append(f"MISSING product(s): {', '.join(missing)}")
    if len([p for p in seen if p]) != len(set(p for p in seen if p)):
        cover.append("Two grids have the same product in their titles - check the files")
    for line in cover:
        print("  " + line)
    if not rows:
        sys.exit("No rates saved. See the messages above.")
    df = pd.DataFrame(rows).drop_duplicates(["product", "amount_band", "tenor_label"], keep="first")
    info = [
        ("Source", ", ".join(s for _, s in docs)),
        ("Run date", datetime.now().strftime("%d-%b-%Y %H:%M")),
        ("Effective dates", ", ".join(sorted(set(df.effective)))),
        ("Rows saved", len(df)),
        ("Amount rule", "amount_min_cr <= deposit < amount_max_cr; 'Above X' starts at X + 0.000001 Cr, 'to Y' ends at Y + 0.000001 Cr."),
        ("Tenor rule", "1 month = 30 days, 12/24/36/60 months = 1/2/3/5 years; 'less than X' ends one day before X."),
    ] + [("Coverage check", c) for c in cover]
    xlsx = out_dir / f"rbl_fd_rates_{stamp}.xlsx"
    G.write_excel(xlsx, df, info)
    print(f"\nSaved {len(df)} rates  ->  {xlsx.resolve()}")
    return xlsx


if __name__ == "__main__":
    main()
