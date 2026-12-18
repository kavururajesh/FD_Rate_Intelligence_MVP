#!/usr/bin/env python3
"""
HDFC Bank bulk FD rates  ->  Excel
==================================
One file, no other project code needed.

Setup (once):
    pip install playwright pandas openpyxl
    playwright install chromium          (skip this if you use Microsoft Edge: --channel msedge)

Run:
    python hdfc_fd_rates_to_excel.py                       # opens the HDFC page, clicks "Show large deposit rates"
    python hdfc_fd_rates_to_excel.py --channel msedge      # use the Edge already installed on the Sber laptop
    python hdfc_fd_rates_to_excel.py --headed              # watch the browser; if a CAPTCHA appears you solve it, the script waits

    python hdfc_fd_rates_to_excel.py --html saved_page.html   # parse a page you saved by hand (no browser)

If the site answers "403 / request blocked" to the automated browser, use YOUR OWN Edge and let the script only read the open tab:
    1. Close all Edge windows, then start Edge with:   msedge.exe --remote-debugging-port=9222
    2. In that Edge open https://www.hdfc.bank.in/interest-rates yourself and click the "5 Cr and above" tab
    3. python hdfc_fd_rates_to_excel.py --cdp http://localhost:9222

Output (next to the script, or --out-dir):
    hdfc_fd_rates_<YYYY-MM-DD>.xlsx   sheets: Rates (one row per band x tenor), Rate card (as on the website), Run info
    hdfc_page_<YYYY-MM-DD>.png / .html   proof of what the browser saw

Nothing is sent anywhere. It only reads the public HDFC page.
"""

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

URL = "https://www.hdfc.bank.in/interest-rates"
CLICK_TEXTS = [
    "5 Cr and above",
    "Show large deposit rates",
    "large deposit",
    "Cr and above",
    "Bulk",
    "Show more",
    "View all",
]  # tried in order, first that exists is clicked
BIG = 10**9


# --------------------------------------------------------------------------- parsing helpers
def tenor_days(token: str, upper: bool) -> int | None:
    """'6m1d' -> 181, '1y' -> 365, '<15m' -> 449 (when upper). Month = 30 days, year = 365 days (same rule as the project)."""
    t = token.strip().lower().replace(" ", "")
    excl = t.startswith("<")
    t = t.lstrip("<>=")
    parts = re.findall(r"(\d+)\s*(y|m|d)", t)
    if not parts:
        return None
    days = sum(int(n) * {"y": 365, "m": 30, "d": 1}[u] for n, u in parts)
    return days - 1 if (upper and excl) else days


def norm_tenor(label: str) -> str:
    """'7 - 14 days' -> '7-14d'   '6 months 1 day to 9 months' -> '6m1d-9m'   '1 year to < 15 months' -> '1y-<15m'"""
    s = str(label).strip().lower().replace("–", "-").replace("—", "-").replace("≥", ">=")
    s = s.replace("less than", "<")
    s = re.sub(r"\s*(?:<=|≤)\s*", "-", s)  # '89 days <= 120 Days' = 89 to 120 days (was read as 89+120 = 209 days)
    s = re.sub(r"\s+to\s+", "-", s)
    s = re.sub(r"\b(?:days?)\b", "d", s)
    s = re.sub(r"\b(?:months?|mths?)\b", "m", s)
    s = re.sub(r"\b(?:years?|yrs?)\b", "y", s)
    return re.sub(r"\s+", "", s)


def parse_tenor(label: str):
    """'151d-6m' -> (151, 180).  '7 - 14 days' -> (7, 14).  Returns (None, None) if the label is not understood."""
    s = norm_tenor(label)
    if "-" not in s:
        d = tenor_days(s, False)
        return (d, d)
    lo, hi = s.split("-", 1)
    m = re.fullmatch(r"\d+([ymd])", hi)
    if re.fullmatch(r"\d+", lo) and m:  # '7-14d' -> lo = '7d'
        lo += m.group(1)
    return tenor_days(lo, False), tenor_days(hi, True)


def parse_band(label: str):
    """'₹5-<5.25Cr' -> (5.0, 5.25).  '₹1000Cr+' -> (1000.0, BIG).  Values in crore."""
    s = str(label).lower().replace("–", "-").replace("—", "-").replace(",", "")
    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", s)]
    scale = 0.01 if "lakh" in s and "cr" not in s else 1.0
    nums = [n * scale for n in nums]
    if not nums:
        return None, None
    if len(nums) == 1 and "<" in s and ">" not in s and "above" not in s and "+" not in s:
        return 0.0, nums[0]
    if "+" in s or "above" in s or "and more" in s or len(nums) == 1:
        return nums[0], BIG
    return nums[0], nums[1]


def parse_rate(cell):
    m = re.search(r"\d+(?:\.\d+)?", str(cell).replace(",", ""))
    return float(m.group()) if m else None


def find_effective(text: str):
    """Latest date written next to 'effective / applicable from|for / w.e.f. / as on' (ignores 'valid till')."""
    pat = re.compile(
        r"(?:effective|applicable\s+(?:from|for|on|w\.?e\.?f\.?)|w\.?e\.?f\.?|with effect from|as (?:of|on))\W{0,12}"
        r"(\d{1,2}(?:st|nd|rd|th)?[-/ .](?:\d{1,2}|[A-Za-z]{3,9})[-/ .,]+\d{2,4}|\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9},?\s+\d{4}|[A-Za-z]{3,9}\.? \d{1,2},? \d{4})",
        re.I,
    )
    found = []
    for m in pat.finditer(text or ""):
        raw = re.sub(r"(?<=\d)(?:st|nd|rd|th)", "", m.group(1), flags=re.I)
        d = pd.to_datetime(raw, dayfirst=True, errors="coerce")
        if pd.notna(d) and 2000 <= d.year <= 2100 and d <= pd.Timestamp.today() + pd.Timedelta(days=2):
            found.append(d.date().isoformat())
    return max(found) if found else ""


# --------------------------------------------------------------------------- reading the page
JS_TABLES = """() => [...document.querySelectorAll('table')].map(t =>
    [...t.querySelectorAll('tr')].map(r => [...r.querySelectorAll('th,td')].map(c => c.innerText.trim())))"""


def fetch_with_browser(url, headed, channel, out_dir, stamp, wait_min=0, cdp=""):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        if cdp:  # read the tab you opened yourself in Edge (see --cdp in the header)
            browser = p.chromium.connect_over_cdp(cdp)
            pages = [pg for c in browser.contexts for pg in c.pages]
            page = next((pg for pg in pages if "interest-rate" in pg.url), pages[0] if pages else None)
            if page is None:
                sys.exit("No open tab found in that browser. Open the HDFC interest-rates page first.")
            print(f"  using your open tab: {page.url}")
        else:
            launch = dict(headless=not headed)
            browser = None
            for ch in ([channel] if channel else []) + [None]:
                try:
                    browser = p.chromium.launch(**launch, **({"channel": ch} if ch else {}))
                    break
                except Exception as e:
                    print(f"  could not start browser ({ch or 'chromium'}): {str(e).splitlines()[0]}")
            if browser is None:
                sys.exit("No browser available. Run:  playwright install chromium   or use  --channel msedge")
            page = browser.new_context(viewport={"width": 1500, "height": 1000}).new_page()
            page.goto(url, wait_until="load", timeout=90000)
            try:
                page.wait_for_load_state("networkidle", timeout=10000)
            except Exception:
                pass
        page.wait_for_timeout(4000)  # rates are often filled in by script after the page loads
        for _ in range(6):  # scroll down so lazy-loaded sections appear
            page.mouse.wheel(0, 1500)
            page.wait_for_timeout(600)
        clicked, tables, shown = "", [], False
        deadline = datetime.now().timestamp() + wait_min * 60
        while True:
            if not clicked:
                for txt in CLICK_TEXTS:
                    loc = page.get_by_text(re.compile(re.escape(txt), re.I))
                    if loc.count():
                        try:
                            loc.first.scroll_into_view_if_needed(timeout=5000)
                            loc.first.click(timeout=8000)
                            page.wait_for_timeout(1500)
                            clicked = txt
                            break
                        except Exception as e:
                            print(f"  found '{txt}' but could not click it: {str(e).splitlines()[0]}")
            tables = page.evaluate(JS_TABLES)
            if pick_rate_table(tables) is not None or datetime.now().timestamp() >= deadline:
                break
            body = page.inner_text("body").lower()
            if any(k in body for k in ("captcha", "verify you are human", "are you a robot", "access denied", "unusual traffic")) and not shown:
                print(f"  The site is asking for a human check. Solve it in the open browser window yourself.\n  Waiting up to {wait_min} minutes ...")
                shown = True
            page.wait_for_timeout(3000)
        text = page.inner_text("body")
        html = page.content()
        if pick_rate_table(tables) is None:  # help to see why: print what the browser actually got
            pdfs = [h for h in page.eval_on_selector_all("a[href$='.pdf'],a[href*='.pdf?']", "e=>e.map(x=>x.href)")][:8]
            print(f"  DIAGNOSTIC  title: {page.title()!r}  final url: {page.url}")
            print(f"  DIAGNOSTIC  page text length: {len(text)}  iframes: {len(page.frames) - 1}  tables: {len(tables)}  PDF links: {len(pdfs)}")
            for h in pdfs:
                print("     pdf:", h)
            print("  DIAGNOSTIC  first 300 characters of the page:", re.sub(r"\s+", " ", text)[:300])
            if re.search(r"403|request could not be satisfied|request blocked|access denied", text[:800], re.I):
                print(
                    "\n  The website refused this automated browser (HTTP 403 / blocked). Options:\n"
                    "   1) run again with:  --channel msedge --headed   (a normal, visible Edge)\n"
                    "   2) open the page yourself in Edge started with --remote-debugging-port=9222, then run with  --cdp http://localhost:9222\n"
                    "   3) save the page yourself and use  --html saved_page.html"
                )
        png = out_dir / f"hdfc_page_{stamp}.png"
        try:
            page.screenshot(path=str(png), full_page=True)
        except Exception:
            png = None
        if not cdp:
            browser.close()
    return tables, text, html, clicked, png


def tables_from_html(html):
    from html.parser import HTMLParser

    class P(HTMLParser):
        def __init__(s):
            super().__init__()
            s.tabs, s.cur, s.row, s.cell, s.txt = [], None, None, None, []

        def handle_starttag(s, tag, a):
            if tag == "table":
                s.cur = []
            elif tag == "tr" and s.cur is not None:
                s.row = []
            elif tag in ("td", "th") and s.row is not None:
                s.cell = []

        def handle_data(s, d):
            if s.cell is not None:
                s.cell.append(d)
            s.txt.append(d)

        def handle_endtag(s, tag):
            if tag in ("td", "th") and s.cell is not None:
                s.row.append("".join(s.cell).strip())
                s.cell = None
            elif tag == "tr" and s.row is not None:
                s.cur.append(s.row)
                s.row = None
            elif tag == "table" and s.cur is not None:
                s.tabs.append(s.cur)
                s.cur = None

    p = P()
    p.feed(html)
    return p.tabs, " ".join(p.txt)


def pick_rate_table(tables):
    """The large-deposit table. HDFC puts title rows ('RATES - ...', 'APPLICABLE FOR ...') above the real header, so we look for the
    first row whose cells are amount bands (several 'crore'), and return the table starting from that row."""
    best = None
    for t in tables:
        for i, row in enumerate(t):
            h = " ".join(row).lower()
            score = len(re.findall(r"cr(?:ore)?s?\b", h))
            if len(row) >= 3 and score >= 2 and len(t) - i >= 3:
                if best is None or score > best[0]:
                    best = (score, t[i:])
                break
    return best[1] if best else None


def clean_tables(tables):
    return [[[re.sub(r"\s+", " ", str(c).replace("\xa0", " ")).strip() for c in r] for r in t] for t in tables]


def pick_rate_tables(tables):
    """EVERY table on the page that looks like a rate card (not only the best one), each cut at its own header row.
    HDFC may split the card (short tenors in one table, long tenors in another, or one table per amount range)."""
    out = []
    for t in clean_tables(tables):
        for i, row in enumerate(t):
            h = " ".join(row).lower()
            if len(row) >= 3 and len(re.findall(r"cr(?:ore)?s?\b", h)) >= 2 and len(t) - i >= 2:
                out.append(t[i:])
                break
    return out


def build_rows(table, effective, source_url):
    hdr = table[0]
    rows = []
    for r in table[1:]:
        if not r or not r[0].strip():
            continue
        tenor = r[0].strip()
        t_lo, t_hi = parse_tenor(tenor)
        for j in range(1, min(len(hdr), len(r))):
            rate = parse_rate(r[j])
            if rate is None:
                continue
            a_lo, a_hi = parse_band(hdr[j])
            rows.append(
                dict(
                    source_id="hdfc_withdrawable",
                    bank="HDFC",
                    product="withdrawable",
                    status="proxy",
                    effective=effective,
                    amount_band=hdr[j].strip(),
                    tenor_label=tenor,
                    amount_min_cr=a_lo,
                    amount_max_cr=a_hi,
                    tenor_min_days=t_lo,
                    tenor_max_days=t_hi,
                    rate_pct=rate,
                    source_url=source_url,
                )
            )
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Read HDFC bulk FD rates and save them to Excel")
    ap.add_argument("--url", default=URL)
    ap.add_argument("--html", help="parse this saved .html file instead of opening the website")
    ap.add_argument("--out-dir", default=".")
    ap.add_argument("--headed", action="store_true", help="show the browser window")
    ap.add_argument("--wait-minutes", type=int, default=3, help="with --headed: if the site shows a human check (CAPTCHA), wait this long for YOU to solve it")
    ap.add_argument("--cdp", default="", help="read the tab you already opened in Edge, e.g. http://localhost:9222 (see header)")
    ap.add_argument("--channel", default="", help="msedge or chrome to use the installed browser")
    a = ap.parse_args()

    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d")
    png, clicked = None, ""
    if a.html:
        html = Path(a.html).read_text(encoding="utf-8", errors="ignore")
        tables, text = tables_from_html(html)
        source = a.html
    else:
        print(f"Opening {a.url} ...")
        tables, text, html, clicked, png = fetch_with_browser(a.url, a.headed, a.channel, out_dir, stamp, a.wait_minutes if a.headed else 0, a.cdp)
        (out_dir / f"hdfc_page_{stamp}.html").write_text(html, encoding="utf-8")
        source = a.url

    print(f"  tables found on the page: {len(tables)}   clicked: {clicked or '(nothing)'}")
    rate_tables = pick_rate_tables(tables)
    table = rate_tables[0] if rate_tables else None
    if table is None:
        sys.exit(
            "Could not find the large-deposit table (columns with 'Cr').\n"
            "Open the saved hdfc_page_*.html / .png to see what the browser got, then re-run with --headed.\n"
            "If the table only appears after a click, add that button text to CLICK_TEXTS at the top of this file."
        )

    eff = find_effective(text)
    print(f"  rate tables used: {len(rate_tables)}")
    for k, t in enumerate(rate_tables, 1):
        print(
            f"    table {k}: {len(t) - 1} tenor rows x {len(t[0]) - 1} amount columns   first tenor: {t[1][0] if len(t) > 1 else '-'!r}   last tenor: {t[-1][0]!r}"
        )
    parts = []
    for k, t in enumerate(rate_tables, 1):
        p = build_rows(t, eff, source)
        p.insert(0, "table_no", k)
        parts.append(p.drop_duplicates(["amount_band", "tenor_label"], keep="first"))
    df = pd.concat(parts, ignore_index=True)
    if df.empty:
        sys.exit("The table was found but no rates could be read from it.")
    wide = pd.concat(
        [pd.DataFrame(t[1:], columns=[str(c) or f"col{j}" for j, c in enumerate(t[0])]).assign(table_no=k) for k, t in enumerate(rate_tables, 1)],
        ignore_index=True,
    )
    wide.insert(0, "table_no", wide.pop("table_no"))

    unread = df[df.tenor_min_days.isna() | df.amount_min_cr.isna()]
    info = pd.DataFrame(
        [
            ("Source page", source),
            ("Run date", datetime.now().strftime("%d-%b-%Y %H:%M")),
            ("Effective date found on page", eff or "NOT FOUND - check the page"),
            ("Button clicked", clicked or "none"),
            ("Rows saved", len(df)),
            ("Tenors", df.tenor_label.nunique()),
            ("Amount bands", df.amount_band.nunique()),
            ("Rows with unreadable tenor/band", len(unread)),
            ("Status", "proxy = general HDFC page, not a separate corporate sheet. Do not quote to a client."),
        ],
        columns=["Item", "Value"],
    )

    # ---- coverage check, one block per table (the page can hold several different rate cards)
    cover = []
    for k, g in df.groupby("table_no"):
        grid = g.pivot_table(index="tenor_label", columns="amount_band", values="rate_pct", aggfunc="first", sort=False)
        gaps = int(grid.isna().sum().sum())
        sh = int(g.tenor_min_days.min())
        cover.append(
            f"Table {k}: {grid.shape[0]} tenors x {grid.shape[1]} amount bands, shortest tenor {sh}d, longest {int(g.tenor_max_days.max())}d, blank cells {gaps}"
            + (
                "   <-- starts after 7 days: shorter tenors missing?"
                if sh > 7 and int(df.tenor_min_days.min()) > 7
                else ("   (short tenors are in another table)" if sh > 7 else "")
            )
        )
        for t_, row in grid.iterrows():
            e = [b_ for b_, v in row.items() if pd.isna(v)]
            if e:
                cover.append(f"   Table {k} blank for '{t_}': {', '.join(e)}")
    cover.append("Tables can hold different rate cards (different values for the same band/tenor). Use the table_no column; do not mix them.")
    info = pd.concat([info, pd.DataFrame([("Coverage check", c) for c in cover], columns=["Item", "Value"])], ignore_index=True)

    xlsx = out_dir / f"hdfc_fd_rates_{stamp}.xlsx"
    with pd.ExcelWriter(xlsx, engine="openpyxl") as w:
        df.to_excel(w, sheet_name="Rates", index=False)
        wide.to_excel(w, sheet_name="Rate card", index=False)
        info.to_excel(w, sheet_name="Run info", index=False)
        for ws in w.book.worksheets:
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = min(max(len(str(c.value or "")) for c in col) + 3, 60)
            ws.freeze_panes = "A2"
    print(f"\nSaved {len(df)} rates  ->  {xlsx.resolve()}")
    print(f"Effective date on page: {eff or 'NOT FOUND'}   (if this equals today's date it may just be the page's 'as on today' text - check the page)")
    print("Coverage check:")
    [print("  " + c) for c in cover]
    if len(unread):
        print(f"Warning: {len(unread)} rows have a tenor/band label the script could not convert to numbers (raw labels are kept).")
    if png:
        print(f"Screenshot (proof): {png.resolve()}")


if __name__ == "__main__":
    main()
