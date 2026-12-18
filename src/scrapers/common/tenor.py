"""Tenor labels as banks print them -> (first day, last day), both included. Shared by every scraper.

Rules (project convention, see src/domain/parsing.py): 1 month = 30 days, 12/24/36/48/60/120 months = whole years of 365 days.
  'Above X' / '> X' / 'more than X'           starts the day after X
  'less than Y' / '< Y' / 'below Y' / 'under Y'  ends the day before Y
  'X to Y' / 'X - Y' / 'X upto Y' / 'X < Y'   (with '<' as separator the end is excluded)
  a single period ('1 year', '500 days')       that day only
Examples:  '7D to 14D' (7,14)   'Above 1Y to 15M' (366,450)   '271D to less than 1Y' (271,364)   '4 months < 6 months' (120,179)
           '88 days – 3 months 24 days' (88,114)   '>1 year up to 15 months' (366,450)   '61 months and above Upto 10 Yrs' (1830,3650)"""

import re

_UNIT = r"(years?|yrs?|y|months?|mths?|m|days?|d)"
_TOKEN = re.compile(r"(\d+(?:\.\d+)?)\s*" + _UNIT + r"?(?![a-z])", re.I)


def _days(text: str, unit_default: str) -> int | None:
    parts = _TOKEN.findall(text)
    if not parts:
        return None
    total = 0.0
    for n, unit in parts:
        n, u = float(n), (unit or unit_default).lower()[:1]
        total += n if u == "d" else n * 365 if u == "y" else (n / 12 * 365 if n % 12 == 0 else n * 30)
    return int(round(total))


def _clean(label: str) -> str:
    s = str(label).replace("\xa0", " ").replace("–", "-").replace("—", "-").replace("≤", "<=")
    s = re.sub(r"\([^)]*\)|[*#$@]", " ", s)  # notes such as '(MACAD)' or footnote marks
    s = re.sub(r"(?i)\bbob\b.*$", "", s)  # product names after the tenor
    s = s.lower()
    s = re.sub(r"(\d+)\s*days?\s*/\s*one\s+year", r"\1 days", s)  # '365 days/ One Year'
    for w, n in (("one", 1), ("two", 2), ("three", 3), ("five", 5), ("ten", 10)):
        s = re.sub(rf"\b{w}\b(?=\s*(year|month|day))", str(n), s)
    s = re.sub(r"\b(only|inclusive of|and inclusive of)\b", " ", s)
    s = re.sub(r"(\d)(days?|months?|years?)", r"\1 \2", s)  # '280Days'
    return re.sub(r"\s+", " ", s).strip()


def parse_tenor(label: str) -> tuple[int | None, int | None]:
    s = _clean(label)
    if not s or not re.search(r"\d", s):
        return None, None
    s = re.sub(r"(?:\band|&)\s*above\s+and\b", " to ", s)  # '271 days & above and less than 1 year'
    s = re.sub(r"(?:\band\s+above\b|&\s*above\b|\bonwards\b|\bbut\b)", " ", s)  # '61 months and above Upto 10 Yrs', '2 Years & above to <3 Years'
    lo_excl = bool(re.match(r"^(above|more than|over|exceeding|beyond|>(?!=))", s))
    s = re.sub(r"^(above|more than|over|exceeding|beyond|>=|>)\s*", "", s)
    s = re.sub(r"\b(and\s+)?(up\s*to|upto|till|until)\b", " to ", s)
    s = re.sub(r"\b(less than|below|under)\b", "<", s)
    s = re.sub(r"<=", " to ", s)
    m = re.split(r"\s+to\s+|\s*-\s*|\s*<\s*", s, maxsplit=1)
    sep_excl = False
    if len(m) == 2:
        sep = s[len(m[0]) : len(s) - len(m[1])]
        sep_excl = "<" in sep
    lo_txt, hi_txt = (m[0], m[1]) if len(m) == 2 else (m[0], "")
    hi_excl = sep_excl or hi_txt.strip().startswith("<")
    hi_txt = hi_txt.lstrip("< ").strip()
    unit_hi = (re.findall(_UNIT, hi_txt, re.I) or re.findall(_UNIT, lo_txt, re.I) or ["d"])[-1]
    unit_lo = (re.findall(_UNIT, lo_txt, re.I) or [unit_hi])[-1]
    if not hi_txt:  # one period: '1 year', '500 days', 'Above 1000 days'?
        d = _days(lo_txt, unit_lo)
        if d is None:
            return None, None
        return (d + 1, None) if lo_excl else (d, d)
    lo, hi = _days(lo_txt, unit_lo), _days(hi_txt, unit_hi)
    if lo is None or hi is None:
        return None, None
    if lo_excl:
        lo += 1
    if hi_excl:
        hi -= 1
    return lo, hi


MAX_TENOR_DAYS = 3650  # 10 years: the longest FD tenor banks offer


def tenor_rows(labels: list[str]):
    """[(label, lo, hi)] in order + notes. A row that starts on the day the previous row ended starts the next day; an open last row
    ('Above 5 years') runs to 10 years. Both are reported."""
    out, notes, prev = [], [], None
    for k, lab in enumerate(labels):
        lo, hi = parse_tenor(lab)
        if prev is not None and lo is not None and lo == prev:
            notes.append(f"'{lab}' starts on day {lo}, the last day of the previous row - taken to start on day {lo + 1}")
            lo += 1
        if hi is None and lo is not None and k == len(labels) - 1 and lo < MAX_TENOR_DAYS:
            notes.append(f"'{lab}' has no upper limit - taken up to {MAX_TENOR_DAYS} days (10 years)")
            hi = MAX_TENOR_DAYS
        out.append((lab, lo, hi))
        prev = hi if hi is not None else prev
    return out, notes


def tenor_problems(rows) -> list[str]:
    """Gaps / overlaps / unreadable labels in [(label, lo, hi)]."""
    out, prev = [], None
    for lab, lo, hi in rows:
        if lo is None or hi is None or hi < lo:
            out.append(f"unreadable tenor '{lab}'")
            continue
        if prev is not None and lo != prev + 1:
            out.append(f"tenor gap/overlap before '{lab}' (previous row ends at day {prev}, this one starts at day {lo})")
        prev = hi
    return out
