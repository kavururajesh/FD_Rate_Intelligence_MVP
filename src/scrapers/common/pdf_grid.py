"""Read rate grids (tenor rows x amount-slab columns) from bank PDFs by WORD POSITION, so every rate is tied to the column header above it.
Used by the RBL and IDFC FIRST scrapers. Why not pdfplumber's table finder: on these PDFs it shifts columns (IDFC) and glues tables of
different products together across pages; a position-based reader cannot attach a rate to the wrong header.

Conventions (same as the other scrapers and src/domain/parsing.py):
  * tenor: 1 month = 30 days, 12/24/36/60 months = 1/2/3/5 years of 365 days; 'less than X' / '< X' ends one day before X; both ends included.
    When a row starts on the very day the previous row ended (e.g. '732 - 1095 days' then '3 years - 5 years'), it starts the next day.
  * amount: stored so that  amount_min_cr <= deposit < amount_max_cr  picks the slab the bank publishes:
      'Rs.3 Cr to Rs.3.50 Cr' -> 3 .. 3.50 included          'Above Rs.3.50 Cr to Rs.4 Cr' / '> Rs. 5 crore - 10 crore' -> 3.50 excluded .. 4 included
      '> Rs. 27.50 crs. <= 27.75 crs.' -> 27.50 excluded .. 27.75 included        'Above Rs. 225 Cr' / '> Rs. 750 crs' -> 225 excluded .. no limit
    'included' upper / 'excluded' lower bounds are X + 0.000001 Cr (survives the app's 6-decimal rounding)."""

import io
import re

import pandas as pd

from src.scrapers.common import http

BIG = 10**9
EPS_CR = 1e-6
RATE_TOKEN = re.compile(r"^(?:\d{1,2}\.\d{1,2}%?|NA|N\.A\.)$", re.I)  # a lone '-' is NOT a rate: tenors are written '7 - 14 days'
TITLE_LINE = re.compile(r"(?i)premature withdrawal|w\.e\.f|\(effective|interest rates on deposits|deposit rates\)")
TENOR_TEXT = re.compile(r"\d.*\b(?:days?|months?|years?|yrs?|m|d)\b|\d+\s*(?:days|months|years)", re.I)
RATE_RANGE = (2.0, 12.0)


# --------------------------------------------------------------------------- labels
def _days(token: str, unit_default: str) -> int | None:
    parts = re.findall(r"(\d+(?:\.\d+)?)\s*(years?|yrs?|y|months?|m|days?|d)?\b", token.lower())
    if not parts:
        return None
    total = 0.0
    for n, unit in parts:
        n, u = float(n), (unit or unit_default)[:1]
        total += n if u == "d" else n * 365 if u == "y" else (n / 12 * 365 if n % 12 == 0 else n * 30)
    return int(round(total))


def parse_tenor(label: str):
    """'7 days to 10 days' (7,10)  '365 - 452 days' (365,452)  '500 days' (500,500)  '546 days to 24 months' (546,730)
    '36 M 1D to less than 60 M' (1096,1824)  '5 Year 1 Day - 8 Years' (1826,2920)"""
    s = str(label).replace("\xa0", " ").replace("–", "-").replace("—", "-").strip()
    s = re.sub(r"\([^)]*\)", " ", s).strip()  # explanatory notes, e.g. '365 - 452 days (12 months to less than 15 months)'
    s = re.sub(r"(?i)\bless than\b|\bbelow\b", "<", s)
    parts = re.split(r"\s*-\s*|\s+to\s+", s, maxsplit=1, flags=re.I)
    unit = (re.findall(r"(?i)(years?|yrs?|months?|days?|\bm\b|\bd\b|\by\b)", parts[-1]) or ["d"])[-1].lower()
    if len(parts) == 1:
        d = _days(parts[0], unit)
        return d, d
    lo, hi = _days(parts[0].lstrip("<"), unit), _days(parts[1].lstrip("< "), unit)
    if hi is not None and parts[1].strip().startswith("<"):
        hi -= 1
    return lo, hi


def parse_band(label: str) -> dict | None:
    """Amount-slab header -> dict(lo, hi, amount_min_cr, amount_max_cr, label) or None."""
    s = re.sub(r"\s+", " ", str(label).replace("\xa0", " ")).strip()
    s = re.sub(r"(?i)FD Rates\*+|\*+", " ", s).strip(" ()")
    nums = list(re.finditer(r"\d+(?:\.\d+)?", s))
    if not nums or not re.search(r"(?i)\bcr|crore|crs\b|rs\.?|₹", s):
        return None

    def before(m):
        return s[: m.start()].lower()

    lo = float(nums[0].group())
    lo_excl = bool(re.search(r"(above|more than|over|>(?!=))\s*(rs\.?|₹|inr)?\s*$", before(nums[0])))
    if len(nums) >= 2:
        hi = float(nums[1].group())
        between = s[nums[0].end() : nums[1].start()].lower()
        hi_excl = bool(re.search(r"(<(?!=)|less than|below|under)\s*(rs\.?|₹|inr)?\s*$", between))
    else:
        if not lo_excl and not re.search(r"(?i)and above|& above|onwards|\+", s):
            return None
        hi, hi_excl = BIG, True
    if hi <= lo:
        return None
    a_min = lo + EPS_CR if lo_excl else lo
    a_max = hi if (hi >= BIG or hi_excl) else hi + EPS_CR
    return dict(lo=lo, hi=hi, amount_min_cr=a_min, amount_max_cr=a_max, label=s)


def find_effective(text: str) -> str:
    pat = re.compile(
        r"(?:effective|w\.?e\.?f\.?|with effect from|as (?:of|on)|valid (?:for|from)|applicable (?:for|from))\W{0,25}"
        r"(\d{1,2}(?:st|nd|rd|th)?[-/ .](?:\d{1,2}|[A-Za-z]{3,9})[-/ .,]+\d{2,4}|[A-Za-z]{3,9}\.? \d{1,2},? \d{4})",
        re.I,
    )
    found = []
    for m in pat.finditer(text or ""):
        raw = re.sub(r"(?<=\d)(?:st|nd|rd|th)", "", m.group(1), flags=re.I)
        d = pd.to_datetime(raw, dayfirst=not re.match(r"[A-Za-z]", raw), errors="coerce")
        if pd.notna(d) and 2000 <= d.year <= 2100 and d <= pd.Timestamp.today() + pd.Timedelta(days=2):
            found.append(d.date().isoformat())
    return max(found) if found else ""


# --------------------------------------------------------------------------- the grid reader
def _lines(words, tol=3.0):
    lines = []
    for w in sorted(words, key=lambda w: (round(w["top"], 1), w["x0"])):
        if lines and abs(lines[-1]["top"] - w["top"]) <= tol:
            lines[-1]["words"].append(w)
        else:
            lines.append(dict(top=w["top"], words=[w]))
    for ln in lines:
        ln["words"].sort(key=lambda w: w["x0"])
        ln["text"] = " ".join(w["text"] for w in ln["words"])
    return lines


def _data_split(line):
    """(tenor words, rate words) when the line is a rate row, else None. A rate row = tenor text on the left, then >= 2 rate tokens."""
    ws = line["words"]
    first_rate = next((i for i, w in enumerate(ws) if RATE_TOKEN.match(w["text"])), None)
    if first_rate is None or first_rate == 0:
        return None
    tenor, rates = ws[:first_rate], ws[first_rate:]
    if len(rates) < 2 or not all(RATE_TOKEN.match(w["text"]) for w in rates):
        return None
    if not TENOR_TEXT.search(" ".join(w["text"] for w in tenor)):
        return None
    return tenor, rates


def read_grids(pdf_bytes: bytes) -> list[dict]:
    """Every rate grid in the PDF: dict(page, title, columns=[header text], rows=[(tenor, [rate or None per column])], problems=[...])."""
    import pdfplumber

    grids = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for pno, page in enumerate(pdf.pages, start=1):
            lines = _lines(page.extract_words(x_tolerance=1.5, y_tolerance=2, keep_blank_chars=False))
            i = 0
            while i < len(lines):
                if _data_split(lines[i]) is None:
                    i += 1
                    continue
                start = i
                block = []
                while i < len(lines) and _data_split(lines[i]) is not None:
                    block.append(_data_split(lines[i]))
                    i += 1
                ncol = max(len(r) for _, r in block)
                full = [r for _, r in block if len(r) == ncol]
                centers = [sum((w["x0"] + w["x1"]) / 2 for w in [r[c] for r in full]) / len(full) for c in range(ncol)]
                gap = min((b - a for a, b in zip(centers, centers[1:])), default=50)
                tenor_right = max(w["x1"] for t, _ in block for w in t)
                problems = []
                rows = []
                for tenor, rates in block:
                    vals = [None] * ncol
                    for w in rates:
                        c = min(range(ncol), key=lambda k: abs(centers[k] - (w["x0"] + w["x1"]) / 2))
                        if abs(centers[c] - (w["x0"] + w["x1"]) / 2) > gap / 2 or vals[c] is not None:
                            problems.append(f"page {pno}: a rate in row '{' '.join(x['text'] for x in tenor)}' does not sit under one column")
                        t = w["text"].rstrip("%")
                        vals[c] = float(t) if re.fullmatch(r"\d+(?:\.\d+)?", t) else None
                    rows.append((" ".join(w["text"] for w in tenor), vals))
                # header = the text lines just above the first rate row, up to the table title
                head_lines, title = [], ""
                for ln in reversed(lines[max(0, start - 12) : start]):
                    if TITLE_LINE.search(ln["text"]) or _data_split(ln) is not None:
                        title = ln["text"] if TITLE_LINE.search(ln["text"]) else ""
                        break  # the table title (or the previous table) ends the header zone
                    head_lines.insert(0, ln)
                cols = [[] for _ in range(ncol)]
                for ln in head_lines:
                    for w in ln["words"]:
                        cx = (w["x0"] + w["x1"]) / 2
                        if w["x0"] < tenor_right - 1:
                            continue
                        c = min(range(ncol), key=lambda k: abs(centers[k] - cx))
                        if abs(centers[c] - cx) <= gap * 0.75:
                            cols[c].append(w["text"])
                above = " ".join(line["text"] for line in lines[max(0, start - 14) : start])
                grids.append(dict(page=pno, title=title or above[:160], context=above, columns=[" ".join(c) for c in cols], rows=rows, problems=problems))
    return grids


def grid_checks(rows) -> list[str]:
    """Tenor gaps/overlaps and odd rates."""
    out, prev = [], None
    for (tenor, vals), (_, lo, hi) in zip(rows, tenor_days_list(rows)[0]):  # after the 'starts on the previous end day' rule
        if lo is None or hi is None or hi < lo:
            out.append(f"unreadable tenor '{tenor}'")
            continue
        if prev is not None and lo != prev + 1:
            out.append(f"tenor gap/overlap before '{tenor}' (previous row ends at day {prev}, this one starts at day {lo})")
        prev = hi
        bad = [v for v in vals if v is not None and not RATE_RANGE[0] <= v <= RATE_RANGE[1]]
        if bad:
            out.append(f"suspicious rate(s) {bad} at '{tenor}'")
    return out


def tenor_days_list(rows):
    """[(tenor, lo, hi)] with the 'starts on the day the previous row ended' rule applied (and reported)."""
    out, notes, prev = [], [], None
    for tenor, _ in rows:
        lo, hi = parse_tenor(tenor)
        if prev is not None and lo is not None and lo == prev:
            notes.append(f"'{tenor}' starts on day {lo}, the last day of the previous row - taken to start on day {lo + 1}")
            lo += 1
        out.append((tenor, lo, hi))
        prev = hi
    return out, notes


def band_checks(bands) -> list[str]:
    out = []
    for a, b in zip(bands, bands[1:]):
        if a is None or b is None:
            continue
        if abs(a["amount_max_cr"] - b["amount_min_cr"]) > 1e-9:
            out.append(f"amount slabs do not join: '{a['label']}' ends at {a['amount_max_cr']:g} but '{b['label']}' starts at {b['amount_min_cr']:g}")
    return out


def http_get(url: str, ua: str = http.UA):
    """HTTPS download through the shared helper (corporate-proxy certificates handled, verification never off)."""
    return http.get(url, tries=1, headers={"User-Agent": ua})


def write_excel(path, df, info_rows):
    with pd.ExcelWriter(path, engine="openpyxl") as w:
        df.to_excel(w, sheet_name="Rates", index=False)
        wide = df.pivot_table(index=["product", "tenor_label"], columns="amount_band", values="rate_pct", aggfunc="first", sort=False)
        wide.reset_index().to_excel(w, sheet_name="Rate card", index=False)
        pd.DataFrame(info_rows, columns=["Item", "Value"]).to_excel(w, sheet_name="Run info", index=False)
        for ws in w.book.worksheets:
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = min(max(len(str(c.value or "")) for c in col) + 3, 60)
            ws.freeze_panes = "A2"
        rs = w.book["Rates"]
        for j, name in enumerate(df.columns, start=1):
            if name in ("amount_min_cr", "amount_max_cr"):
                for (c,) in rs.iter_rows(min_row=2, min_col=j, max_col=j):
                    c.number_format = "0.00"
