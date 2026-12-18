"""Rate grids from bank PDFs by word position, for layouts where each rate row ENDS with a run of rate cells:
    <tenor words ...>  r1  r2  ...  rN          (N >= 3; a cell may be NA / XXX / xx / - / ** = not offered)
Every rate is tied to the column whose header text sits above it, so a rate can never be attached to the wrong slab.
Handles: tenor labels that wrap above and below their rate line (PNB), stray spaces inside numbers ('4 .50', HSBC), integer rates
('6', IndusInd), several tables on one page (each with its own header), headers spread over many lines."""

import io
import re
from collections.abc import Callable

RATE = re.compile(r"^(?:\d{1,2}(?:\.\d{1,3})?%?|NA|N\.A\.|N/A|XXX|xx|x|-|\*\*|Nil)$", re.I)
NOT_OFFERED = re.compile(r"^(?:NA|N\.A\.|N/A|XXX|xx|x|-|\*\*|Nil)$", re.I)


def _lines(words, tol=3.0):
    lines = []
    for w in sorted(words, key=lambda w: (round(w["top"], 1), w["x0"])):
        if lines and abs(lines[-1]["top"] - w["top"]) <= tol:
            lines[-1]["words"].append(w)
        else:
            lines.append(dict(top=w["top"], words=[w]))
    for ln in lines:
        ws = sorted(ln["words"], key=lambda w: w["x0"])
        merged = []
        for w in ws:  # '4' + '.50' printed with a gap -> '4.50'
            if merged and re.fullmatch(r"\d{1,2}", merged[-1]["text"]) and re.fullmatch(r"\.\d{1,3}%?", w["text"]) and w["x0"] - merged[-1]["x1"] < 4:
                merged[-1] = dict(merged[-1], text=merged[-1]["text"] + w["text"], x1=w["x1"])
            else:
                merged.append(dict(w))
        ln["words"] = merged
        ln["text"] = " ".join(w["text"] for w in merged)
    return lines


def _split(ln, min_cols):
    """(tenor words, rate words) if the line ends with >= min_cols rate cells, else None."""
    ws = ln["words"]
    k = len(ws)
    while k > 0 and RATE.match(ws[k - 1]["text"]):
        k -= 1
    if len(ws) - k < min_cols:
        return None
    return ws[:k], ws[k:]


def value(text: str) -> float | None:
    t = text.rstrip("%")
    return None if NOT_OFFERED.match(text) else float(t)


def read_grids(pdf_bytes: bytes, min_cols: int = 3, boundary: Callable[[str], bool] | None = None, max_header_lines: int = 14) -> list[dict]:
    """Every grid: dict(page, columns=[header text per rate column], rows=[(tenor text, [value or None])], context=text above the grid,
    problems=[...]). `boundary(line_text)` marks a line that ends the header zone above a grid (e.g. its title)."""
    import pdfplumber

    grids = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for pno, page in enumerate(pdf.pages, start=1):
            lines = _lines(page.extract_words(x_tolerance=1.5, y_tolerance=2, keep_blank_chars=False))
            split = [_split(ln, min_cols) for ln in lines]
            used = set()
            i, last_end = 0, -1
            while i < len(lines):
                if split[i] is None:
                    i += 1
                    continue
                ncol = len(split[i][1])
                block = []  # [(line index, tenor words, rate words)]
                j = i
                while j < len(lines):
                    if split[j] is not None and len(split[j][1]) == ncol:
                        block.append((j, split[j][0], split[j][1]))
                        j += 1
                        continue
                    # a text-only line left of the rate area, followed by a rate line, may be part of a wrapped tenor label
                    if (
                        split[j] is None
                        and j + 1 < len(lines)
                        and split[j + 1] is not None
                        and len(split[j + 1][1]) == ncol
                        and block
                        and all(w["x1"] < block[-1][2][0]["x0"] - 2 for w in lines[j]["words"])
                    ):
                        j += 1
                        continue
                    if (
                        split[j] is None and block and all(w["x1"] < block[-1][2][0]["x0"] - 2 for w in lines[j]["words"]) and not block[-1][1]
                    ):  # text right below a rate line that had no tenor of its own
                        j += 1
                        continue
                    break
                if len(block) < 2:
                    i = max(i + 1, j)
                    continue
                centers = [sum((b[2][c]["x0"] + b[2][c]["x1"]) / 2 for b in block) / len(block) for c in range(ncol)]
                gap = min((b - a for a, b in zip(centers, centers[1:])), default=60)
                left_edge = min(b[2][0]["x0"] for b in block)
                problems, rows = [], []
                for _k, (li, tw, rw) in enumerate(block):
                    tenor = " ".join(w["text"] for w in tw)
                    if not tenor:  # wrapped label: the text line above + the text line below
                        above = lines[li - 1] if li - 1 >= 0 and split[li - 1] is None and li - 1 not in used else None
                        below = lines[li + 1] if li + 1 < len(lines) and split[li + 1] is None else None
                        parts = [ln["text"] for ln in (above, below) if ln is not None and all(w["x1"] < left_edge - 2 for w in ln["words"])]
                        for ln in (above, below):
                            if ln is not None:
                                used.add(lines.index(ln))
                        tenor = " ".join(parts)
                    vals = []
                    for c, w in enumerate(rw):
                        if abs((w["x0"] + w["x1"]) / 2 - centers[c]) > gap * 0.6:
                            problems.append(f"page {pno}: a rate in row '{tenor}' does not sit under its column")
                        vals.append(value(w["text"]))
                    rows.append((tenor, vals))
                start = block[0][0]
                head_lines = []
                for ln in reversed(lines[max(last_end + 1, start - max_header_lines) : start]):
                    if lines.index(ln) in used:
                        continue
                    if boundary and boundary(ln["text"]):
                        break
                    head_lines.insert(0, ln)
                cols = [[] for _ in range(ncol)]
                for ln in head_lines:
                    for w in ln["words"]:
                        cx = (w["x0"] + w["x1"]) / 2
                        if w["x1"] < left_edge - gap * 0.6:
                            continue
                        c = min(range(ncol), key=lambda k: abs(centers[k] - cx))
                        if abs(centers[c] - cx) <= gap * 0.7:
                            cols[c].append(w["text"])
                context = " ".join(ln["text"] for ln in lines[last_end + 1 : start] if lines.index(ln) not in used)
                grids.append(dict(page=pno, columns=[" ".join(c) for c in cols], rows=rows, context=context, problems=problems))
                last_end = block[-1][0]
                i = j
    return grids
