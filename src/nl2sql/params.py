"""Reads amount, tenor, bank and count out of a plain-English question. Strict: a value is used only if it is clearly written."""

import re
from datetime import date, timedelta

_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12}
_NUM = r"(\d+(?:\.\d+)?|" + "|".join(_WORDS) + r")"
MONTH_DAYS = {1: 30, 2: 60, 3: 90, 4: 120, 5: 150, 6: 180, 7: 210, 8: 240, 9: 270, 10: 300, 11: 330, 12: 365}


def _n(s: str) -> float:
    return float(_WORDS.get(s.lower(), s)) if not s.replace(".", "").isdigit() else float(s)


def amount(q: str) -> float | None:
    m = re.search(_NUM + r"\s*(?:cr|crs|crore|crores)\b", q, re.I)
    v = _n(m.group(1)) if m else None
    return v if v and 0 < v <= 10000 else None


def tenor(q: str) -> int | None:
    m = re.search(_NUM + r"\s*[- ]?\s*(years?|yrs?|y)\b", q, re.I)
    if m:
        d = int(round(_n(m.group(1)) * 365))
        return d if 0 < d <= 3650 else None
    m = re.search(_NUM + r"\s*[- ]?\s*(months?|mos?|m)\b", q, re.I)
    if m:
        k = _n(m.group(1))
        return MONTH_DAYS.get(int(k)) if k == int(k) else None
    m = re.search(_NUM + r"\s*[- ]?\s*(days?|d)\b", q, re.I)
    if m and _n(m.group(1)) == int(_n(m.group(1))) and 0 < _n(m.group(1)) <= 3650:
        return int(_n(m.group(1)))
    return None


def count(q: str) -> int | None:
    m = re.search(r"\b(?:top|first|best|worst|lowest|highest)\s+" + _NUM, q, re.I)
    return max(1, min(50, int(_n(m.group(1))))) if m else None


def bank(q: str, banks: list[str]) -> str | None:
    """Longest bank name (or its short form without 'Bank') that appears as whole words. Sberbank itself is never a 'bank' parameter."""
    low, best = q.lower(), None
    for b in banks:
        if b.lower().startswith("sber"):
            continue
        for key in {b.lower(), re.sub(r"\s*bank\b", "", b.lower()).strip(), re.sub(r"[^a-z ]", "", b.lower()).strip()}:
            if key and re.search(r"(?<![a-z0-9])" + re.escape(key) + r"(?![a-z0-9])", low) and (best is None or len(key) > best[0]):
                best = (len(key), b)
    return best[1] if best else None


def deposit_type(q: str) -> str | None:
    """'callable', 'noncallable' or 'best' (both types) when the question says so, else None."""
    low = q.lower()
    non = re.search(r"\bnon[\s-]*(callable|withdrawable)|\block(ed)?[\s-]*in\b", low)
    plain = re.search(r"(?<!non)(?<!non[\s-])\b(callable|withdrawable)", low)
    if non and plain or re.search(r"\b(both|any|either|all) (deposit )?types?\b", low):
        return "best"
    return "noncallable" if non else "callable" if plain else None


FOLLOW_UP = re.compile(r"^\s*(and|also|then|now|what about|how about|same|what if|for)\b", re.I)


def with_context(q: str, earlier: list[str]) -> str:
    """A follow-up such as 'And for 90 days?' with the amount, period and deposit type of the question before it added in words.
    Only what the new question leaves out is added; a complete question is returned unchanged."""
    if not earlier or not FOLLOW_UP.match(q):
        return q
    have, add = (amount(q), tenor(q), deposit_type(q)), []
    for past in reversed(earlier):
        a, t, d = amount(past), tenor(past), deposit_type(past)
        if have[0] is None and a:
            add.append(f"{a:g} crore")
        if have[1] is None and t:
            add.append(f"{t} days")
        if have[2] is None and d:
            add.append({"noncallable": "non-callable", "best": "both types"}.get(d, d))
        if add:
            break
    return f"{q} (same deposit as before: {', '.join(add)})" if add else q


_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def dates(q: str, today: date | None = None) -> list[str]:
    """Calendar days written in a question, as ISO dates, in the order they appear: 2026-12-05, 5 Dec (2026), Dec 5, yesterday, today,
    N days/weeks/months ago, last week, last month. A day without a year means the latest such day not in the future."""
    today, low, found = today or date.today(), q.lower(), []

    def add(pos, d):
        found.append((pos, d))

    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", low):
        try:
            add(m.start(), date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
        except ValueError:
            pass
    mon = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b\.?"
    low = re.sub(r"(\d)\s*(st|nd|rd|th)\s+of\s+", r"\1\2 ", low)  # 9th of December
    nth, join = r"(\d{1,2})(?:st|nd|rd|th)?", r"\s*(?:and|to|till|until|through|with|vs\.?|versus|&|-|\u2013)\s*(?:the\s+)?"
    # two days that share one month: "9 and 16 December 2026", "9-16 Dec", "December 9 and 16, 2026"
    low = re.sub(rf"(?<![\d-]){nth}{join}{nth}\s+{mon}(,?\s+\d{{4}})?\b", lambda m: f"{m[1]} {m[3]}{m[4] or ''} and {m[2]} {m[3]}{m[4] or ''}", low)
    low = re.sub(rf"\b{mon}\s+{nth}{join}{nth}(?!\d)(?!\s*(?:cr|day|month|year|bank|{mon}))(,?\s+\d{{4}})?", lambda m: f"{m[2]} {m[1]}{m[5] or ''} and {m[3]} {m[1]}{m[5] or ''}", low)
    pats = [(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+{mon}(?:,?\s+(\d{{4}}))?\b", "dmy"), (rf"\b{mon}\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?\b", "mdy")]
    for pat, kind in pats:
        for m in re.finditer(pat, low):
            dd, mm, yy = (m.group(1), m.group(2), m.group(3)) if kind == "dmy" else (m.group(2), m.group(1), m.group(3))
            try:
                y = int(yy) if yy else today.year
                d = date(y, _MONTHS[mm[:3]], int(dd))
                if not yy and d > today:
                    d = date(y - 1, d.month, d.day)
                add(m.start(), d)
            except ValueError:
                pass
    for m in re.finditer(r"\b(\d+)\s+(day|week|month)s?\s+ago\b", low):
        n = int(m.group(1)) * {"day": 1, "week": 7, "month": 30}[m.group(2)]
        add(m.start(), today - timedelta(days=n))
    for word, back in (("yesterday", 1), ("last week", 7), ("last month", 30), ("today", 0)):
        for m in re.finditer(r"\b" + word + r"\b", low):
            add(m.start(), today - timedelta(days=back))
    seen, out = set(), []
    for _, d in sorted(found):
        if d.isoformat() not in seen:
            seen.add(d.isoformat())
            out.append(d.isoformat())
    return out


def extract(q: str, banks: list[str]) -> dict[str, object]:
    out = dict(amount=amount(q), tenor=tenor(q), n=count(q), bank=bank(q, banks))
    days = dates(q)
    if days:
        out["date"] = days[0]
    if len(days) >= 2:
        out["date_from"], out["date_to"] = days[0], days[-1]
    return {k: v for k, v in out.items() if v is not None}
