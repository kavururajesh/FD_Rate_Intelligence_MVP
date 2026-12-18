"""Amount-slab headers -> half-open ranges in Rs crore (amount_min_cr <= deposit < amount_max_cr). Shared by every scraper.

parse_band(text)   one slab written in words, e.g. 'Above Rs.3.50 Cr to Rs. 4 Cr', '3 Cr to <=5 Cr', 'Rs. 3 Cr. & above but less than Rs. 5 Cr.',
                   '10 Crore & Above - upto 25 Crore', '₹ 3 Cr < ₹ 5 Cr', 'Above ₹1000 Cr', '200.00 Cr and Above'.
slab_in(text)      the slab at the END of a noisy header (PDF headers often pick up words of a title that wraps across the columns);
                   returns parse_band of that part, or None."""

import re

from src.scrapers.common.pdf_grid import parse_band as _parse

_MONEY = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(?:crores?\b|crs\b\.?|cr\b\.?|करोड़)", re.I)


def _plain(text: str) -> str:
    t = re.sub(r"(?<=\d),(?=\d{3}\b)", "", str(text))  # 1,000 -> 1000
    return re.sub(r"\s+", " ", t).strip()


def parse_band(text: str) -> dict | None:
    t = _plain(text)
    t = re.sub(r"(?i)\bbut\b", " ", t)
    t = re.sub(r"(?i)&\s*above\s*(?=-|\bto\b|\bupto\b)", " ", t)  # '10 Crore & Above - upto 25 Crore': lower bound included
    t = re.sub(r"(?i)\bupto\b|\bup to\b", " to ", t)
    return _parse(t)


def slab_in(text: str) -> dict | None:
    t = _plain(text)
    ms = list(_MONEY.finditer(t))
    if not ms:
        return None
    last = ms[-1]
    first = last
    if len(ms) >= 2 and re.search(r"(?i)(\bto\b|<|-|\bupto\b|\bup to\b|\bbelow\b|\bless than\b)\s*(?:₹|rs\.?|inr)?\s*$", t[ms[-2].end() : last.start()]):
        first = ms[-2]
    start = first.start()
    pre = re.search(r"(?i)(\babove\b|\bmore than\b|\bover\b|>=?|₹|\brs\.?|\binr\b)[\s₹]*(?:rs\.?\s*)?$", t[max(0, start - 14) : start])
    if pre:
        start = max(0, start - 14) + pre.start()
    tail = re.match(r"(?i)\s*(?:&|and)\s*above|\s*(?:से\s*)?अधिक", t[last.end() :])
    end = last.end() + (tail.end() if tail else 0)
    return parse_band(t[start:end])
