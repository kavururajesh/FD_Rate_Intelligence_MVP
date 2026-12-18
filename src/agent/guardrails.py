"""Grounding check: every figure the LLM writes must come from tool output (or the question). No figure, no trust."""

import re
from collections.abc import Iterable

NUM = re.compile(r"(?<![\w.])-?\d+(?:,\d{3})*(?:\.\d+)?")


def numbers(text: str) -> list[float]:
    out = []
    for m in NUM.findall(str(text)):
        try:
            out.append(float(m.replace(",", "")))
        except ValueError:
            pass
    return out


def _strip_markers(text: str) -> str:
    return re.sub(r"(?m)^\s*(?:[-*•]|\d{1,2}[.)])\s+", "", text)  # list numbering is not data


_STOP = set(
    "this that with from have has the and for are was were than more less rate rates bank banks percent about "
    "highest lowest best over under above below across which their there also only into when what where".split()
)
_UNITS = re.compile(
    r"^\s*(?:banks?|tenors?|slabs?|sources?|rates?|years?|yrs?|months?|days?|d\b|cr\b|crore|places?|positions?|"
    r"rows?|points?|pp\b|times|of\b|out of|st\b|nd\b|rd\b|th\b)",
    re.I,
)
_BEFORE = re.compile(r"(?:top|rank(?:ed|s)?|no\.?|number|#|tier|slab|step|total|all|of|and|to|in|at|for|by|about|over|under)\s*$", re.I)


def _small_int_ok(text: str, start: int, end: int) -> bool:
    """A whole number <= 12 is a harmless count ('top 3', '1 year', '10 Cr') only when its wording says so; otherwise it must be in the evidence."""
    return bool(_UNITS.match(text[end : end + 14]) or _BEFORE.search(text[max(0, start - 10) : start]))


def _tokens(text: str):
    return {w for w in re.findall(r"[a-z]{4,}", text.lower()) if w not in _STOP}


def _misattributed(sentence: str, n: float, lines: list[str], tol: float) -> bool:
    """True when the figure exists in the evidence only on lines about something else than what the sentence talks about
    (e.g. the answer gives Bank A the rate that the data shows for Bank B). Conservative: needs a recognisable entity."""
    toks = _tokens(sentence)
    holders = [ln for ln in lines if any(abs(n - k) <= tol for k in numbers(ln))]
    if not holders or not toks:
        return False
    if any(toks & _tokens(ln) for ln in holders):
        return False
    known = set().union(*[_tokens(ln) for ln in lines]) if lines else set()
    return bool(toks & known)  # the sentence names something the data knows, but not for this figure


def unverified_numbers(answer: str, evidence: Iterable[str], tol: float = 0.006) -> list[float]:
    """Figures in `answer` that the evidence does not support: (1) the number is not in the evidence at all, or (2) it is, but only on
    lines about a different bank/product than the sentence. Small whole numbers are ignored only when used as counts or units."""
    evidence = list(evidence)
    lines = [ln for e in evidence for ln in str(e).splitlines() if ln.strip()]
    known = set()
    for e in evidence:
        known.update(numbers(e))
    text = _strip_markers(answer)
    bad = []
    for m in NUM.finditer(text):
        try:
            n = float(m.group(0).replace(",", ""))
        except ValueError:
            continue
        in_known = any(abs(n - k) <= tol for k in known)
        if float(n).is_integer() and abs(n) <= 12 and not in_known and _small_int_ok(text, m.start(), m.end()):
            continue
        if not in_known:
            wrong = True
        else:
            a = text.rfind(".", 0, m.start())
            a = max(a, text.rfind("\n", 0, m.start())) + 1
            b = min([x for x in (text.find(".\n", m.end()), text.find("\n", m.end())) if x != -1] or [len(text)])
            wrong = _misattributed(text[a:b], n, lines, tol) if (not float(n).is_integer() or abs(n) > 12) else False
        if wrong and n not in bad:
            bad.append(n)
    return bad
