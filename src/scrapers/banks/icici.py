#!/usr/bin/env python3
"""
ICICI Bank FD rates  ->  Excel      (same output layout as the HDFC and Sber scripts)
==============================================================================================
Page : https://www.icici.bank.in/business-banking/fixed-deposit/fd-interest-rates   (official CORPORATE FD rates)
       (the personal-banking page https://www.icici.bank.in/personal-banking/deposits/fixed-deposit/fd-interest-rates still works: --url ...)
Corporate page: ONE rate table with AMOUNT TABS (Less than 3 Cr, 3-<5, 5-<5.10, 5.10-<24.90, 24.90-<25, 25-<100, 100-<250, 250-<500,
More than 500 Cr). Below 3 Cr the table is 'Tenure | Callable FD'; from 3 Cr it is 'Callable FD | Tenure | Non Callable FD'.
Corporate rates have no senior-citizen column: they are saved as citizen = general.
Personal page: Tenure x General citizen / Senior citizen, with a "With / Without premature withdrawal" switch - also understood.
The script clicks every amount tab (and the switch, if it can find it) and saves what it sees.

Run (Sber laptop):
    python icici_fd_rates_to_excel.py --channel msedge --headed
    python icici_fd_rates_to_excel.py --cdp http://localhost:9222      # read a tab you opened yourself
    python icici_fd_rates_to_excel.py --text page_text.txt             # parse text copied/saved from the page (no browser)
    python icici_fd_rates_to_excel.py --html saved_page.html           # parse a saved page (only the tab that was showing)

Output: icici_fd_rates_<date>.xlsx (Rates, Rate card, Run info) + icici_page_<date>.png / .html / _text.txt as proof.
"""

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

URL = "https://www.icici.bank.in/business-banking/fixed-deposit/fd-interest-rates"  # must match config/banks.yaml (a test checks it)
BIG = 10**9
TAB_RE = re.compile(r"^((less|more) than.*cr\.?|[\d.]+\s*-\s*<?\s*[\d.]+\s*cr\.?)$", re.I)
FALLBACK_TABS = [
    "Less than ₹3 Cr.",
    "3 - < 5 Cr.",
    "5 - < 5.10 Cr.",
    "5.10 - < 24.90 Cr.",
    "24.90 - < 25 Cr.",
    "25 - < 100 Cr.",
    "100 - < 250 Cr.",
    "250 - < 500 Cr.",
    "More than 500 Cr.",
]
TENOR_CELL = re.compile(r"\b(day|days|month|months|year|years)\b", re.I)
SAVER = re.compile(r"^\d+\s*Y\s*\(Tax Saver FD\)", re.I)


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
    s = str(label).replace("\xa0", " ").strip().lower().replace("–", "-").replace("—", "-").replace("less than", "<")
    s = re.sub(r"\s*(?:<=|≤)\s*", "-", s)
    s = re.sub(r"\s+to\s+", "-", s)
    s = re.sub(r"\b(?:days?)\b", "d", s)
    s = re.sub(r"\b(?:months?|mths?)\b", "m", s)
    s = re.sub(r"\b(?:years?|yrs?)\b", "y", s)
    return re.sub(r"\s+", "", s)


def parse_tenor(label):
    if SAVER.match(str(label).strip()):
        return 1825, 1825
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
    """'3 - < 5 Cr.' -> (3, 5).  'Less than ₹3 Cr.' -> (0, 3).  'More than 500 Cr.' -> (500, BIG).  'Popular FD Rates' -> (None, None)."""
    s = str(label).lower().replace("–", "-").replace("—", "-").replace(",", "")
    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", s)]
    if not nums:
        return None, None
    if len(nums) >= 2:
        return nums[0], nums[1]
    if "less than" in s or "<" in s:
        return 0.0, nums[0]
    return nums[0], BIG


def parse_rate(cell):
    m = re.search(r"\d+(?:\.\d+)?", str(cell).replace(",", ""))
    return float(m.group()) if m else None


def find_effective(text):
    pat = re.compile(
        r"(?:effective|w\.?e\.?f\.?|with effect from|as (?:of|on))\W{0,12}"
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


def is_tenor(s):
    s = s.strip()
    if SAVER.match(s):
        return True
    return (
        bool(TENOR_CELL.search(s))
        and bool(re.search(r"\d", s))
        and "%" not in s
        and not re.search(r"(?i)crore|\bcr\b|₹|for tenure|duration|maturity", s)
        and len(s) < 45
    )


def clean_lines(text):
    return [re.sub(r"\s+", " ", line.replace("\xa0", " ")).strip() for line in str(text).splitlines()]


def table_state(text):
    """'callable' = with premature withdrawal facility, 'noncallable' = without."""
    m = re.search(r"(?i)\b(with|without)\s+premature withdrawal facility", text or "")
    return ("noncallable" if m and m.group(1).lower() == "without" else "callable"), bool(m)


def column_slot(header_text):
    """Header text of one rate column -> 'callable_general' / 'noncallable_senior' / '?_general' (product unknown: decided by the switch)."""
    h = header_text.lower()
    prod = "noncallable" if re.search(r"without premature|non[- ]?callable", h) else "callable" if re.search(r"with premature|\bcallable", h) else "?"
    who = "senior" if "senior" in h else "general" if "general" in h else None
    if who is None and prod != "?":
        who = "general"  # corporate page: one rate per product ('Callable FD' / 'Non Callable FD'), no senior rates
    return f"{prod}_{who}" if who else None


def region_rows(text):
    """Fallback when the page has no <table>: rate rows from the page TEXT, only between the 'Tenure' header (after the amount tabs) and the
    'FD with premature withdrawal option' notes, so the calculator, penalty table and FAQs are never read ('HIGHEST' labels are ignored).
    Two layouts are understood, and anything that does not add up exactly is REFUSED (empty result) instead of guessed:
      side by side : [with: general senior]  tenure  [without: general senior]   (header 'With ... Tenure ... Without ...')
      one product  : tenure  general  senior                                        (product taken from the switch)"""
    lines = [line for line in clean_lines(text) if line]
    tab_idx = [i for i, line in enumerate(lines) if TAB_RE.match(line)]
    start = next((i for i, line in enumerate(lines) if re.fullmatch(r"(?i)tenure", line) and (not tab_idx or i > tab_idx[0])), None)
    if start is None:
        return [], ""
    end = next(
        (
            i
            for i in range(start + 1, len(lines))
            if re.match(r"(?i)(fd with premature|fd without premature|icici bank fd interest rates$|penalty on premature)", lines[i])
        ),
        len(lines),
    )
    head_from = max(0, start - 3)
    seg = lines[start + 1 : end]
    heading = " ".join(lines[head_from : start + 6])
    tokens = [("T", line) if is_tenor(line) else ("R", parse_rate(line)) for line in seg if is_tenor(line) or "%" in line]
    tenors = [i for i, (k, _) in enumerate(tokens) if k == "T"]
    if not tenors:
        return [], heading
    side_by_side = bool(re.search(r"(?i)with premature.*tenure.*without premature", " ".join(lines[head_from : start + 2])))
    rows = []
    if side_by_side:
        if sum(1 for k, _ in tokens if k == "R") != 4 * len(tenors):
            return [], heading  # does not add up: refuse
        for i in tenors:
            before, after = tokens[i - 2 : i], tokens[i + 1 : i + 3]
            if len(before) != 2 or len(after) != 2 or any(k != "R" for k, _ in before + after):
                return [], heading
            rows.append(
                (
                    tokens[i][1],
                    {"callable_general": before[0][1], "callable_senior": before[1][1], "noncallable_general": after[0][1], "noncallable_senior": after[1][1]},
                )
            )
        return rows, heading
    for n, i in enumerate(tenors):
        nxt = tenors[n + 1] if n + 1 < len(tenors) else len(tokens)
        rates = [v for k, v in tokens[i + 1 : nxt] if k == "R"]
        if len(rates) != 2:
            return [], heading  # not the simple 'tenure general senior' layout: refuse
        rows.append((tokens[i][1], {"?_general": rates[0], "?_senior": rates[1]}))
    return rows, heading


def table_rows(tables):
    """Rate rows from real <table> markup. Each rate is labelled by ITS OWN COLUMN HEADER ('With / Without premature withdrawal facility'
    x 'General / Senior citizen'), so the tenor column may sit anywhere (ICICI now puts it in the middle). Header cells are expected to be
    repeated over their colspan (JS_TABLES and tables_from_html do that). -> ([(tenor, {slot: rate})], heading text)"""
    for t in tables:
        t = [[re.sub(r"\s+", " ", str(c).replace("\xa0", " ")).strip() for c in r] for r in t]
        first = next((i for i, r in enumerate(t) if any(is_tenor(c) for c in r)), None)
        if first is None or first == 0:
            continue
        head_rows = t[:first]
        head = " ".join(" ".join(r) for r in head_rows).lower()
        if not re.search(r"general|senior|callable", head) or re.search(r"tenure of deposit|penal", head):
            continue  # the rate table only - never the premature-withdrawal penalty table
        width = max(len(r) for r in t)
        labels = [" ".join(r[c] for r in head_rows if c < len(r)) for c in range(width)]
        slots = [column_slot(label) for label in labels]
        if not any(slots):
            continue
        rows = []
        for r in t[first:]:
            ti = next((i for i, c in enumerate(r) if is_tenor(c)), None)
            if ti is None:
                continue
            vals = {slots[c]: parse_rate(v) for c, v in enumerate(r) if c != ti and c < len(slots) and slots[c] and "%" in v}
            if vals:
                rows.append((r[ti], vals))
        if rows:
            return rows, " ".join(" ".join(r) for r in head_rows)
    return [], ""


def to_rows(band, state, rows, effective, url):
    a_lo, a_hi = parse_band(band)
    out = []
    for tenor, rates in rows:
        if "business-banking" in str(url) and SAVER.match(str(tenor).strip()):
            continue  # 5Y Tax Saver FD is for individuals (80C), not a corporate deposit
        t_lo, t_hi = parse_tenor(tenor)
        for slot, rate in rates.items():  # slot = 'callable_general' ... ; '?' = product shown by the switch
            if rate is None:
                continue
            prod, who = slot.split("_")
            prod = state if prod == "?" else prod
            out.append(
                dict(
                    source_id=f"icici_{prod}",
                    bank="ICICI",
                    product=prod,
                    citizen=who,
                    status="current_table",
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
    return out


# --------------------------------------------------------------------------- reading the page
JS_TABLES = """() => [...document.querySelectorAll('table')].map(t =>
    [...t.querySelectorAll('tr')].map(r => [...r.querySelectorAll('th,td')].flatMap(c => Array(Math.max(1, c.colSpan || 1)).fill(c.innerText.trim()))))"""
JS_TABS = """() => [...new Set([...document.querySelectorAll('button,a,li,div,span,label')]
    .filter(e => e.offsetParent !== null && e.children.length <= 1)
    .map(e => e.innerText.trim().replace(/\\s+/g, ' ')).filter(t => t.length > 3 && t.length < 30))]"""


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
                try:
                    s.span = max(1, int(dict(a).get("colspan") or 1))
                except ValueError:
                    s.span = 1
            elif tag in ("br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4"):
                s.txt.append("\n")

        def handle_data(s, d):
            if s.cell is not None:
                s.cell.append(d)
            s.txt.append(d)

        def handle_endtag(s, tag):
            if tag in ("td", "th") and s.cell is not None:
                s.row += ["".join(s.cell).strip()] * s.span
                s.cell = None
                s.txt.append("\n")  # repeated over colspan
            elif tag == "tr" and s.row is not None:
                s.cur.append(s.row)
                s.row = None
            elif tag == "table" and s.cur is not None:
                s.tabs.append(s.cur)
                s.cur = None

    p = P()
    p.feed(html)
    return p.tabs, "".join(p.txt)


def page_text(page):
    return "\n".join(f.inner_text("body") for f in page.frames if f.url != "about:blank")


def read_view(page):
    tables = []
    for f in page.frames:
        try:
            tables += f.evaluate(JS_TABLES)
        except Exception:
            pass
    txt = page_text(page)
    rows, head = table_rows(tables)
    how = "table"
    if not rows:
        rows, head = region_rows(txt)
        how = "page text"
    return rows, how, table_state(txt)


def click_text(page, label, last=False):
    loc = page.get_by_text(re.compile(r"^\s*" + re.escape(label) + r"\s*$", re.I))
    if not loc.count():
        return False
    el = loc.last if last else loc.first
    el.scroll_into_view_if_needed(timeout=5000)
    el.click(timeout=8000)
    page.wait_for_timeout(1500)
    return True


def fetch_with_browser(url, headed, channel, out_dir, stamp, cdp=""):
    from playwright.sync_api import sync_playwright

    views = []  # (band, state, rows)
    with sync_playwright() as p:
        if cdp:
            browser = p.chromium.connect_over_cdp(cdp)
            pages = [pg for c in browser.contexts for pg in c.pages]
            page = next((pg for pg in pages if "icici" in pg.url), pages[0] if pages else None)
            if page is None:
                sys.exit("No open tab found. Open the ICICI FD rates page first.")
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
                sys.exit("No browser available. Run:  playwright install chromium   or use  --channel msedge")
            page = browser.new_context(viewport={"width": 1500, "height": 1000}).new_page()
            page.goto(url, wait_until="load", timeout=90000)
            try:
                page.wait_for_load_state("networkidle", timeout=10000)
            except Exception:
                pass
        page.wait_for_timeout(3000)
        for _ in range(5):
            page.mouse.wheel(0, 1000)
            page.wait_for_timeout(400)
        txt0 = page_text(page)
        if re.search(r"403|request could not be satisfied|access denied", txt0[:800], re.I):
            print(
                "\n  The website refused this browser (403). On the Sber network that can be a country block - ask IT, or use --text / --html from another machine."
            )
        tabs = [t for t in page.evaluate(JS_TABS) if TAB_RE.match(t)]
        tabs = list(dict.fromkeys(tabs))
        print(f"  amount tabs found by pattern: {tabs}")
        for t in FALLBACK_TABS:
            if t not in tabs:
                tabs.append(t)
        for tab in tabs:
            try:
                if not click_text(page, tab):
                    print(f"  tab '{tab}' not on this page - skipped")
                    continue
            except Exception as e:
                print(f"  tab '{tab}' not clickable ({str(e).splitlines()[0][:60]}) - skipped")
                continue
            rows, how, (state, _) = read_view(page)
            print(f"    {tab!r}: {len(rows)} tenor rows ({how}), switch shows: {state}")
            views.append((tab, state, rows))
            if any(not s.startswith("?") for _, vals in rows for s in vals):
                continue  # the table already labels callable / non-callable columns: no switch needed
            # the with/without premature-withdrawal switch (the one under the tabs, i.e. the LAST such element on the page)
            try:
                other, label = (
                    ("noncallable", "Without premature withdrawal facility") if state == "callable" else ("callable", "With premature withdrawal facility")
                )
                for lab in (label, label.replace(" facility", "")):
                    if click_text(page, lab, last=True):
                        r2, how2, (st2, found) = read_view(page)
                        if found and st2 == other and r2:
                            print(f"       switch -> {st2}: {len(r2)} rows")
                            views.append((tab, st2, r2))
                        click_text(page, "With premature withdrawal facility" if state == "callable" else "Without premature withdrawal facility", last=True)
                        break
            except Exception:
                pass
        text = page_text(page)
        html = page.content()
        png = out_dir / f"icici_page_{stamp}.png"
        try:
            page.screenshot(path=str(png), full_page=True)
        except Exception:
            png = None
        (out_dir / f"icici_page_{stamp}_text.txt").write_text(text, encoding="utf-8")
        if not any(v[2] for v in views):
            print("\n  DIAGNOSTIC - nothing readable. Lines mentioning days/years/%:")
            n = 0
            for ln in text.splitlines():
                if re.search(r"(?i)days?|years?|%", ln) and n < 40:
                    print("    |", re.sub(r"\s+", " ", ln)[:110])
                    n += 1
        if not cdp:
            browser.close()
    return views, text, html, png


# --------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Read ICICI FD rates (all amount tabs) and save to Excel")
    ap.add_argument("--url", default=URL)
    ap.add_argument("--html", help="parse this saved .html file")
    ap.add_argument("--text", help="parse this text file (page text copied/saved from the browser)")
    ap.add_argument("--out-dir", default=".")
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--cdp", default="")
    ap.add_argument("--channel", default="", help="msedge or chrome")
    a = ap.parse_args()

    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d")
    png = None
    if a.text or a.html:
        src = a.text or a.html
        raw = Path(src).read_text(encoding="utf-8", errors="ignore")
        if a.html:
            tables, text = tables_from_html(raw)
            rows, _ = table_rows(tables)
            if not rows:
                rows, _ = region_rows(text)
        else:
            text = raw
            rows, _ = region_rows(text)
        band = next((line for line in clean_lines(text) if TAB_RE.match(line)), "Popular FD Rates")
        views = [("Popular FD Rates (as saved - tab not known)", table_state(text)[0], rows)]
        source = src
    else:
        print(f"Opening {a.url} ...")
        views, text, html, png = fetch_with_browser(a.url, a.headed, a.channel, out_dir, stamp, a.cdp)
        (out_dir / f"icici_page_{stamp}.html").write_text(html, encoding="utf-8")
        source = a.url

    eff = find_effective(text)
    rows = []
    for band, state, rr in views:
        rows += to_rows(band, state, rr, eff, source)
    if not rows:
        sys.exit("No rate rows found. Open the saved icici_page_*.png / _text.txt / .html to see what the browser got, then re-run with --headed.")
    df = pd.DataFrame(rows)
    df = df.drop_duplicates(["amount_band", "tenor_label", "product", "citizen"], keep="first").reset_index(drop=True)

    sig = {}
    for band, state, rr in views:
        if rr:
            sig.setdefault((state, tuple((r[0], tuple(sorted(r[1].items()))) for r in rr)), []).append(band)
    cover = [f"{band} [{state}]: {len(rr)} tenor rows" + ("   <-- EMPTY" if not rr else "") for band, state, rr in views]
    cover += [
        "IDENTICAL rates under tabs: " + " | ".join(v) + "   (genuine, or the click did not change the table? check the screenshot)"
        for v in sig.values()
        if len(v) > 1
    ]
    nc = df[df["product"] == "noncallable"]
    cover.append(
        f"Non-callable rates read: {len(nc)} cells in {nc.amount_band.nunique()} amount bands (the page shows callable and non-callable side by side for amounts of 3 Cr and above)"
    )
    if nc.empty:
        cover.append("NO non-callable rates found - check the page / screenshot.")
    df["_o"] = df.amount_min_cr.fillna(-1)
    df = df.sort_values(["_o", "tenor_min_days", "tenor_max_days", "product", "citizen"], kind="stable").drop(columns="_o").reset_index(drop=True)
    for band, g in df.groupby("amount_band", sort=False):
        c = set(g[g["product"] == "callable"].tenor_label)
        n = set(g[g["product"] == "noncallable"].tenor_label)
        if n and (c - n):
            cover.append(f"{band}: tenor rows in 'callable' but not in 'noncallable': {sorted(c - n)}  (not on the page in that view, or a label differs)")
    wide = df.pivot_table(index=["amount_band", "tenor_label"], columns=["product", "citizen"], values="rate_pct", aggfunc="first", sort=False)
    wide.columns = [f"{p}_{c}" for p, c in wide.columns]
    order = pd.MultiIndex.from_frame(df.drop_duplicates(["amount_band", "tenor_label"])[["amount_band", "tenor_label"]])
    wide = wide.reindex(order).reset_index()
    info = pd.DataFrame(
        [
            ("Source page", source),
            ("Run date", datetime.now().strftime("%d-%b-%Y %H:%M")),
            ("Effective date found on page", eff or "NOT FOUND - check the page"),
            ("Rows saved", len(df)),
            ("Amount tabs read", len({b for b, _, r in views if r})),
            ("Tenors", df.tenor_label.nunique()),
            ("Rows with unreadable tenor/band", int((df.tenor_min_days.isna()).sum())),
            (
                "Status",
                "Official ICICI Corporate FD page (business banking). callable = with premature withdrawal, noncallable = without."
                if "business-banking" in str(source)
                else "Public ICICI FD page. callable = with premature withdrawal, noncallable = without. This is the retail/personal page - the corporate page is the default.",
            ),
        ]
        + [("Coverage check", c) for c in cover],
        columns=["Item", "Value"],
    )

    xlsx = out_dir / f"icici_fd_rates_{stamp}.xlsx"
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
    if png:
        print(f"Screenshot (proof): {png.resolve()}")


if __name__ == "__main__":
    main()
