"""Shared plumbing for bank scrapers, so a bank file only contains what is special about that bank.

A bank module defines:
    NAME = "kotak"
    BANK = "Kotak Mahindra"
    def collect(ctx) -> None        # reads the bank's page/PDF and calls ctx.add(...) once per rate; ctx.note()/ctx.problem() for the report
and ends with:
    if __name__ == "__main__":
        run(NAME, BANK, collect)
run() parses the standard command line (--out-dir, --channel, --headed, plus --offline DIR to read saved copies), writes the Excel file in the
standard schema (common/schema.py) and exits non-zero when nothing usable was found or a check failed, so the pipeline keeps the last verified
data for that bank instead."""

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

from src.scrapers.common import http
from src.scrapers.common.bands import parse_band
from src.scrapers.common.schema import save_rates
from src.scrapers.common.tenor import tenor_problems, tenor_rows


class Context:
    def __init__(self, name: str, bank: str, out_dir: Path, offline: Path | None, stamp: str):
        self.name, self.bank, self.out_dir, self.offline, self.stamp = name, bank, out_dir, offline, stamp
        self.channel, self.headed = "", False
        self.rows: list[dict] = []
        self.notes: list[str] = []
        self.problems: list[str] = []
        self.sources: list[str] = []

    # ---------------- fetching (live, or from saved copies with --offline) ----------------
    def get(self, url: str, save_as: str = "") -> bytes:
        """Bytes of a page or PDF. Live: HTTPS download (saved to the output folder as proof). Offline: the file `save_as` from --offline DIR."""
        if self.offline is not None:
            for p in (self.offline / save_as, self.offline / f"{self.name}_{save_as}"):  # plain name, or the proof copy a live run saved
                if p.exists():
                    return p.read_bytes()
            raise FileNotFoundError(f"offline copy missing: {self.offline / save_as}")
        data = http.get(url).content
        if save_as:
            (self.out_dir / f"{self.name}_{save_as}").write_bytes(data)
        self.sources.append(url)
        return data

    def get_text(self, url: str, save_as: str = "") -> str:
        return self.get(url, save_as).decode("utf-8", errors="ignore")

    def render(self, url: str, save_as: str = "", wait_ms: int = 3000) -> str:
        """HTML of a page after the browser has run its scripts (for pages that build their tables with JavaScript).
        Uses the installed Edge (--channel) with a visible window when --headed is given; saved as proof (page + screenshot)."""
        if self.offline is not None:
            return self.get(url, save_as).decode("utf-8", errors="ignore")
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = None
            for ch in ([self.channel] if self.channel else []) + [None]:
                try:
                    browser = p.chromium.launch(headless=not self.headed, **({"channel": ch} if ch else {}))
                    break
                except Exception:
                    continue
            if browser is None:
                raise RuntimeError("no browser could be started (install Edge or run: playwright install chromium)")
            try:
                page = browser.new_context(viewport={"width": 1500, "height": 1000}, user_agent=http.UA).new_page()
                page.goto(url, wait_until="load", timeout=90000)
                try:
                    page.wait_for_load_state("networkidle", timeout=15000)
                except Exception:
                    pass
                page.wait_for_timeout(wait_ms)
                for _ in range(6):
                    page.mouse.wheel(0, 1500)
                    page.wait_for_timeout(250)
                html = page.content()
                if save_as:
                    (self.out_dir / f"{self.name}_{save_as}").write_text(html, encoding="utf-8")
                    try:
                        page.screenshot(path=str(self.out_dir / f"{self.name}_page.png"), full_page=True)
                    except Exception:
                        pass
            finally:
                browser.close()
        self.sources.append(url)
        return html

    # ---------------- results ----------------
    def note(self, text: str):
        self.notes.append(text)

    def problem(self, text: str):
        self.problems.append(text)

    def add_grid(
        self,
        product: str,
        labels: list[str],
        columns: list[str],
        values: list[list[float | None]],
        effective: str,
        url: str,
        extra: dict | None = None,
        band_parser=parse_band,
        what: str = "",
    ) -> int:
        """One rate grid (tenor rows x amount-slab columns). Checks it (slab headers readable and joined, tenors readable and joined) and adds
        its rates. Returns the number of rates added (0 when the grid failed a check - the reason is recorded)."""
        what = what or f"{product} grid"
        bands = [band_parser(c) for c in columns]
        bad = [c for c, b in zip(columns, bands) if b is None]
        if bad:
            self.problem(f"{what}: unreadable amount slab header(s): " + "; ".join(repr(c[:80]) for c in bad))
            return 0
        order = sorted(range(len(bands)), key=lambda k: bands[k]["amount_min_cr"])
        for a, b in zip(order, order[1:]):
            d = bands[b]["amount_min_cr"] - bands[a]["amount_max_cr"]
            if 1e-9 < abs(d) <= 1.5e-6:  # the bank's own words overlap or leave out exactly one amount
                self.note(
                    f"{what}: '{bands[a]['label']}' and '{bands[b]['label']}' "
                    + ("both include the edge amount - it is kept in the first slab" if d < 0 else "leave out the edge amount - it is given to the second slab")
                )
                bands[b] = dict(bands[b], amount_min_cr=bands[a]["amount_max_cr"])
            if abs(bands[a]["amount_max_cr"] - bands[b]["amount_min_cr"]) > 1e-9:
                self.problem(f"{what}: amount slabs do not join ('{bands[a]['label']}' then '{bands[b]['label']}')")
                return 0
        days, notes = tenor_rows(labels)
        probs = tenor_problems(days)
        if probs:
            self.problem(f"{what}: " + "; ".join(probs[:4]))
            return 0
        self.notes += [f"{what}: {n}" for n in notes]
        n = 0
        for (lab, lo, hi), vals in zip(days, values):
            if len(vals) != len(bands):
                self.problem(f"{what}: row '{lab}' has {len(vals)} rates for {len(bands)} slabs")
                return 0
            for b, v in zip(bands, vals):
                if v is None:
                    continue  # not offered
                self.rows.append(
                    dict(
                        source_id=f"{self.name}_{product}",
                        bank=self.bank,
                        product=product,
                        status="official_rate_table",
                        effective=effective,
                        amount_band=b["label"],
                        tenor_label=lab,
                        amount_min_cr=b["amount_min_cr"],
                        amount_max_cr=b["amount_max_cr"],
                        tenor_min_days=lo,
                        tenor_max_days=hi,
                        rate_pct=float(v),
                        source_url=url,
                        **(extra or {}),
                    )
                )
                n += 1
        self.notes.append(f"{what}: {len(labels)} tenors x {len(bands)} slabs = {n} rates, effective {effective or 'NOT FOUND'}")
        return n


def find_effective(text: str) -> str:
    """Latest date printed next to 'effective / w.e.f. / applicable for / valid for / as on' (ISO), or ''."""
    import pandas as pd

    pat = re.compile(
        r"(?:effective(?: from)?|w\.?\s?e\.?\s?f\.?|with effect from|applicable (?:for|from|on)|valid (?:for|from)|as (?:of|on))\W{0,25}"
        r"(\d{1,2}(?:st|nd|rd|th)?[-/ .](?:\d{1,2}|[A-Za-z]{3,9})[-/ .,']+\d{2,4}|[A-Za-z]{3,9}\.? \d{1,2},? \d{4})",
        re.I,
    )
    found = []
    for m in pat.finditer(text or ""):
        raw = re.sub(r"(?<=\d)(?:st|nd|rd|th)", "", m.group(1), flags=re.I).replace("'", " ")
        d = pd.to_datetime(raw, dayfirst=not re.match(r"[A-Za-z]", raw), errors="coerce")
        if pd.notna(d) and 2000 <= d.year <= 2100 and d <= pd.Timestamp.today() + pd.Timedelta(days=3):
            found.append(d.date().isoformat())
    return max(found) if found else ""


def run(name: str, bank: str, collect, argv=None):
    for stream in (sys.stdout, sys.stderr):  # '₹' on the Windows console
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description=f"Read {bank} FD rates and save them in the standard schema")
    ap.add_argument("--out-dir", default=".")
    ap.add_argument("--offline", default="", help="read saved copies (page/PDF files) from this folder instead of the internet")
    ap.add_argument("--headed", action="store_true", help="accepted for compatibility")
    ap.add_argument("--channel", default="", help="accepted for compatibility")
    a = ap.parse_args(argv)
    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d")
    ctx = Context(name, bank, out_dir, Path(a.offline) if a.offline else None, stamp)
    ctx.channel, ctx.headed = a.channel, a.headed
    try:
        collect(ctx)
    except Exception as e:
        ctx.problem(f"{type(e).__name__}: {str(e).splitlines()[0][:300] if str(e) else ''}")
    for n in ctx.notes:
        print("  " + n)
    for p in ctx.problems:
        print("  PROBLEM: " + p)
    if ctx.problems or not ctx.rows:
        sys.exit(f"{bank}: nothing saved ({len(ctx.problems)} problem(s)). The pipeline keeps the last verified data for this bank.")
    info = [
        ("Bank", bank),
        ("Sources", ", ".join(ctx.sources) or (str(ctx.offline) if ctx.offline else "")),
        ("Run date", datetime.now().strftime("%d-%b-%Y %H:%M")),
        ("Rows saved", len(ctx.rows)),
        ("Amount rule", "amount_min_cr <= deposit < amount_max_cr; 'Above X' starts at X + 0.000001 Cr, an included upper bound Y ends at Y + 0.000001 Cr."),
        ("Tenor rule", "1 month = 30 days, 12/24/36.. months = whole years of 365 days; 'less than X' ends one day before X; 'Above X' starts one day after."),
    ]
    path = save_rates(ctx.rows, name, out_dir, info + [("Check", n) for n in ctx.notes], stamp)
    print(f"\nSaved {len(ctx.rows)} rates  ->  {path.resolve()}")
    return path
