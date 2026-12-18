#!/usr/bin/env python3
"""
Sber India corporate FD rates  ->  Excel      (same output layout as the HDFC and ICICI scripts)
================================================================================================
Page : https://sber.bank.in/bank-services/fixed-deposit-for-corporate-clients
       -> table: Tenor | Less than INR 3 crore | INR 3 crore and above (two amount slabs), confirmed by the business on 16-Dec-2026.
       The tariffs page (SBER_RATE_URL) can be read too: there only the table of the accordion "Fixed Deposit Rates" is used.

Run (on the Sber laptop):
    python sber_fd_rates_to_excel.py --channel msedge --headed
    python sber_fd_rates_to_excel.py --channel chrome --headed
    python sber_fd_rates_to_excel.py --cdp http://localhost:9222        # read a tab you already opened (browser started with --remote-debugging-port=9222)
    python sber_fd_rates_to_excel.py --html saved_page.html             # parse a saved page, no browser (open the accordion before saving)

Output (next to the script, or --out-dir):
    sber_fd_rates_<YYYY-MM-DD>.xlsx   sheets: Rates (one row per band x tenor), Rate card (as on the website), Run info
    sber_page_<date>.png / .html / _text.txt   proof of what the browser saw
Nothing is sent anywhere. It only reads Sber's public tariff page.
"""

import argparse
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

# Which Sberbank page is the rate source is a business decision, so it is a setting (SBER_RATE_URL in .env), not hard-coded:
#   corporate FD page (default): https://sber.bank.in/bank-services/fixed-deposit-for-corporate-clients  (two amount categories)
#   tariffs page               : https://sber.bank.in/customer-information/tariffs-and-conditions
# Both show a "Tenor | amount band ..." table, which the generic reader below handles. Run src/tools/diagnose_sber.py on the Sber network first.
URL = os.environ.get("SBER_RATE_URL", "").strip() or "https://sber.bank.in/bank-services/fixed-deposit-for-corporate-clients"
ACCORDION = "Fixed Deposit Rates"
BIG = 10**9
TENOR_CELL = re.compile(r"\b(day|days|month|months|year|years)\b", re.I)


# --------------------------------------------------------------------------- parsing helpers (same rules as the other scripts)
def tenor_days(token, upper):
    t = token.strip().lower().replace(" ", "")
    excl = t.startswith("<")
    t = t.lstrip("<>=")
    parts = re.findall(r"(\d+)\s*(y|m|d)", t)
    if not parts:
        return None
    days = sum(int(n) * {"y": 365, "m": 30, "d": 1}[u] for n, u in parts)
    return days - 1 if (upper and excl) else days


def norm_tenor(label):
    """'07 - 14 Days' -> '07-14d'   '241 Days to less than 1 Year' -> '241d-<1y'   '1 Year to less than 2 Years' -> '1y-<2y'"""
    s = str(label).replace("\xa0", " ").strip().lower().replace("–", "-").replace("—", "-").replace("less than", "<")
    s = re.sub(r"\s*(?:<=|≤)\s*", "-", s)
    s = re.sub(r"\s+to\s+", "-", s)
    s = re.sub(r"\b(?:days?)\b", "d", s)
    s = re.sub(r"\b(?:months?|mths?)\b", "m", s)
    s = re.sub(r"\b(?:years?|yrs?)\b", "y", s)
    return re.sub(r"\s+", "", s)


def parse_tenor(label):
    s = norm_tenor(label)
    if "-" not in s:
        d = tenor_days(s, False)
        return (d, d)
    lo, hi = s.split("-", 1)
    m = re.fullmatch(r"\d+([ymd])", hi)
    if re.fullmatch(r"\d+", lo) and m:
        lo += m.group(1)
    return tenor_days(lo, False), tenor_days(hi, True)


def parse_band(label):
    """'Less than INR 3 crore' -> (0, 3).  'INR 3 crore to less than INR 10 crore' -> (3, 10).  'INR 100 crore and above' -> (100, BIG).  Values in crore."""
    s = str(label).lower().replace("–", "-").replace("—", "-").replace(",", "")
    scale = 0.01 if "lakh" in s and "crore" not in s else 1.0
    nums = [float(x) * scale for x in re.findall(r"\d+(?:\.\d+)?", s)]
    if not nums:
        return None, None
    if len(nums) >= 2:
        return nums[0], nums[1]
    if ("less than" in s or "<" in s or "below" in s or "upto" in s or "up to" in s) and not re.search(r"more than|above|and over|\+", s):
        return 0.0, nums[0]
    return nums[0], BIG


def parse_rate(cell):
    m = re.search(r"\d+(?:\.\d+)?", str(cell).replace(",", ""))
    return float(m.group()) if m else None


def find_effective(text):
    pat = re.compile(
        r"(?:effective|w\.?e\.?f\.?|with effect from|as (?:of|on)|applicable from)\W{0,12}"
        r"(\d{1,2}(?:st|nd|rd|th)?[-/ .](?:\d{1,2}|[A-Za-z]{3,9})[-/ .,]+\d{2,4}|[A-Za-z]{3,9}\.? \d{1,2},? \d{4})",
        re.I,
    )
    found = []
    for m in pat.finditer(text or ""):
        raw = re.sub(r"(?<=\d)(?:st|nd|rd|th)", "", m.group(1), flags=re.I)
        d = pd.to_datetime(raw, dayfirst=True, errors="coerce")
        if pd.notna(d) and 2000 <= d.year <= 2100 and d <= pd.Timestamp.today() + pd.Timedelta(days=2):
            found.append(d.date().isoformat())
    return max(found) if found else ""


def clean(tables):
    return [[[re.sub(r"\s+", " ", str(c).replace("\xa0", " ")).strip() for c in r] for r in t] for t in tables]


def is_band(cell):
    return bool(re.search(r"crore|lakh|\bcr\b", cell, re.I)) and bool(re.search(r"\d", cell))


def is_tenor(cell):
    return bool(TENOR_CELL.search(cell)) and bool(re.search(r"\d", cell)) and "%" not in cell and not is_band(cell) and len(cell) < 60


def tables_to_card(tables):
    """The FD table: a header row with 'Tenor' + amount bands, then one row per tenor. Returns (bands, [(tenor, [rate or None, ...])])."""
    best = None
    for t in clean(tables):
        for i, row in enumerate(t):
            bands = [c for c in row if is_band(c)]
            if len(bands) >= 1 and any(re.fullmatch(r"(?i)tenor|tenure|period", c) for c in row[:2]):
                body = []
                for r in t[i + 1 :]:
                    if r and is_tenor(r[0]):
                        rates = [parse_rate(c) if "%" in c or re.fullmatch(r"\s*\d+(?:\.\d+)?\s*", c) else None for c in r[1 : 1 + len(bands)]]
                        rates += [None] * (len(bands) - len(rates))
                        body.append((r[0], rates))
                if body and (best is None or len(body) * len(bands) > len(best[1]) * len(best[0])):
                    best = (bands, body)
                break
    return best


def text_to_card(text):
    """Fallback for a div/grid layout: header lines that mention INR ... crore, then 'tenor line' followed by one % line per band."""
    lines = [re.sub(r"\s+", " ", line.replace("\xa0", " ")).strip() for line in str(text).splitlines()]
    lines = [line for line in lines if line]
    hdr = next((i for i, line in enumerate(lines) if re.fullmatch(r"(?i)tenor|tenure", line)), None)
    if hdr is None:
        return None
    bands, j = [], hdr + 1
    while j < len(lines) and (is_band(lines[j]) or lines[j].lower() in ("inr", "crore", "to", "less than")) and len(bands) < 20:
        if is_band(lines[j]):
            bands.append(lines[j])
        j += 1
    if not bands:
        return None
    body = []
    while j < len(lines):
        if is_tenor(lines[j]):
            rates, k = [], j + 1
            while k < len(lines) and len(rates) < len(bands) and "%" in lines[k]:
                rates.append(parse_rate(lines[k]))
                k += 1
            if len(rates) == len(bands):
                body.append((lines[j], rates))
                j = k
                continue
            if not body and not rates:
                j += 1
                continue
            break
        if body and "%" not in lines[j]:
            break
        j += 1
    return (bands, body) if body else None


def to_rows(card, effective, url):
    bands, body = card
    rows = []
    for tenor, rates in body:
        t_lo, t_hi = parse_tenor(tenor)
        for band, rate in zip(bands, rates):
            if rate is None:
                continue
            a_lo, a_hi = parse_band(band)
            rows.append(
                dict(
                    source_id="sber_fd",
                    bank="Sberbank",
                    product="corporate_fd",
                    status="official_tariff",
                    effective=effective,
                    amount_band=band,
                    tenor_label=tenor,
                    amount_min_cr=a_lo,
                    amount_max_cr=a_hi,
                    tenor_min_days=t_lo,
                    tenor_max_days=t_hi,
                    rate_pct=rate,
                    source_url=url,
                )
            )
    return rows


# --------------------------------------------------------------------------- reading the page
JS_TABLES = """() => [...document.querySelectorAll('table')].map(t =>
    [...t.querySelectorAll('tr')].map(r => [...r.querySelectorAll('th,td')].map(c => c.innerText.trim())))"""
JS_SECTION_TABLES = """(title) => {
  // the heading of the section, then the smallest element around it that also contains a table: only that section is read
  const want = title.trim().toLowerCase();
  const heads = [...document.querySelectorAll('button,h1,h2,h3,h4,h5,summary,a,span,div,p')]
    .filter(e => (e.innerText || '').trim().toLowerCase() === want);
  for (const h of heads) {
    let box = h.parentElement;
    for (let k = 0; box && k < 8; k++, box = box.parentElement) {
      const t = box.querySelectorAll('table,[role=table],[role=grid]');
      if (t.length) {
        return [...t].map(x => x.matches('table')
          ? [...x.querySelectorAll('tr')].map(r => [...r.querySelectorAll('th,td')].map(c => c.innerText.trim()))
          : [...x.querySelectorAll('[role=row]')].map(r => [...r.querySelectorAll('[role=columnheader],[role=cell],[role=gridcell]')].map(c => c.innerText.trim())));
      }
    }
  }
  return [];
}"""
JS_ROLE_TABLES = """() => [...document.querySelectorAll('[role=table],[role=grid]')].map(t =>
    [...t.querySelectorAll('[role=row]')].map(r => [...r.querySelectorAll('[role=columnheader],[role=cell],[role=gridcell]')].map(c => c.innerText.trim())))"""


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
            elif tag in ("br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4"):
                s.txt.append("\n")

        def handle_data(s, d):
            if s.cell is not None:
                s.cell.append(d)
            s.txt.append(d)

        def handle_endtag(s, tag):
            if tag in ("td", "th") and s.cell is not None:
                s.row.append("".join(s.cell).strip())
                s.cell = None
                s.txt.append("\n")
            elif tag == "tr" and s.row is not None:
                s.cur.append(s.row)
                s.row = None
            elif tag == "table" and s.cur is not None:
                s.tabs.append(s.cur)
                s.cur = None

    p = P()
    p.feed(html)
    return p.tabs, "".join(p.txt)


def section_card_from_html(html, title=None):
    """A saved page: only the first rate table after the 'Fixed Deposit Rates' heading (None if the heading is not there)."""
    title = title or ACCORDION
    i = html.lower().find(title.lower())
    if i < 0:
        return None
    return tables_to_card(tables_from_html(html[i:])[0][:1]) or tables_to_card(tables_from_html(html[i:])[0])


def read_card(page, section_only=False):
    # 1) only the 'Fixed Deposit Rates' section; 2) if that section cannot be found, every table on the page (old behaviour)
    scoped = []
    for f in page.frames:
        try:
            scoped += f.evaluate(JS_SECTION_TABLES, ACCORDION)
        except Exception:
            pass
    card = tables_to_card(scoped)
    if card is not None:
        return card, f"'{ACCORDION}' section", len(scoped)
    if section_only:  # the section may still be closed: open it before falling back to other tables
        return None, "nothing", len(scoped)
    tables = []
    for f in page.frames:
        for js in (JS_TABLES, JS_ROLE_TABLES):
            try:
                tables += f.evaluate(js)
            except Exception:
                pass
    card = tables_to_card(tables)
    how = "table"
    if card is None:
        card = text_to_card("\n".join(f.inner_text("body") for f in page.frames if f.url != "about:blank"))
        how = "page text"
    return card, how, len(tables)


def fetch_with_browser(url, headed, channel, out_dir, stamp, cdp=""):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        if cdp:
            browser = p.chromium.connect_over_cdp(cdp)
            pages = [pg for c in browser.contexts for pg in c.pages]
            page = next((pg for pg in pages if "sber.bank.in" in pg.url), pages[0] if pages else None)
            if page is None:
                sys.exit("No open tab found. Open the Sber tariffs page first.")
            print(f"  using your open tab: {page.url}")
        else:
            browser = None
            for ch in ([channel] if channel else []) + [None]:
                try:
                    browser = p.chromium.launch(headless=not headed, **({"channel": ch} if ch else {}))
                    break
                except Exception as e:
                    print(f"  could not start browser ({ch or 'chromium'}): {str(e).splitlines()[0]}")
            if browser is None:
                sys.exit("No browser available. Run:  playwright install chromium   or use  --channel msedge / chrome")
            page = browser.new_context(viewport={"width": 1500, "height": 1000}).new_page()
            page.goto(url, wait_until="load", timeout=90000)
            try:
                page.wait_for_load_state("networkidle", timeout=10000)
            except Exception:
                pass
        page.wait_for_timeout(3000)
        # tariffs page: only its 'Fixed Deposit Rates' section (it may still be closed). Corporate FD page: its one rate table is already visible
        card, how, ntab = read_card(page, section_only="tariffs" in page.url)
        if card is None:
            loc = page.get_by_text(re.compile(r"^\s*" + re.escape(ACCORDION) + r"\s*$", re.I))
            if not loc.count():
                loc = page.get_by_text(ACCORDION)
            print(f"  '{ACCORDION}' elements found: {loc.count()}")
            try:
                loc.first.scroll_into_view_if_needed(timeout=8000)
                loc.first.click(timeout=8000)
                page.wait_for_timeout(2500)
            except Exception as e:
                print(f"  could not open the accordion: {str(e).splitlines()[0]}")
            card, how, ntab = read_card(page)
        print(f"  <table> / role=table elements: {ntab}   table read from: {how if card else 'nothing'}")
        # scroll the table sideways in case the right-hand columns are rendered lazily
        text = "\n".join(f.inner_text("body") for f in page.frames if f.url != "about:blank")
        html = page.content()
        png = out_dir / f"sber_page_{stamp}.png"
        try:
            page.screenshot(path=str(png), full_page=True)
        except Exception:
            png = None
        if card is None:
            (out_dir / f"sber_page_{stamp}_text.txt").write_text(text, encoding="utf-8")
            print("\n  DIAGNOSTIC - nothing readable. Lines mentioning days/years/%/crore:")
            n = 0
            for ln in text.splitlines():
                if re.search(r"(?i)days?|years?|%|crore", ln) and n < 40:
                    print("    |", re.sub(r"\s+", " ", ln)[:110])
                    n += 1
            print(f"  page text saved: sber_page_{stamp}_text.txt")
        if not cdp:
            browser.close()
    return card, text, html, png


# --------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Read Sber India FD rates from the tariff page and save to Excel")
    ap.add_argument("--url", default=URL)
    ap.add_argument("--html", help="parse this saved .html file instead of opening the website")
    ap.add_argument("--out-dir", default=".")
    ap.add_argument("--headed", action="store_true", help="show the browser window")
    ap.add_argument("--cdp", default="", help="read the tab you already opened, e.g. http://localhost:9222")
    ap.add_argument("--channel", default="", help="msedge or chrome to use the installed browser")
    a = ap.parse_args()

    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d")
    png = None
    if a.html:
        html = Path(a.html).read_text(encoding="utf-8", errors="ignore")
        tables, text = tables_from_html(html)
        card = section_card_from_html(html) or tables_to_card(tables) or text_to_card(text)
        source = a.html
    else:
        print(f"Opening {a.url} ...")
        card, text, html, png = fetch_with_browser(a.url, a.headed, a.channel, out_dir, stamp, a.cdp)
        (out_dir / f"sber_page_{stamp}.html").write_text(html, encoding="utf-8")
        source = a.url
    if card is None:
        sys.exit(
            "Could not find the FD rate table (a 'Tenor' header with INR ... crore columns).\n"
            "Open the saved sber_page_*.png / _text.txt / .html, make sure the 'Fixed Deposit Rates' section is open, then re-run with --headed."
        )

    bands, body = card
    eff = find_effective(text)
    df = pd.DataFrame(to_rows(card, eff, source))
    if df.empty:
        sys.exit("The table was found but no rates could be read from it.")
    wide = pd.DataFrame([[t] + [("" if r is None else f"{r:.2f}%") for r in rates] for t, rates in body], columns=["Tenor"] + bands)

    blanks = [(t, b) for t, rates in body for b, r in zip(bands, rates) if r is None]
    unread = df[df.tenor_min_days.isna() | df.amount_min_cr.isna()]
    cover = [
        f"{len(body)} tenors x {len(bands)} amount bands = {len(body) * len(bands)} cells, {len(df)} rates read, {len(blanks)} blank",
        f"Tenors: {body[0][0]!r} ... {body[-1][0]!r}",
        "Bands: " + " | ".join(bands),
    ]
    cover += [f"   blank: '{t}' / '{b}'" for t, b in blanks]
    note = re.search(r"[^.\n]*(?:sole discretion|bulk deposits?)[^.\n]*", text or "", re.I)
    info = pd.DataFrame(
        [
            ("Source page", source),
            ("Run date", datetime.now().strftime("%d-%b-%Y %H:%M")),
            ("Effective date found on page", eff or "NOT FOUND - the tariff page may not print one; confirm with the Sber tariff owner"),
            ("Rows saved", len(df)),
            ("Tenors", df.tenor_label.nunique()),
            ("Amount bands", df.amount_band.nunique()),
            ("Rows with unreadable tenor/band", len(unread)),
            ("Page note", note.group(0).strip() if note else ""),
            ("Status", "Sber's own published tariff. Rates are per annum (p.a.) unless the page states otherwise - confirm the wording on the page."),
        ]
        + [("Coverage check", c) for c in cover],
        columns=["Item", "Value"],
    )

    xlsx = out_dir / f"sber_fd_rates_{stamp}.xlsx"
    with pd.ExcelWriter(xlsx, engine="openpyxl") as w:
        df.to_excel(w, sheet_name="Rates", index=False)
        wide.to_excel(w, sheet_name="Rate card", index=False)
        info.to_excel(w, sheet_name="Run info", index=False)
        for ws in w.book.worksheets:
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = min(max(len(str(c.value or "")) for c in col) + 3, 60)
            ws.freeze_panes = "A2"
    print(f"\nSaved {len(df)} rates  ->  {xlsx.resolve()}")
    print(f"Effective date on page: {eff or 'NOT FOUND'}")
    print("Coverage check:")
    [print("  " + c) for c in cover]
    print("\nRate card as read:")
    print(wide.to_string(index=False))
    if png:
        print(f"\nScreenshot (proof): {png.resolve()}")


if __name__ == "__main__":
    main()
