"""`python -m src.main new-bank ID "Bank name" URL [html|pdf]` - the starting point for a new bank.

It creates ONE new file, src/scrapers/banks/<id>.py (a filled-in template that already follows the scraper contract), and APPENDS a switched-off
entry to config/banks.yaml. Nothing else in the code changes: scrapers are discovered by file name, and the verifier / collector read the yaml.
Until the bank's `collect()` is written the scraper reports "not written yet" and saves nothing, so a half-finished bank can never publish a rate.
"""

from __future__ import annotations

import re
from pathlib import Path

from src.config import settings as S

SCRAPER_DIR = Path(__file__).resolve().parents[1] / "scrapers" / "banks"

_HEAD = '''#!/usr/bin/env python3
"""{name} - bulk FD rates (Rs 3 Cr and above)  ->  standard Excel (contract: src/scrapers/common/schema.py)
Page: {url}
  <table / PDF title>   -> callable        (early withdrawal allowed)
  <table / PDF title>   -> noncallable     (early withdrawal restricted)
Callable and non-callable are written as separate products; never mix them. Run:  python -m src.scrapers.banks.{ident} --out-dir out"""

{imports}
from src.scrapers.common.base import find_effective, run

NAME, BANK = "{ident}", "{name}"
URL = "{url}"


'''

_HTML = """def collect(ctx):
    page = ctx.get_text(URL, "page.html")  # use ctx.render(URL, "page.html") when the tables are built by JavaScript
    tables = H.tables(page)  # [{"rows": [[cell, ...], ...], "context": "text before the table"}, ...]
    if not tables:
        ctx.problem("no tables found on the page - page changed, or the bank script writes them (use ctx.render)")
        return
    # TODO: for each rate table (one per deposit type) find the header row and call
    #   labels, heads, values = H.grid(rows, header_row_index, first_label_column, [rate columns])
    #   ctx.add_grid("callable" | "noncallable", labels, heads, values, find_effective(context), URL, what="callable")
    ctx.problem("collect() is not written yet for {name}")


"""
_PDF = """def collect(ctx):
    pdf = ctx.get(URL, "rates.pdf")  # if the file name changes with every revision, read its link from the rate page first (see axis.py)
    grids = [g for g in read_grids(pdf) if len(g["columns"]) >= 3]  # each grid: {"page", "context", "columns", "rows": [(tenor, [rates])]}
    if not grids:
        ctx.problem("no rate table found in the PDF - file changed")
        return
    # TODO: for each grid decide its deposit type from g["context"], then
    #   ctx.add_grid("callable" | "noncallable", [t for t, _ in g["rows"]], g["columns"], [v for _, v in g["rows"]], find_effective(g["context"]), URL, what="callable")
    ctx.problem("collect() is not written yet for {name}")


"""
_TAIL = """if __name__ == "__main__":
    run(NAME, BANK, collect)
"""

_YAML = """
- id: {ident}
  name: {name}
  enabled: false            # switch on after `python -m src.main check {ident}_callable` shows the tables and the scraper is written
  wave: 3
  base_url: {base}
  domains: [{domain}]
  scraper: {ident}
  {verify}
  note: New bank - scraper not written yet.
  sources:
  - {{id: {ident}_callable, product: callable, status: current, url: '{url}', filter: {{product: callable}}, expect: {{min_rows: 20}}}}
  - {{id: {ident}_noncallable, product: noncallable, status: current, url: '{url}', filter: {{product: noncallable}}, expect: {{min_rows: 10}}}}
"""


def new_bank(ident: str, name: str, url: str, kind: str = "html", scraper_dir: Path = SCRAPER_DIR, banks_file: Path | None = None) -> dict:
    """Create the scraper file and the (disabled) config entry. Returns {"scraper": path, "config": path}. Never overwrites anything."""
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,24}", ident):
        raise ValueError("bank id: lower-case letters, digits and _ (2-25 characters), e.g. 'yesbank'")
    if kind not in ("html", "pdf"):
        raise ValueError("kind must be html or pdf")
    if not url.startswith("http"):
        raise ValueError("URL must start with http(s)://")
    target = scraper_dir / f"{ident}.py"
    cfg = banks_file or S.BANKS_FILE
    text = cfg.read_text(encoding="utf-8")
    if target.exists() or re.search(rf"^- id: {ident}\s*$", text, re.M):
        raise FileExistsError(f"bank '{ident}' already exists ({target.name} / banks.yaml) - nothing was changed")
    imports = "from src.scrapers.common import html as H" if kind == "html" else "from src.scrapers.common.pdf_tables import read_grids"
    body = (_HTML if kind == "html" else _PDF).replace("{name}", name)
    target.write_text(_HEAD.format(ident=ident, name=name, url=url, imports=imports) + body + _TAIL, encoding="utf-8")
    host = re.match(r"https?://([^/]+)", url).group(1)
    base = re.match(r"https?://[^/]+/?", url).group(0).rstrip("/") + "/"
    verify = "verify: {reader: pdf}" if kind == "pdf" else "verify: {reader: rows}"
    cfg.write_text(
        text.rstrip("\n") + "\n" + _YAML.format(ident=ident, name=name, url=url, base=base, domain=host.removeprefix("www."), verify=verify), encoding="utf-8"
    )
    return {"scraper": target, "config": cfg}
