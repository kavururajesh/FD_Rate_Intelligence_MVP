"""HTML rate tables for scrapers: every <table> with its cells (rowspan/colspan expanded) and the text written just above it (the heading
that says 'Callable' / 'Non-callable' / which amounts). HTML comments are ignored, so old tables a bank leaves commented out are never read."""

import re

from lxml import html as LH


def _text(el) -> str:
    return re.sub(r"\s+", " ", " ".join(t for t in el.itertext() if isinstance(t, str))).strip()


def _grid(tbl) -> list[list[str]]:
    grid, busy = {}, {}
    trs = tbl.xpath("./thead/tr|./tbody/tr|./tfoot/tr|./tr")
    for r, tr in enumerate(trs):
        c = 0
        for cell in tr.xpath("./th|./td"):
            while (r, c) in busy:
                grid[(r, c)] = busy[(r, c)]
                c += 1
            text = _text(cell)
            try:
                cs, rs = max(1, int(cell.get("colspan", 1) or 1)), max(1, int(cell.get("rowspan", 1) or 1))
            except ValueError:
                cs = rs = 1
            for dr in range(rs):
                for dc in range(cs):
                    if dr == 0:
                        grid[(r, c + dc)] = text
                    else:
                        busy[(r + dr, c + dc)] = text
            c += cs
        while (r, c) in busy:
            grid[(r, c)] = busy[(r, c)]
            c += 1
    if not grid:
        return []
    nr, nc = max(k[0] for k in grid) + 1, max(k[1] for k in grid) + 1
    return [[grid.get((r, c), "") for c in range(nc)] for r in range(nr)]


def _context(tbl, limit=600) -> str:
    """Text written before the table (nearest first, then reversed into reading order), up to `limit` characters."""
    parts, size, el = [], 0, tbl
    while el is not None and size < limit:
        prev = el.getprevious()
        while prev is not None and not isinstance(prev.tag, str):  # skip comments / processing instructions
            prev = prev.getprevious()
        if prev is None:
            el = el.getparent()
            continue
        el = prev
        if el.tag == "table":
            break  # the previous table's own text is not our heading
        t = _text(el)
        if t:
            parts.append(t[-limit:])
            size += len(t)
    return " ".join(reversed(parts))[-limit:]


def tables(html: str) -> list[dict]:
    """[{index, context, rows}] for every table in the page, in page order."""
    doc = LH.fromstring(html)
    out = []
    for i, tbl in enumerate(doc.iter("table")):
        rows = _grid(tbl)
        if rows:
            out.append(dict(index=i, context=_context(tbl), rows=rows))
    return out


def grid(rows: list[list[str]], header_row: int, label_col: int, cols: list[int]):
    """(tenor labels, slab headers, values) from a table: slab names in `header_row`, tenors in `label_col`, rates in `cols`.
    Only rows below the header whose label contains a digit are rate rows."""
    from src.scrapers.common.tenor import parse_tenor

    heads = [rows[header_row][c] for c in cols]
    labels, values = [], []
    for r in rows[header_row + 1 :]:
        lab = r[label_col].strip() if label_col < len(r) else ""
        if not lab or parse_tenor(lab)[0] is None:
            continue
        labels.append(lab)
        values.append([num(r[c]) if c < len(r) else None for c in cols])
    return labels, heads, values


def find_row(rows: list[list[str]], pattern: str) -> int:
    """Index of the first row with a cell matching `pattern` (regex, case-insensitive), or -1."""
    rx = re.compile(pattern, re.I)
    return next((i for i, r in enumerate(rows) if any(rx.search(c) for c in r)), -1)


def num(cell: str):
    """'6.25', '6.25%', '6.80*', '6.90 $' -> float; 'NA', 'xx', '-', '**', '' -> None (not offered)."""
    t = re.sub(r"[*#$@\s%]", "", str(cell))
    return float(t) if re.fullmatch(r"\d{1,2}(?:\.\d{1,3})?", t) else None
