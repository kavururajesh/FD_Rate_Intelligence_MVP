"""One Excel workbook (plus a CSV) with the RAW data of every bank, for checking by hand.

    python -m src.main export-raw  ->  exports/raw_data_<date>/Raw_data_all_banks_<date>.xlsx  (+ .csv)

It reads the Raw data set the app itself uses (samples/raw_standard.csv, or an uploaded Raw file) and changes nothing.
Sheets: Summary (one line per bank table: status, effective date, rows, rate range, what the status means), Sberbank (its own table in the
layout of the official page), All rates (every row in the 13-column standard format), then one sheet per bank table laid out as
tenor x amount band, exactly as the rates are stored. Nothing is averaged, interpolated or invented."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from src.config import settings as S
from src.domain import raw_workbook
from src.domain.schema import COLUMNS

HEAD = PatternFill("solid", fgColor="1F6B45")
SOFT = PatternFill("solid", fgColor="E8F3EC")
WARN = PatternFill("solid", fgColor="FFF2CC")
WHITE_BOLD = Font(bold=True, color="FFFFFF")

RATE_TYPE = {
    "current": "Official corporate rate",
    "proxy": "Bulk-deposit table used as proxy - business confirmation needed",
    "default_table": "Default amount tab only - business confirmation needed",
    "stale": "Older rate carried forward - not read fresh",
}
SBER_NOTE = (
    "Read from the official Sber India page (deposit rates table, two amount bands) and confirmed unchanged on the extraction date. "
    "Acceptance of bulk deposits of more than INR 250 million (Rs 25 Cr) is at the sole discretion of the bank."
)


def _sheet_name(taken: set, bank: str, product: str) -> str:
    base = re.sub(r"[\\/*?:\[\]]", " ", f"{bank} {product}").strip()[:31]
    name, n = base, 2
    while name.lower() in taken:
        name = f"{base[:28]} {n}"
        n += 1
    taken.add(name.lower())
    return name


def _head(ws, row: int, values: list):
    for c, v in enumerate(values, 1):
        cell = ws.cell(row=row, column=c, value=v)
        cell.fill, cell.font = HEAD, WHITE_BOLD
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _widths(ws, widths: dict):
    for col, w in widths.items():
        ws.column_dimensions[col].width = w


def _matrix(ws, d: pd.DataFrame, top: int = 1):
    """tenor (rows) x amount band (columns), the stored rates only; an empty cell means the bank publishes nothing there."""
    amts = d[["amt_lo", "amt_hi", "amt_label"]].drop_duplicates().sort_values(["amt_lo", "amt_hi"])
    tens = d[["d_lo", "d_hi", "tenor_label"]].drop_duplicates().sort_values(["d_lo", "d_hi"])
    _head(ws, top, ["Tenor"] + list(amts.amt_label))
    look = {(r.d_lo, r.d_hi, r.amt_lo, r.amt_hi): r.rate for r in d.itertuples()}
    for i, t in enumerate(tens.itertuples(), top + 1):
        ws.cell(row=i, column=1, value=t.tenor_label).font = Font(bold=True)
        for j, a in enumerate(amts.itertuples(), 2):
            v = look.get((t.d_lo, t.d_hi, a.amt_lo, a.amt_hi))
            c = ws.cell(row=i, column=j, value=v)
            c.alignment = Alignment(horizontal="center")
            if v is not None:
                c.number_format = "0.00"
    ws.column_dimensions["A"].width = 26
    for j in range(2, len(amts) + 2):
        ws.column_dimensions[get_column_letter(j)].width = max(12, min(22, len(str(amts.amt_label.iloc[j - 2])) + 3))
    ws.freeze_panes = ws.cell(row=top + 1, column=2)


def build(out_root: Path | None = None, day: str | None = None) -> dict:
    path = raw_workbook.active_path()
    df = raw_workbook.read_standard(path) if Path(path).suffix.lower() == ".csv" else raw_workbook.convert(path)
    day = day or date.today().isoformat()
    out = Path(out_root or (S.ROOT / "exports")) / f"raw_data_{day.replace('-', '')}"
    out.mkdir(parents=True, exist_ok=True)

    order = {b: (0 if b == "Sberbank" else 1, b) for b in df.bank.unique()}
    df = df.assign(_o=df.bank.map(order)).sort_values(["_o", "source_id", "d_lo", "amt_lo"]).drop(columns="_o")

    rows = []
    for (bank, sid), g in df.groupby(["bank", "source_id"], sort=False):
        st = g.status.iloc[0]
        rows.append(
            {
                "Bank": bank,
                "Table (source id)": sid,
                "Deposit type": g["product"].iloc[0],
                "Rate status": st,
                "What it means": RATE_TYPE.get(st, st),
                "Effective date": ", ".join(sorted(set(g.effective.astype(str)) - {""})) or "not given",
                "Rates (rows)": len(g),
                "Lowest rate %": float(g.rate.min()),
                "Highest rate %": float(g.rate.max()),
                "Amount range": f"{g.amt_lo.min():g} to {g.amt_hi.max():g} Cr",
                "Period range": f"{int(g.d_lo.min())} to {int(g.d_hi.max())} days",
            }
        )
    summary = pd.DataFrame(rows)

    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws["A1"] = "Raw data of every bank - for checking by hand"
    ws["A1"].font = Font(bold=True, size=14, color="1F6B45")
    ws["A2"] = f"Created {day}. Source: {Path(path).name} (the Raw data set the app uses). Rates are % p.a.; amounts in Rs Cr; nothing is averaged, interpolated or invented."
    ws["A3"] = f"{df.bank.nunique()} banks, {len(summary)} tables, {len(df):,} rates. Sberbank: {SBER_NOTE}"
    for r in (2, 3):
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=len(summary.columns))
        ws.cell(row=r, column=1).alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[r].height = 34
    _head(ws, 5, list(summary.columns))
    for i, rec in enumerate(summary.itertuples(index=False), 6):
        for j, v in enumerate(rec, 1):
            c = ws.cell(row=i, column=j, value=v)
            if rec[3] != "current":
                c.fill = WARN
            elif rec[0] == "Sberbank":
                c.fill = SOFT
            if j in (8, 9):
                c.number_format = "0.00"
    _widths(ws, {"A": 14, "B": 22, "C": 14, "D": 13, "E": 44, "F": 16, "G": 12, "H": 12, "I": 12, "J": 20, "K": 20})
    ws.freeze_panes = "A6"

    sb = df[df.bank == "Sberbank"]
    if len(sb):
        w = wb.create_sheet("Sberbank")
        w["A1"] = "Sberbank corporate FD rates (% p.a.)"
        w["A1"].font = Font(bold=True, size=13, color="1F6B45")
        w["A2"] = SBER_NOTE + f" Effective date in the data: {', '.join(sorted(set(sb.effective.astype(str))))}."
        w.merge_cells("A2:D2")
        w["A2"].alignment = Alignment(wrap_text=True, vertical="top")
        w.row_dimensions[2].height = 48
        _matrix(w, sb, top=4)

    w = wb.create_sheet("All rates")
    _head(w, 1, COLUMNS)
    for i, rec in enumerate(df[COLUMNS].itertuples(index=False), 2):
        for j, v in enumerate(rec, 1):
            w.cell(row=i, column=j, value=v)
    for j, name in enumerate(COLUMNS, 1):
        w.column_dimensions[get_column_letter(j)].width = max(11, min(26, len(name) + 4))
    w.freeze_panes = "A2"
    w.auto_filter.ref = w.dimensions

    taken = {"summary", "sberbank", "all rates"}
    for (bank, sid), g in df.groupby(["bank", "source_id"], sort=False):
        w = wb.create_sheet(_sheet_name(taken, bank, g["product"].iloc[0]))
        st = g.status.iloc[0]
        w["A1"] = f"{bank} - {g['product'].iloc[0]}   |   status: {st} ({RATE_TYPE.get(st, st)})   |   effective: {', '.join(sorted(set(g.effective.astype(str)) - {''})) or 'not given'}"
        w["A1"].font = Font(bold=True, color="1F6B45")
        _matrix(w, g, top=3)

    book = out / f"Raw_data_all_banks_{day.replace('-', '')}.xlsx"
    wb.save(book)
    csv = out / f"Raw_data_all_banks_{day.replace('-', '')}.csv"
    df[COLUMNS].to_csv(csv, index=False, encoding="utf-8-sig")
    return dict(workbook=str(book), csv=str(csv), banks=int(df.bank.nunique()), rows=int(len(df)), summary=summary[["Bank", "Table (source id)", "Rate status", "Effective date", "Rates (rows)"]])
