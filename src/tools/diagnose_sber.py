"""Run this on the Sber network (no VPN) to capture what Sberbank's rate pages really contain.  Nothing is sent anywhere.

    python -m src.tools.diagnose_sber                 # both pages, saved under diagnostics/sber_<time>/
    python -m src.tools.diagnose_sber --headed        # show the browser window
    python -m src.tools.diagnose_sber --channel msedge

For each page it saves the rendered HTML, the visible text and a screenshot, lists every table it can read, and checks the result against
the published two-band table (below Rs 3 Cr / Rs 3 Cr and above) so a person can see at once whether that page is the current source.
Send the diagnostics folder (it holds only public page content) to whoever maintains the scraper."""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

from src.scrapers.banks import sber as S

PAGES = {
    "tariffs": "https://sber.bank.in/customer-information/tariffs-and-conditions",
    "corporate_fd": "https://sber.bank.in/bank-services/fixed-deposit-for-corporate-clients",
}
# The two-band table read from the corporate FD page on 3 Dec 2026: (tenor from day, tenor to day, below Rs 3 Cr, Rs 3 Cr and above)
EXPECTED = [
    (7, 14, 0.25, 3.75), (15, 30, 0.50, 4.75), (31, 90, 0.75, 6.0), (91, 180, 5.0, 6.0), (181, 240, 1.25, 6.0),
    (241, 364, 1.25, 4.5), (365, 729, 2.7, 4.0), (730, 1094, 2.75, 4.0), (1095, 1824, 2.75, 4.0), (1825, 3649, 2.75, 4.0),
]


def compare_with_expected(card) -> list[str]:
    """What differs between a page's table and the published two-band table. Empty list = identical."""
    if card is None:
        return ["no rate table could be read"]
    rows = S.to_rows(card, "", "")
    got: dict[tuple[int, int], dict[str, float]] = {}
    for r in rows:
        key = (r["tenor_min_days"], r["tenor_max_days"])
        got.setdefault(key, {})["low" if r["amount_min_cr"] == 0 else r["amount_min_cr"]] = r["rate_pct"]
    bands = sorted({(r["amount_min_cr"], r["amount_max_cr"]) for r in rows})
    out = []
    if bands != [(0.0, 3.0), (3.0, S.BIG)]:
        out.append(f"amount bands are {bands}, the two-band table has (0, 3) and (3, open-ended)")
    for lo, hi, below, above in EXPECTED:
        g = got.get((lo, hi))
        if g is None:
            out.append(f"tenor {lo}-{hi} days is missing")
        elif g.get("low") != below or g.get(3.0) != above:
            out.append(f"tenor {lo}-{hi} days: page says {g}, expected below 3 Cr {below}, 3 Cr and above {above}")
    return out


def run(name: str, url: str, out: Path, headed: bool, channel: str) -> None:
    print(f"\n=== {name}: {url}")
    card, text, html, png = S.fetch_with_browser(url, headed, channel, out, name)
    (out / f"{name}.html").write_text(html, encoding="utf-8")
    (out / f"{name}_text.txt").write_text(text, encoding="utf-8")
    tables, _ = S.tables_from_html(html)
    print(f"  tables in the page: {len(tables)};  saved: {name}.html, {name}_text.txt" + (f", {png.name}" if png else ""))
    if card is None:
        print("  RESULT: no 'Tenor | amount band' table could be read from this page")
    else:
        bands, body = card
        print(f"  RESULT: {len(body)} tenors x {len(bands)} amount bands: " + " | ".join(bands))
        for tenor, rates in body:
            print(f"    {tenor:<34}" + "  ".join("  -  " if r is None else f"{r:5.2f}" for r in rates))
    eff = S.find_effective(text)
    print(f"  effective date printed on the page: {eff or 'none found'}")
    note = re.search(r"[^.\n]*(?:sole discretion|bulk deposits?)[^.\n]*", text or "", re.I)
    print(f"  bulk-deposit note: {note.group(0).strip() if note else 'none found'}")
    diff = compare_with_expected(card)
    print("  SAME as the published two-band table: " + ("YES" if not diff else "NO"))
    for d in diff[:12]:
        print("    -", d)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--channel", default="msedge", help="msedge, chrome or '' for the bundled Chromium")
    ap.add_argument("--out-dir", default="diagnostics")
    a = ap.parse_args()
    out = Path(a.out_dir) / f"sber_{datetime.now():%Y%m%d_%H%M%S}"
    out.mkdir(parents=True, exist_ok=True)
    for name, url in PAGES.items():
        try:
            run(name, url, out, a.headed, a.channel)
        except SystemExit as e:  # the reader exits when no browser starts
            print(f"  stopped: {e}")
        except Exception as e:
            print(f"  could not read this page: {str(e).splitlines()[0][:200]}")
    print(f"\nEverything saved in: {out.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
