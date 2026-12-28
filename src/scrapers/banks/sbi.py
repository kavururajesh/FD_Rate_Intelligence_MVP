#!/usr/bin/env python3
"""
SBI domestic bulk term deposit rates  ->  Excel      (same output layout as the HDFC / ICICI / Sber scripts)
====================================================================================================
Page : https://sbi.bank.in/web/interest-rates/deposit-rates/domestic-bulk-term-deposits
 - Rs. 3 Cr to 25 Cr : an HTML table on the page itself.
 - Above 25 Cr bands : each band (today: above 25-60 Cr, above 60-100 Cr, above 100 Cr) has its own heading followed by a link
   "Please click here to view the interest rates" that opens a PDF.
   The PDF links are taken straight from the page (heading -> link), so no tab has to be clicked and a renamed or added band is picked up
   automatically. Each PDF is downloaded through the BROWSER (Sber network/proxy settings), read with pdfplumber and saved as proof.

Setup (once):   pip install playwright pandas openpyxl pdfplumber
Run (Sber laptop):
    python sbi_fd_rates_to_excel.py --channel msedge --headed
    python sbi_fd_rates_to_excel.py --no-browser                                               # plain HTTPS download of the page and the PDFs
    python sbi_fd_rates_to_excel.py --pdf Rates_Abv25Cr.pdf Rates_Abv60Cr.pdf Rates_Abv100Cr.pdf   # PDFs you downloaded yourself
    python sbi_fd_rates_to_excel.py --html saved_page.html --pdf a.pdf b.pdf c.pdf            # saved page for the 3-25 Cr table + PDFs
    python sbi_fd_rates_to_excel.py --cdp http://localhost:9222                                # read a tab you opened yourself

Output: sbi_fd_rates_<date>.xlsx (Rates, Rate card, Run info) + sbi_page_<date>.png/.html + sbi_<band>_<date>.pdf
Columns: callable (with premature withdrawal) and non-callable (without), for 'public', 'senior' (3-25 Cr table) or 'fi' = Financial Institutions (PDFs).
NA in the PDF means "not offered" - no row is saved for it.

Amount bands (how SBI words them, and how they are stored so that  amount_min_cr <= amount < amount_max_cr  gives the right band):
    "Rs. 3 Crores to 25 Crores"   3 and 25 both included        ->  amount_min_cr = 3          amount_max_cr = 25.000001
    "above Rs 25Cr to Rs 60Cr"    25 excluded, 60 included       ->  amount_min_cr = 25.000001  amount_max_cr = 60.000001
    "above Rs 100Cr"              100 excluded, no upper limit   ->  amount_min_cr = 100.000001 amount_max_cr = 1e9
So a deposit of exactly 25 Cr gets the 3-25 Cr rate and exactly 100 Cr gets the 60-100 Cr rate, as SBI publishes them.
Tenors follow the project convention: 1 month = 30 days, 1 year = 365 days, 'less than X' = X - 1 day, 'Above X' = X + 1 day.
"""

import argparse
import base64
import io
import re
import sys
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote_plus, urljoin, urlparse

import pandas as pd

from src.scrapers.common import http

URL = "https://sbi.bank.in/web/interest-rates/deposit-rates/domestic-bulk-term-deposits"
BIG = 10**9
EPS_CR = 1e-6  # 'included' upper / 'excluded' lower boundary marker (survives the app's 6-decimal rounding)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
TENOR_CELL = re.compile(r"\b(day|days|month|months|year|years)\b", re.I)
TITLE_RE = re.compile(r"bulk\s+term\s+deposits?", re.I)
PDF_ROW = re.compile(r"^\s*(\d+\.\d+)\s+(\d+\.\d+)\s+(.+?)\s+(NA|\d+\.\d+)\s+(NA|\d+\.\d+)\s*$")
RATE_RANGE = (2.0, 12.0)  # anything outside is reported as suspicious
OCR_MIN_SCORE = 0.90  # scanned PDFs: every rate row must be read at least this certainly, else the band is not used


# --------------------------------------------------------------------------- tenor parsing (same rules as the other scripts)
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
    """'211 days to less than 300 days' -> '211d-<300d'   '5 years and up to 10 years' -> '5y-10y'   'Above 15 months to less than 18 months' -> '15m-<18m'"""
    s = str(label).replace("\xa0", " ").strip().lower().replace("–", "-").replace("—", "-")
    s = re.sub(r"^above\s+", "", s)
    s = s.replace("and up to", "to").replace("less than", "<")
    s = re.sub(r"\s*(?:<=|≤)\s*", "-", s)
    s = re.sub(r"\s+to\s+", "-", s)
    s = re.sub(r"\b(?:days?)\b", "d", s)
    s = re.sub(r"\b(?:months?|mths?)\b", "m", s)
    s = re.sub(r"\b(?:years?|yrs?)\b", "y", s)
    return re.sub(r"\s+", "", s)


def parse_tenor(label):
    s = norm_tenor(label)
    above = str(label).strip().lower().startswith("above")
    if "-" not in s:
        d = tenor_days(s, False)
        return (d, d)
    lo, hi = s.split("-", 1)
    m = re.fullmatch(r"\d+([ymd])", hi)
    if re.fullmatch(r"\d+", lo) and m:
        lo += m.group(1)
    lo_d = tenor_days(lo, False)
    if above and lo_d is not None:
        lo_d += 1  # 'Above 15 months' = from 15 months + 1 day
    return lo_d, tenor_days(hi, True)


# --------------------------------------------------------------------------- dates and amount bands
def find_effective(text):
    """Latest date written next to 'effective / w.e.f. / as on' in `text`. Pass ONE heading or title - never the whole page (other bands have other dates)."""
    pat = re.compile(
        r"(?:effective|w\.?e\.?f\.?|with effect from|as (?:of|on)|updated on)\W{0,25}"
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


def parse_band(title):
    """Amount band of one heading / PDF title, or None.
    'Rs. 3 Crores to 25 Crores' -> 3..25 (both included)   'above ₹25Cr to ₹60Cr' -> 25 excluded..60 included   'above ₹100Cr' -> 100 excluded..no limit
    '₹400Cr and above' -> 400 included..no limit           'above ₹100Cr to below ₹400Cr' -> 100 excluded..400 excluded"""
    s = re.split(r"w\.?e\.?f", str(title), flags=re.I)[0].replace("\xa0", " ")
    hits = list(re.finditer(r"(\d+(?:\.\d+)?)\s*(?:cr\b|crores?\b)", s, re.I))
    if not hits:
        return None

    def before(m):
        return s[max(0, m.start() - 25) : m.start()].lower()

    lo = float(hits[0].group(1))
    lo_excl = bool(re.search(r"(?:above|more than|over|exceeding)\s*(?:₹|rs\.?|inr)?\s*$", before(hits[0])))
    if len(hits) >= 2:
        hi = float(hits[1].group(1))
        hi_excl = bool(re.search(r"(?:below|less than|under)\s*(?:₹|rs\.?|inr)?\s*$", before(hits[1])))
    else:
        if not (lo_excl or re.search(r"and\s+above|&\s*above|and\s+more|onwards|\+", s[hits[0].end() : hits[0].end() + 20], re.I)):
            return None  # a single number without 'above' is not a band
        hi, hi_excl = BIG, True
    if hi <= lo:
        return None
    a_min = lo + EPS_CR if lo_excl else lo
    a_max = hi if (hi >= BIG or hi_excl) else hi + EPS_CR
    label = (f"Above ₹{lo:g}Cr" if lo_excl else f"₹{lo:g}Cr") + (
        "" if hi >= BIG and lo_excl else " and above" if hi >= BIG else f" to {'below ' if hi_excl else ''}₹{hi:g}Cr"
    )
    return dict(lo=lo, hi=hi, amount_min_cr=a_min, amount_max_cr=a_max, label=label)


def title_line(text):
    """First line of a PDF / page block that names a bulk-deposit band."""
    for ln in str(text).splitlines():
        if TITLE_RE.search(ln) and parse_band(ln):
            return ln.strip()
    return ""


# --------------------------------------------------------------------------- cells and rows
def num(c):
    c = str(c).strip()
    if c.upper() in ("NA", "N/A", "-", "") or not re.fullmatch(r"\d+(?:\.\d+)?%?", c):
        return None
    return float(c.rstrip("%"))


def is_tenor(c):
    c = str(c).strip()
    return bool(TENOR_CELL.search(c)) and bool(re.search(r"\d", c)) and len(c) < 70 and not re.fullmatch(r"[\d.% ]+", c)


def html_rows(tables):
    """HTML table: the tenor cell is the middle one; two rates left of it (callable public/senior), two right (non-callable public/senior, blank when merged)."""
    for t in tables:
        t = [[re.sub(r"\s+", " ", str(c).replace("\xa0", " ")).strip() for c in r] for r in t]
        head = " ".join(" ".join(r) for r in t[:3]).lower()
        if "callable" not in head or "tenor" not in head:
            continue
        rows = []
        for r in t:
            ti = next((i for i, c in enumerate(r) if is_tenor(c)), None)
            if ti is None:
                continue
            left = [num(c) for c in r[:ti]][:2]
            right = [num(c) for c in r[ti + 1 :]][:2]
            left += [None] * (2 - len(left))
            right += [None] * (2 - len(right))
            rows.append((r[ti], left + right))
        if rows:
            return rows
    return []


def pdf_rows(text):
    """PDF line:  <callable public> <callable FI> <tenor words> <non-callable public|NA> <non-callable FI|NA>"""
    rows = []
    for ln in str(text).splitlines():
        m = PDF_ROW.match(ln)
        if m and is_tenor(m.group(3)):
            g = m.groups()
            rows.append((g[2].strip(), [num(g[0]), num(g[1]), num(g[3]), num(g[4])]))
    return rows


def pdf_to_text(data):
    try:
        import pdfplumber

        with pdfplumber.open(io.BytesIO(data)) as pdf:
            return "\n".join((p.extract_text() or "") for p in pdf.pages)
    except ImportError:
        pass
    try:
        from pypdf import PdfReader

        return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)
    except ImportError:
        sys.exit("Install a PDF reader:  pip install pdfplumber")


def respace(s):
    """OCR drops the spaces of a scanned table: '211daystolessthan300days' -> '211 days to less than 300 days',
    'DepositsofaboveZ25Crto60Crw.e.f.' -> '... above 25 Cr to 60 Cr w.e.f.'. Used only on OCR text."""
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(s))
    s = re.sub(r"(?<=\d)(?=[A-Za-z₹])|(?<=[A-Za-z₹])(?=\d)", " ", s)
    s = re.sub(r"(?i)(?<=\d)\s*cr(?!ores?\b)(?=[a-z&]|\s|$)", " Cr ", s)
    for a, b in (("lessthan", " less than "), ("andupto", " and up to "), ("andabove", " and above ")):
        s = re.sub(a, b, s, flags=re.I)
    s = re.sub(r"(?i)\b(days?|months?|years?)(to|and)\b", r"\1 \2", s)
    return re.sub(r"[ \t]+", " ", s).strip()


_OCR = None


def ocr_text(data):
    """(text, lowest certainty of any rate row) of a scanned PDF that has no text layer, rebuilt line by line from the OCR boxes.
    ('', 0.0) when the OCR engine is not installed (pip install rapidocr_onnxruntime)."""
    global _OCR
    try:
        import numpy as np
        import pypdfium2
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        return "", 0.0
    if _OCR is None:
        _OCR = RapidOCR()
    lines, worst = [], 1.0
    doc = pypdfium2.PdfDocument(data)
    for page in doc:
        found, _ = _OCR(np.array(page.render(scale=3).to_pil().convert("RGB")))
        boxes = sorted(((b[0][1] + b[2][1]) / 2, b[0][0], b[2][1] - b[0][1], txt, sc) for b, txt, sc in found or [])
        cur = []
        for bx in boxes + [None]:
            if cur and (bx is None or abs(bx[0] - cur[-1][0]) > max(8, bx[2] / 2)):  # a new line starts
                cur.sort(key=lambda x: x[1])
                ln = respace(" ".join(x[3] for x in cur))
                if PDF_ROW.match(ln):
                    worst = min(worst, min(x[4] for x in cur))
                lines.append(ln)
                cur = []
            if bx is not None:
                cur.append(bx)
    doc.close()
    return "\n".join(lines), worst


def band_from_link(href):
    """Amount band written in the PDF's file name, e.g. 'Rates+for+Abv100CrToBelow300Cr+w.e.f.+28.12.26.pdf' -> above 100 to below 300 Cr.
    A second, independent reading of the band (the PDF title is the first); None if the name gives none."""
    name = next((unquote_plus(x) for x in urlparse(href).path.split("/") if re.search(r"\.pdf$", x, re.I)), "")
    if not re.search(r"\d\s*cr", name, re.I):
        return None
    s = re.sub(r"Abv", " above ", name)
    s = re.sub(r"(?<=Cr)\s*To\s*", " to ", s)
    s = re.sub(r"Below", " below ", s).replace("&", " & ")
    return parse_band(re.sub(r"(?<=[a-z])(?=\d)", " ", s))


def checks(rows):
    """Problems a person must look at: tenor gaps/overlaps, unreadable tenors, rates outside a sane range."""
    out, prev = [], None
    for tenor, rates in rows:
        lo, hi = parse_tenor(tenor)
        if lo is None or hi is None or hi < lo:
            out.append(f"unreadable tenor '{tenor}'")
            continue
        if prev is not None and lo != prev + 1:
            out.append(f"tenor gap/overlap before '{tenor}' (previous row ends at day {prev}, this one starts at day {lo})")
        prev = hi
        bad = [r for r in rates if r is not None and not RATE_RANGE[0] <= r <= RATE_RANGE[1]]
        if bad:
            out.append(f"suspicious rate(s) {bad} at '{tenor}'")
    return out


def to_rows(band, rows, kind, effective, source):
    names = [
        "callable_public",
        "callable_" + ("fi" if kind == "pdf" else "senior"),
        "noncallable_public",
        "noncallable_" + ("fi" if kind == "pdf" else "senior"),
    ]
    out = []
    for tenor, rates in rows:
        t_lo, t_hi = parse_tenor(tenor)
        for nm, r in zip(names, rates):
            if r is None:
                continue
            prod, who = nm.split("_")
            out.append(
                dict(
                    source_id=f"sbi_bulk_{prod}",
                    bank="SBI",
                    product=prod,
                    customer=who,
                    status="official_rate_table",
                    effective=effective,
                    amount_band=band["label"],
                    tenor_label=tenor,
                    amount_min_cr=band["amount_min_cr"],
                    amount_max_cr=band["amount_max_cr"],
                    tenor_min_days=t_lo,
                    tenor_max_days=t_hi,
                    rate_pct=r,
                    source_url=source,
                )
            )
    return out


# --------------------------------------------------------------------------- the page: one section per band heading
class _Sections(HTMLParser):
    """Splits the page at every heading that names a bulk-deposit band. Each section keeps its own tables and links.
    HTML comments are ignored, so the OLD rate tables SBI leaves commented out in the page are never read."""

    HEADINGS = ("h1", "h2", "h3", "h4", "h5")

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.sections, self._head, self._skip, self._cur = [], None, 0, None
        self._table, self._row, self._cell, self._a = None, None, None, None

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in self.HEADINGS:
            self._head = []
        elif tag == "table":
            self._table = []
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag == "a":
            self._a = [dict(attrs).get("href") or "", []]

    def handle_data(self, d):
        if self._skip:
            return
        if self._head is not None:
            self._head.append(d)
        if self._cell is not None:
            self._cell.append(d)
        if self._a is not None:
            self._a[1].append(d)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag in self.HEADINGS and self._head is not None:
            text = re.sub(r"\s+", " ", "".join(self._head)).strip()
            self._head = None
            if TITLE_RE.search(text) and parse_band(text):
                self._cur = dict(heading=text, tables=[], links=[])
                self.sections.append(self._cur)
            elif text:
                self._cur = None  # any other heading (footer, related links ...) ends the band's section
        elif tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append("".join(self._cell).strip())
            self._cell = None
        elif tag == "tr" and self._row is not None and self._table is not None:
            self._table.append(self._row)
            self._row = None
        elif tag == "table" and self._table is not None:
            if self._cur is not None:
                self._cur["tables"].append(self._table)
            self._table = None
        elif tag == "a" and self._a is not None:
            href, text = self._a[0], re.sub(r"\s+", " ", "".join(self._a[1])).strip()
            self._a = None
            if self._cur is not None and href and re.search(r"\.pdf(?:[/?#]|$)", href, re.I):
                self._cur["links"].append((href, text))


def page_sections(html, base_url=URL):
    """[{heading, band, effective, tables, pdf_urls}] in page order."""
    p = _Sections()
    p.feed(html)
    out = []
    for s in p.sections:
        rate_first = sorted(s["links"], key=lambda link: 0 if re.search(r"click here|interest rate|\brates?\b", link[1] + " " + link[0], re.I) else 1)  # stable
        out.append(
            dict(
                heading=s["heading"],
                band=parse_band(s["heading"]),
                effective=find_effective(s["heading"]),
                tables=s["tables"],
                pdf_urls=list(dict.fromkeys(urljoin(base_url, h) for h, _ in rate_first)),
            )
        )
    return out


# --------------------------------------------------------------------------- collecting the blocks (one block = one band)
def block_from_table(sec, source):
    rows = html_rows(sec["tables"])
    return dict(band=sec["band"], rows=rows, kind="html", effective=sec["effective"], source=source, heading=sec["heading"], notes=[]) if rows else None


def block_from_pdf(data, source, heading="", fallback_name="", link_band=None):
    """One PDF -> one block. The band and date come from the PDF's own title (the document of record) and are cross-checked with the page
    heading and the PDF's file name. A scanned PDF (no text) is read by OCR and used only when every rate row is read with certainty."""
    txt, ocr, score = pdf_to_text(data), False, 1.0
    if not pdf_rows(txt):
        o, score = ocr_text(data)
        if o:
            txt, ocr = o, True
    title = title_line(txt)
    band = parse_band(title) or link_band or (parse_band(heading) if heading else None)
    notes = []
    rows = pdf_rows(txt)
    if ocr:
        notes.append(f"scanned PDF read by OCR (lowest certainty on a rate row: {score:.2f})")
        if score < OCR_MIN_SCORE or checks(rows):
            notes.append("the OCR result is not certain enough or fails the row checks - band NOT used")
            rows = []
    elif not txt.strip():
        notes.append("scanned PDF and no OCR engine installed (pip install rapidocr_onnxruntime) - band NOT used")
    tb = parse_band(title) if title else None
    if tb and link_band and (tb["amount_min_cr"], tb["amount_max_cr"]) != (link_band["amount_min_cr"], link_band["amount_max_cr"]):
        notes.append(f"PDF title says '{tb['label']}' but its file name says '{link_band['label']}' - band NOT used")
        rows = []
    if not title:
        notes.append("PDF has no recognisable title - band taken from the page heading" if band else "PDF has no recognisable title and no band")
    eff = find_effective(title) or (find_effective(heading) if heading else "")
    if heading and title:
        hb = parse_band(heading)
        if hb and (hb["amount_min_cr"], hb["amount_max_cr"]) != (band["amount_min_cr"], band["amount_max_cr"]):
            notes.append(f"page heading says '{hb['label']}' but the PDF says '{band['label']}' - the PDF is used")
        he = find_effective(heading)
        if he and eff and he != eff:
            notes.append(f"page heading date {he} differs from the PDF date {eff} - the PDF date is used")
    if band is None:
        band = dict(lo=None, hi=None, amount_min_cr=None, amount_max_cr=None, label=fallback_name or "unknown band")
    return dict(band=band, rows=rows, kind="pdf", effective=eff, source=source, heading=heading or title, notes=notes, text=txt)


def collect(html, get_pdf, base_url=URL, out_dir=None, stamp=""):
    """Every band on the page: the HTML table where the page has one, else the PDF linked under the band's heading.
    get_pdf(url) -> bytes. Returns (blocks, sections)."""
    sections = page_sections(html, base_url)
    blocks, seen = [], set()

    def key(band):
        return (band["amount_min_cr"], band["amount_max_cr"])

    for sec in sections:
        b = block_from_table(sec, base_url)  # the 3-25 Cr table is on the page itself
        if b:
            blocks.append(b)
            seen.add(key(b["band"]))
            print(f"  {sec['band']['label']}: page table, {len(b['rows'])} tenor rows, effective {b['effective'] or '?'}")
        if not b and not sec["pdf_urls"]:
            print(f"  {sec['band']['label']}: heading found but no table and no PDF link")
        # Every rate PDF under the heading: SBI now lists all bands as tabs under ONE heading, each tab linking its own PDF.
        # The band comes from the PDF itself / its file name; the heading is used only when it is the section's one and only PDF.
        single = len(sec["pdf_urls"]) == 1 and not b
        for href in sec["pdf_urls"]:
            lb = band_from_link(href)
            if lb and key(lb) in seen:
                continue
            if lb is None and not single:
                continue  # not a rate sheet (circular, charges ...)
            try:
                data = get_pdf(href)
            except Exception as e:
                print(f"  {(lb or sec['band'])['label']}: PDF {href} could not be downloaded: {str(e).splitlines()[0][:100]}")
                blocks.append(dict(band=lb or sec["band"], rows=[], kind="pdf", effective="", source=href, heading=sec["heading"], notes=["PDF could not be downloaded"]))
                continue
            b = block_from_pdf(data, href, sec["heading"] if single else "", link_band=lb)
            if b["band"]["amount_min_cr"] is not None and key(b["band"]) in seen:
                continue
            if out_dir is not None:
                fn = Path(out_dir) / f"sbi_{re.sub(r'[^A-Za-z0-9]+', '_', b['band']['label']).strip('_')}_{stamp}.pdf"
                fn.write_bytes(data)
            print(f"  {b['band']['label']}: PDF {len(data) // 1024} KB, {len(b['rows'])} tenor rows, effective {b['effective'] or '?'}"
                  + "".join(f"\n      note: {n}" for n in b["notes"]))
            blocks.append(b)
            if b["band"]["amount_min_cr"] is not None:
                seen.add(key(b["band"]))
    return blocks, sections


# --------------------------------------------------------------------------- page sources
JS_FETCH = """async (u) => { const r = await fetch(u, {credentials: 'include'}); if (!r.ok) throw new Error('HTTP ' + r.status);
    const b = new Uint8Array(await r.arrayBuffer()); let s = ''; for (let i = 0; i < b.length; i += 32768) s += String.fromCharCode.apply(null, b.subarray(i, i + 32768)); return btoa(s); }"""


def run_browser(url, headed, channel, out_dir, stamp, cdp):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        if cdp:
            browser = p.chromium.connect_over_cdp(cdp)
            pages = [pg for c in browser.contexts for pg in c.pages]
            page = next((pg for pg in pages if "sbi.bank.in" in pg.url), pages[0] if pages else None)
            if page is None:
                sys.exit("No open tab found. Open the SBI bulk deposit page first.")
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
        html = page.content()
        png = out_dir / f"sbi_page_{stamp}.png"
        try:
            page.screenshot(path=str(png), full_page=True)
        except Exception:
            png = None
        blocks, sections = collect(html, lambda u: base64.b64decode(page.evaluate(JS_FETCH, u)), page.url or url, out_dir, stamp)
        if not cdp:
            browser.close()
    return blocks, sections, html, png


def http_get(url):
    return http.get(url, tries=1)  # shared helper: corporate-proxy certificates handled, verification never off


# --------------------------------------------------------------------------- main
def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # the Windows console cannot print '₹' otherwise
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="Read SBI domestic bulk term deposit rates and save to Excel")
    ap.add_argument("--url", default=URL)
    ap.add_argument("--html", help="saved page (.html) with the Rs.3-25 Cr table")
    ap.add_argument("--pdf", nargs="*", default=[], help="PDF rate files you downloaded")
    ap.add_argument("--no-browser", action="store_true", help="download the page and the PDFs over plain HTTPS (no Edge window)")
    ap.add_argument("--out-dir", default=".")
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--cdp", default="")
    ap.add_argument("--channel", default="", help="msedge or chrome")
    a = ap.parse_args(argv)

    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d")
    png, sections, blocks = None, [], []
    if a.html or a.pdf:
        source = a.html or "local files"
        if a.html:
            html = Path(a.html).read_text(encoding="utf-8", errors="ignore")
            sections = page_sections(html, a.url)
            for sec in sections:
                b = block_from_table(sec, a.html) if not sec["pdf_urls"] else None
                if b:
                    blocks.append(b)
        heads = {(s["band"]["amount_min_cr"], s["band"]["amount_max_cr"]): s["heading"] for s in sections if s["pdf_urls"]}
        for f in a.pdf:
            data = Path(f).read_bytes()
            band = parse_band(title_line(pdf_to_text(data))) or {}
            blocks.append(block_from_pdf(data, f, heads.get((band.get("amount_min_cr"), band.get("amount_max_cr")), ""), Path(f).stem))
    elif a.no_browser:
        print(f"Downloading {a.url} ...")
        r = http_get(a.url)
        html = r.content.decode("utf-8", errors="ignore")
        (out_dir / f"sbi_page_{stamp}.html").write_text(html, encoding="utf-8")
        blocks, sections = collect(html, lambda u: http_get(u).content, r.url or a.url, out_dir, stamp)
        source = a.url
    else:
        print(f"Opening {a.url} ...")
        blocks, sections, html, png = run_browser(a.url, a.headed, a.channel, out_dir, stamp, a.cdp)
        (out_dir / f"sbi_page_{stamp}.html").write_text(html, encoding="utf-8")
        source = a.url

    rows = []
    for b in blocks:
        rows += to_rows(b["band"], b["rows"], b["kind"], b["effective"], b["source"])
    if not rows:
        sys.exit(
            "No rate rows found. Open the saved sbi_page_*.png / .html (and the PDFs) to see what was read, then re-run with --headed,\n"
            "or download the PDFs yourself and use --pdf file1.pdf file2.pdf ..."
        )
    df = pd.DataFrame(rows).drop_duplicates(["amount_band", "tenor_label", "product", "customer"], keep="first")
    df["_o"] = df.amount_min_cr.fillna(-1)
    df = df.sort_values(["_o", "tenor_min_days", "tenor_max_days"], kind="stable").drop(columns="_o").reset_index(drop=True)

    wide = df.pivot_table(index=["amount_band", "tenor_label"], columns=["product", "customer"], values="rate_pct", aggfunc="first", sort=False)
    wide.columns = [f"{p}_{c}" for p, c in wide.columns]
    wide = wide.reindex(pd.MultiIndex.from_frame(df.drop_duplicates(["amount_band", "tenor_label"])[["amount_band", "tenor_label"]])).reset_index()

    # ---- coverage: what the page lists vs what was read, plus row-level checks
    cover = []
    for b in blocks:
        na = sum(1 for _, rates in b["rows"] if rates[2] is None and rates[3] is None)
        cover.append(
            f"{b['band']['label']}: {len(b['rows'])} tenor rows from {'PDF' if b['kind'] == 'pdf' else 'page table'}, effective "
            f"{b['effective'] or 'NOT FOUND'}, {na} rows without a non-callable rate (NA)" + ("   <-- EMPTY" if not b["rows"] else "")
        )
        cover += [f"{b['band']['label']}: {n}" for n in b.get("notes", []) + checks(b["rows"])]
    read = {(b["band"]["amount_min_cr"], b["band"]["amount_max_cr"]) for b in blocks if b["rows"]}
    listed = [s for s in sections if s["band"]] + [dict(band=b["band"]) for b in blocks if b["kind"] == "pdf" and b["band"]["amount_min_cr"] is not None]
    listed = list({(s["band"]["amount_min_cr"], s["band"]["amount_max_cr"]): s for s in listed}.values())
    missing = [s["band"]["label"] for s in listed if (s["band"]["amount_min_cr"], s["band"]["amount_max_cr"]) not in read]
    if missing:
        cover.append(f"MISSING: the page lists {len(listed)} amount bands but these were not read: {', '.join(missing)}")
    elif listed:
        cover.append(f"All {len(listed)} amount bands listed on the page were read.")
    edges = sorted(
        (b["band"]["amount_min_cr"], b["band"]["amount_max_cr"], b["band"]["label"]) for b in blocks if b["rows"] and b["band"]["amount_min_cr"] is not None
    )
    for (_l1, h1, n1), (l2, _h2, n2) in zip(edges, edges[1:]):
        if abs(h1 - l2) > 1e-9:
            cover.append(f"amount bands do not join: '{n1}' ends at {h1:g} Cr but '{n2}' starts at {l2:g} Cr")
    unreadable = [b["band"]["label"] for b in blocks if not b["rows"]]
    if (a.html or not a.pdf) and (missing or unreadable or any(c.startswith("amount bands do not join") for c in cover)):
        sys.exit(  # never save PART of SBI: the pipeline then keeps SBI's last verified rates (marked stale) instead
            "SBI: not every amount band could be read - nothing saved ("
            + "; ".join([f"missing {m}" for m in missing] + [f"unreadable {u}" for u in unreadable if u not in missing] + [c for c in cover if c.startswith("amount bands")])[:400]
            + ")"
        )
    effs = sorted({b["effective"] for b in blocks if b["effective"]})
    if len(effs) > 1:
        cover.append(f"The bands have different effective dates: {', '.join(effs)} (each band keeps its own date).")
    info = pd.DataFrame(
        [
            ("Source page", source),
            ("Run date", datetime.now().strftime("%d-%b-%Y %H:%M")),
            ("Effective dates found", ", ".join(effs) or "NOT FOUND"),
            ("Rows saved", len(df)),
            ("Amount bands read", len(read)),
            ("Amount bands listed on the page", len(listed) if listed else "n/a (no page given)"),
            ("Tenor labels", df.tenor_label.nunique()),
            ("Rows with unreadable tenor", int(df.tenor_min_days.isna().sum())),
            (
                "Status",
                "SBI official bulk term deposit rates (% p.a.). callable = with premature withdrawal; non-callable = without. "
                "'public'/'senior' = 3-25 Cr table; 'fi' = Financial Institutions column of the PDFs (senior citizen benefit is not available above 25 Cr).",
            ),
            (
                "Amount rule",
                "amount_min_cr <= deposit < amount_max_cr. 'Above X' bands start at X + 0.000001 Cr and 'to Y' bands end at Y + 0.000001 Cr, "
                "so exactly 25 Cr is in the 3-25 Cr band and exactly 100 Cr in the 60-100 Cr band, as SBI publishes them.",
            ),
            ("Tenor rule", "1 month = 30 days, 1 year = 365 days; 'less than X' ends one day before X; 'Above X' starts one day after X."),
        ]
        + [("Coverage check", c) for c in cover],
        columns=["Item", "Value"],
    )

    xlsx = out_dir / f"sbi_fd_rates_{stamp}.xlsx"
    with pd.ExcelWriter(xlsx, engine="openpyxl") as w:
        df.to_excel(w, sheet_name="Rates", index=False)
        wide.to_excel(w, sheet_name="Rate card", index=False)
        info.to_excel(w, sheet_name="Run info", index=False)
        for ws in w.book.worksheets:
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = min(max(len(str(c.value or "")) for c in col) + 3, 60)
            ws.freeze_panes = "A2"
        rs = w.book["Rates"]
        for j, name in enumerate(df.columns, start=1):
            if name in ("amount_min_cr", "amount_max_cr"):
                for (c,) in rs.iter_rows(min_row=2, min_col=j, max_col=j):
                    c.number_format = "0.00"  # shows 25.00 (stored as 25.000001 for the boundary rule)
    print(f"\nSaved {len(df)} rates  ->  {xlsx.resolve()}")
    print("Coverage check:")
    for c in cover:
        print("  " + c)
    if png:
        print(f"Screenshot (proof): {png.resolve()}")
    return xlsx


if __name__ == "__main__":
    main()
