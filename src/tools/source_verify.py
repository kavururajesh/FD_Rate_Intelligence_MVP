"""Independent accuracy check of the stored rates against what the banks publish.

The collectors read each bank's page / PDF with the bank scrapers. This module does NOT use those parsers: it re-opens the same page or PDF,
takes its plain text, and asks one question for every stored rate - "is this exact number printed in the row of the same period / amount band?".
Callable and non-callable are verified source by source, never mixed (each stored source id is one bank + one deposit type).

Per bank the way a rate is published decides the reader (see `READERS`):
  pdf     the rate card is a PDF (Axis, IDFC FIRST, IndusInd, PNB, Punjab & Sind, RBL, HSBC)      -> tenor row: stored rates == the PDF's run of numbers
  tabs    one table per amount tab, tab clicked one by one (ICICI)                                -> the exact cell of the clicked tab
  sbi     3-25 Cr from the page, every band above 25 Cr from its own PDF (SBI)
  rows    a normal page table (AU, Bank of Baroda [both pages], Bank of Maharashtra, Canara, HDFC, Kotak) -> rate printed in the matching row
Sberbank is read from a different network and is not part of this check.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

import pandas as pd

from src.config import settings as S
from src.config.logging_config import get_logger
from src.domain import market as M

log = get_logger(__name__)

NUM = re.compile(r"\d+(?:\.\d+)?")
SPLIT_DECIMAL = re.compile(r"(\d) \.(\d)")  # some PDFs print '4 .50' for 4.50
AMOUNT_TAB = re.compile(r"^((less|more) than.*cr\.?|[\d.]+\s*-\s*<?\s*[\d.]+\s*cr\.?)$", re.I)

# every table row (cell by cell, so neighbouring cells never run together: '5.5' '5.6' must not become '5.55.6'), list item and paragraph
JS_ROWS = r"""() => [...document.querySelectorAll('tr,[role=row],li,p')].map(
  e => (e.matches('tr,[role=row]') ? [...e.children].map(c => c.textContent) : [e.textContent]).join(' ').replace(/\s+/g, ' ').trim())"""
READER_NAMES = ("rows", "pdf", "pdf_viewer", "tabs", "sbi")  # `verify: {reader: ...}` in config/banks.yaml (default: pdf if the url is a PDF, else rows)
PNB_VIEWER = re.compile(r"fileUrl\s*=\s*`([^`]*downloadprocess\.aspx\?fid=[^`]+)`")  # a page whose PDF viewer loads the rate card


@dataclass
class Result:
    source_id: str
    bank: str
    deposit_type: str
    reader: str
    checked: int = 0
    matched: int = 0
    unmatched: list[str] = field(default_factory=list)
    note: str = ""

    @property
    def ok(self) -> bool:
        return self.checked > 0 and not self.unmatched and not self.note.startswith("could not")


# ---------------------------------------------------------------- pure matching helpers (unit-tested, no browser)
def numbers(text: str) -> list[float]:
    """All numbers in a text line, repairing split decimals ('4 .50' -> 4.50)."""
    return [float(x) for x in NUM.findall(SPLIT_DECIMAL.sub(r"\1.\2", str(text)))]


def contains_run(haystack: list[float], needle: list[float]) -> bool:
    """True when `needle` appears as one unbroken run inside `haystack` (rates compared to 1e-9)."""
    n = len(needle)
    return n > 0 and any(all(abs(haystack[i + j] - needle[j]) < 1e-9 for j in range(n)) for i in range(len(haystack) - n + 1))


def stored_run(g: pd.DataFrame) -> list[float]:
    """The stored rates of one period row, in amount order (one value per distinct amount band)."""
    return [float(r) for r in g.sort_values("amt_lo").drop_duplicates("amt_lo").rate]


def _without(nums: list[float], key: list[float]) -> list[float]:
    """`nums` with the period's own numbers taken out (first unbroken occurrence, else each one once), so only rates are left."""
    n = len(key)
    for i in range(len(nums) - n + 1):
        if nums[i : i + n] == key:
            return nums[:i] + nums[i + n :]
    rest = list(nums)
    for k in key:
        rest.remove(k)
    return rest


def row_values(lines: list[str], label: str) -> list[list[float]]:
    """For a period row: every number list of a line that carries the row's period numbers, wherever the label sits in the line (wording differs
    between banks: '121 days to 150 days' / '121 days 150 days' / a Hindi label with the same digits). Consecutive duplicate lines are dropped,
    and two lines of the same row are also offered joined, because a wide table can be split over two PDF pages."""
    key = numbers(label)
    hits: list[list[float]] = []
    for line in lines:
        nums = numbers(line)
        if key and all(k in nums for k in key):
            vals = _without(nums, key)
            if not hits or vals != hits[-1]:
                hits.append(vals)
    return hits + [a + b for a in hits for b in hits if a is not b]


def tenor_row_ok(g: pd.DataFrame, label: str, lines: list[str]) -> bool:
    """A stored period row is right when its rates (amount order) are an unbroken run of the numbers printed on that period's PDF line
    (a '< 3 Cr' column that is not stored simply lies outside the run)."""
    want = stored_run(g)
    return any(contains_run(v, want) for v in row_values(lines, label))


def row_cell_ok(rows: list[tuple[str, set[str]]], rate: float, keys: list[set[str]], words: tuple[str, ...] = ()) -> bool:
    """A rate printed in a page row that also carries the cell's period numbers or amount numbers, or - for a label without digits such as
    'One Year' - the label's own words."""
    forms = {f"{rate:.2f}", f"{rate:.1f}", f"{rate:g}"}
    return any((nums & forms) and (any(k and k <= nums for k in keys) or any(w and w in text.lower() for w in words)) for text, nums in rows)


# ---------------------------------------------------------------- readers (browser)
class Reader:
    """Opens pages and PDFs through the project's browser (same Edge / proxy settings as the collectors)."""

    def __init__(self):
        from src.tools.browser import BrowserManager

        self.bm = BrowserManager()
        self._page_cache: dict[str, list[tuple[str, set[str]]]] = {}
        self._pdf_cache: dict[str, list[str]] = {}

    def close(self):
        self.bm.close()

    def _open(self, url: str):
        page = self.bm.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=90000)
        try:
            page.wait_for_load_state("networkidle", timeout=30000)
        except Exception:
            pass
        for _ in range(5):
            page.mouse.wheel(0, 2500)
            page.wait_for_timeout(1000)
        page.wait_for_timeout(3000)
        return page

    def html(self, url: str) -> str:
        page = self._open(url)
        try:
            return page.content()
        finally:
            page.close()

    def rows(self, url: str) -> list[tuple[str, set[str]]]:
        """Every table row / list item / paragraph of the page as (text, set of number strings)."""
        if url not in self._page_cache:
            page = self._open(url)
            try:
                texts: list[str] = []
                for fr in page.frames:
                    try:
                        texts += fr.evaluate(JS_ROWS)
                    except Exception:
                        continue
            finally:
                page.close()
            self._page_cache[url] = [(t, set(re.findall(r"\d+(?:\.\d+)?", SPLIT_DECIMAL.sub(r"\1.\2", t)))) for t in texts if t]
        return self._page_cache[url]

    def pdf_lines(self, url: str) -> list[str]:
        if url not in self._pdf_cache:
            import pdfplumber

            page = self.bm.new_page()
            try:
                data = page.context.request.get(url, timeout=90000).body()
            finally:
                page.close()
            lines: list[str] = []
            with pdfplumber.open(io.BytesIO(data)) as pdf:
                for pg in pdf.pages:
                    for table in pg.extract_tables():
                        lines += [" ".join((c or "").replace("\n", " ") for c in row) for row in table]
                    lines += (pg.extract_text() or "").splitlines()
            self._pdf_cache[url] = lines
        return self._pdf_cache[url]

    def links(self, page_url: str, pattern: str) -> list[str]:
        base = re.match(r"https?://[^/]+", page_url).group(0)
        found = []
        for m in re.finditer(r"[\"'(]((?:https?:)?//[^\"')]*|/[^\"')]*)", self.html(page_url)):
            if re.search(pattern, m.group(1)):
                v = m.group(1)
                found.append("https:" + v if v.startswith("//") else base + v if v.startswith("/") else v)
        return list(dict.fromkeys(found))


# ---------------------------------------------------------------- the four readers' checks
def _pdf_source(rd: Reader, spec: dict) -> list[str]:
    """The PDF text of a source: the url itself, the PDF its page's viewer loads, or every PDF the page links that matches `link`."""
    url = spec["url"]
    if url.lower().split("?")[0].endswith(".pdf"):
        return rd.pdf_lines(url)
    if spec["reader"] == "pdf_viewer":
        m = PNB_VIEWER.search(rd.html(url))
        return rd.pdf_lines(re.match(r"https?://[^/]+", url).group(0) + m.group(1)) if m else []
    lines: list[str] = []
    for link in rd.links(url, spec.get("link") or r"\.pdf"):
        lines += rd.pdf_lines(link)
    return lines


def check_pdf(rd: Reader, spec: dict, g: pd.DataFrame, res: Result) -> None:
    lines = _pdf_source(rd, spec)
    if not lines:
        res.note = "could not find the PDF"
        return
    for label, tg in g.groupby("tenor_label"):
        res.checked += 1
        if tenor_row_ok(tg, str(label), lines):
            res.matched += 1
        else:
            res.unmatched.append(f"{label}: {stored_run(tg)}")


def check_rows(rd: Reader, urls: list[str], g: pd.DataFrame, res: Result) -> None:
    rows = [r for u in urls for r in rd.rows(u)]
    for cell in g[["amt_label", "tenor_label", "amt_lo", "rate"]].drop_duplicates().itertuples():
        res.checked += 1
        keys = [set(re.findall(r"\d+(?:\.\d+)?", str(cell.tenor_label))), set(re.findall(r"\d+(?:\.\d+)?", str(cell.amt_label))) | {f"{cell.amt_lo:g}"}]
        word = str(cell.tenor_label).strip().lower() if not keys[0] else ""
        if row_cell_ok(rows, float(cell.rate), keys, (word,)):
            res.matched += 1
        else:
            res.unmatched.append(f"{cell.amt_label} | {cell.tenor_label} = {cell.rate:g}")


def check_icici_tabs(rd: Reader, url: str, g: pd.DataFrame, noncallable: bool, res: Result) -> None:
    page = rd._open(url)
    norm = lambda s: re.sub(r"\s+", "", str(s).lower())  # noqa: E731
    try:
        tabs = [
            t
            for t in dict.fromkeys(
                page.evaluate(
                    "() => [...document.querySelectorAll('a,button,li,span,div,label')].filter(e => !e.children.length).map(e => e.textContent.trim()).filter(t => t.length < 30)"
                )
            )
            if AMOUNT_TAB.match(t)
        ]
        tables = {}
        for tab in tabs:
            try:
                page.get_by_text(tab, exact=True).first.click(timeout=8000)
            except Exception:
                continue
            page.wait_for_timeout(1200)
            tables[norm(tab)] = page.evaluate(
                "() => [...document.querySelectorAll('table tr')].filter(r => r.offsetParent !== null).map(r => [...r.querySelectorAll('th,td')].map(c => c.textContent.replace(/\\s+/g, ' ').trim()))"
            )
    finally:
        page.close()
    for cell in g.itertuples():
        res.checked += 1
        hit = False
        for c in tables.get(norm(cell.amt_label), []):
            # callable | tenure | non-callable (from 3 Cr);  tenure | callable (below 3 Cr)
            if len(c) >= 3 and norm(c[1]) == norm(cell.tenor_label):
                hit = hit or numbers(c[2] if noncallable else c[0]) == [float(cell.rate)]
            elif len(c) == 2 and norm(c[0]) == norm(cell.tenor_label) and not noncallable:
                hit = hit or numbers(c[1]) == [float(cell.rate)]
        if hit:
            res.matched += 1
        else:
            res.unmatched.append(f"{cell.amt_label} | {cell.tenor_label} = {cell.rate:g}")
    res.note = f"{len(tabs)} amount tabs clicked"


def check_sbi(rd: Reader, url: str, g: pd.DataFrame, noncallable: bool, res: Result) -> None:
    """Rs 3-25 Cr is a page table; every band above 25 Cr has its own PDF ('Please click here to view the interest rates').
    In those PDFs a line reads  <callable public> <callable FI> | tenor | <non-callable public> <non-callable FI>,  so the deposit type is the
    column: callable = the value just before the tenor, non-callable = the value just after it."""
    page = rd._open(url)
    try:
        pdfs = list(
            dict.fromkeys(
                page.evaluate("() => [...document.querySelectorAll('a')].filter(a => /view the interest rates/i.test(a.textContent)).map(a => a.href)")
            )
        )
    finally:
        page.close()
    pdf_lines = [numbers(line) for link in pdfs for line in rd.pdf_lines(link)]
    page_rows = rd.rows(url)
    for (label, lo), cg in g.groupby(["tenor_label", "amt_lo"]):
        res.checked += 1
        rate, key = float(cg.rate.iloc[0]), numbers(str(label))
        if lo >= 25:
            hit = False
            for n in pdf_lines:
                at = next((i for i in range(len(n) - len(key) + 1) if n[i : i + len(key)] == key), None)
                if at is None:
                    continue
                cell = n[at + len(key)] if noncallable and at + len(key) < len(n) else (n[at - 2] if not noncallable and at >= 2 else None)
                hit = hit or (cell is not None and abs(cell - rate) < 1e-9)
        else:
            hit = row_cell_ok(page_rows, rate, [{f"{k:g}" for k in key}])
        if hit:
            res.matched += 1
        else:
            res.unmatched.append(f"{label} | from ₹{lo:g} Cr = {rate:g}")
    res.note = f"{len(pdfs)} band PDFs"


# ---------------------------------------------------------------- entry point
def _current(rd: Reader, sid: str, spec: dict) -> dict:
    """A bank that publishes a new dated PDF each time (IDFC FIRST) is checked against the sheet linked today, found the same way its scraper finds it."""
    import importlib

    try:
        mod = importlib.import_module(f"src.scrapers.banks.{sid.split('_')[0]}")
        url = mod.current_sheet_url(rd.html(mod.RATE_PAGE)) if hasattr(mod, "current_sheet_url") else ""
    except Exception as e:  # the page or module is not available: check against the configured address
        log.warning("verify %s: today's sheet could not be looked up (%s)", sid, type(e).__name__)
        url = ""
    return {**spec, "url": url, "pages": [url]} if url else spec


def verify(df: pd.DataFrame, specs: dict[str, dict], only: list[str] | None = None, skip_banks: tuple[str, ...] = ("Sberbank",)) -> list[Result]:
    """Verify every stored source of `df` (Sberbank excluded) against its bank page / PDF. `specs` = {source_id: {url, reader, link}} from
    config/banks.yaml (see `specs_from_config`)."""
    out: list[Result] = []
    rd = Reader()
    try:
        for sid, g in df[~df.bank.isin(skip_banks)].groupby("source_id", sort=False):
            if only and sid not in only:
                continue
            spec = _current(rd, sid, specs[sid])
            res = Result(sid, str(g.bank.iloc[0]), M.product_class(g["product"].iloc[0]), spec["reader"])
            try:
                if spec["reader"] in ("pdf", "pdf_viewer"):
                    check_pdf(rd, spec, g, res)
                elif spec["reader"] == "tabs":
                    check_icici_tabs(rd, spec["url"], g, sid.endswith("noncallable"), res)
                elif spec["reader"] == "sbi":
                    check_sbi(rd, spec["url"], g, sid.endswith("noncallable"), res)
                else:
                    check_rows(rd, spec["pages"], g, res)
            except Exception as e:  # one unreachable bank must not stop the others
                res.note = f"could not verify: {type(e).__name__}: {str(e).splitlines()[0][:100]}"
                log.warning("verify %s: %s", sid, res.note)
            out.append(res)
    finally:
        rd.close()
    return out


def report(results: list[Result]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            dict(
                source_id=r.source_id,
                deposit_type=r.deposit_type,
                reader=r.reader,
                checked=r.checked,
                matched=r.matched,
                unmatched=len(r.unmatched),
                result="OK" if r.ok else "CHECK",
                note=r.note,
            )
            for r in results
        ]
    )


def specs_from_config() -> dict[str, dict]:
    """{source_id: {url, reader, link, pages}} for every source in config/banks.yaml. A bank (or a source) may set
    `verify: {reader: rows|pdf|pdf_viewer|tabs|sbi, link: <regex of the PDF links on the page>, pages: [extra urls]}`; nothing to set for a normal page."""
    import yaml

    cfg = yaml.safe_load(S.BANKS_FILE.read_text(encoding="utf-8")) or {}
    specs: dict[str, dict] = {}
    for bank in cfg.get("banks", []):
        for src in bank.get("sources", []):
            if not src.get("url"):
                continue
            v = {**(bank.get("verify") or {}), **(src.get("verify") or {})}
            reader = v.get("reader") or ("pdf" if src["url"].lower().split("?")[0].endswith(".pdf") else "rows")
            if reader not in READER_NAMES:
                raise ValueError(f"{src['id']}: unknown verify reader '{reader}' (use one of {', '.join(READER_NAMES)})")
            specs[src["id"]] = {"url": src["url"], "reader": reader, "link": v.get("link", ""), "pages": [src["url"], *v.get("pages", [])]}
    return specs
