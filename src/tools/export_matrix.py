"""One Excel workbook (plus CSV files and a validation report) with every bank's standardized comparison matrix, for manual checking.

    python -m src.main export-matrix [RUN_ID]  ->  exports/standardized_rates_<run>/

Built only from one stored Live run (a validated snapshot). Nothing is copied from reference or Raw data, and Sberbank is shown exactly as that run
holds it: if its page could not be read the run carries only older (stale) rates, and the workbook marks them "pending live extraction".

Each bank sheet: (1) the 12 standard amount slabs x the standard deposit periods, read with the same rate-matching code as every screen
(the bank's exact published rate at the slab's compare-at amount and the period's compare-at day), and (2) the bank's original published records.
A blank matrix cell always carries a reason: nothing is averaged, interpolated or invented."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from src.config import settings as S
from src.domain import buckets, market as M, periods
from src.domain.schema import COLUMNS
from src.memory.store import Store
from src.tools.sources import load_sources

HEAD = PatternFill("solid", fgColor="1F6B45")
SOFT = PatternFill("solid", fgColor="E8F3EC")
WARN = PatternFill("solid", fgColor="FFF2CC")
BAD = PatternFill("solid", fgColor="F8D7DA")

# What a reader should know about each status (a proxy or older rate is never presented as an official current one).
RATE_TYPE = {
    "current": "Official corporate rate",
    "proxy": "Bulk-deposit table used as proxy - business confirmation needed",
    "default_table": "Default amount tab only - business confirmation needed",
    "stale": "Older rate carried forward - live extraction pending",
}


def _load(run_id: str | None, store: Store | None):
    st = store or Store()
    rid = run_id or next((r for r in st.list_runs(50).query("mode == 'live'").run_id), None)
    if not rid:
        raise SystemExit("no Live check found - run run_refresh.bat first")
    run = st.get_run(rid) or {}
    return rid, run, st.load_rates(rid)[COLUMNS]


def _reason(orig: pd.DataFrame, amount: float, day: int, product_exists: bool) -> str:
    """Why a matrix cell has no rate: the exact gap, never a guess."""
    if not product_exists:
        return "N/A: this bank does not publish this deposit type (or its source is not enabled)"
    if not ((orig.amt_lo <= amount) & (amount < orig.amt_hi)).any():
        return "N/A: amount not covered by the bank's published table"
    if not ((orig.d_lo <= day) & (day <= orig.d_hi)).any():
        return "N/A: period not published by the bank"
    return "N/A: no published rate for this amount and period together"


def build(run_id: str | None = None, out_root: Path | None = None, store: Store | None = None) -> dict:
    rid, run, df = _load(run_id, store)
    created = str(run.get("created", ""))
    snapshot_date, extracted_at = created[:10], created
    slabs = buckets.amount_buckets()
    amounts, labels = [b.rep for b in slabs], {b.rep: b.label for b in slabs}
    days = S.MARKET_TENORS
    srcs = {s.id: s for s in load_sources(S.BANKS_FILE)}
    out = Path(out_root or S.ROOT / "exports") / f"standardized_rates_{rid}"
    out.mkdir(parents=True, exist_ok=True)
    statuses = sorted(df.status.unique())
    banks = sorted(df.bank.unique(), key=lambda b: (b != "Sberbank", b))

    std_rows, orig_rows, summary, sheets = [], [], [], {}
    for policy in ("callable", "noncallable"):
        rows = M.scenarios(df, amounts, days, statuses, policy, 0.0, None)["rows"]
        for bank in banks:
            r = rows[rows.bank == bank]
            orig = df[(df.bank == bank) & (df["product"].map(M.product_class) == policy)]
            sids = sorted(set(orig.source_id))
            url = " | ".join(dict.fromkeys(srcs[s].url for s in sids if s in srcs))
            note = " | ".join(dict.fromkeys(srcs[s].note for s in sids if s in srcs and getattr(srcs[s], "note", "")))
            stat = sorted(set(orig.status))
            rate_type = "; ".join(RATE_TYPE.get(s, s) for s in stat) or "-"
            pending = bank == "Sberbank" and "stale" in stat
            if pending:
                rate_type = "Older rate carried forward - Live extraction PENDING (page not reachable from this network)"
            eff = ", ".join(sorted({str(e) for e in orig.effective if str(e) not in ("", "nan")})) or "-"
            cells = int(r.rate.notna().sum())
            summary.append(dict(bank=bank, deposit_type=policy, original_records=len(orig), matrix_cells=len(amounts) * len(days),
                                cells_with_a_rate=cells, cells_not_available=len(amounts) * len(days) - cells, status=", ".join(stat) or "-",
                                rate_type=rate_type, effective_dates=eff, snapshot_date=snapshot_date, run_id=rid, source_url=url or "-",
                                needs_business_confirmation="YES" if set(stat) & {"proxy", "default_table", "stale"} else "no"))
            for _, o in orig.iterrows():
                orig_rows.append(dict(snapshot_date=snapshot_date, run_id=rid, extraction_timestamp=extracted_at, bank=bank, deposit_type=policy,
                                      original_amount_slab=o.amt_label, original_tenure=o.tenor_label, amount_from_cr=o.amt_lo,
                                      amount_to_cr=None if o.amt_hi >= 1e8 else o.amt_hi, days_from=o.d_lo, days_to=o.d_hi, rate_pct=o.rate,
                                      source_status=o.status, effective_date=o.effective, last_verified=snapshot_date, source_id=o.source_id,
                                      source_url=srcs[o.source_id].url if o.source_id in srcs else "", deposit_conditions=getattr(srcs.get(o.source_id), "note", "")))
            if orig.empty:
                for d in days:
                    for a in amounts:
                        std_rows.append(dict(snapshot_date=snapshot_date, run_id=rid, extraction_timestamp=extracted_at, bank=bank, deposit_type=policy,
                                             deposit_period=periods.label_for(d), compare_at_days=d, amount_slab=labels[a], compare_at_amount_cr=a, rate_pct=None,
                                             rate_type="-", reason=_reason(orig, a, d, False), effective_date="", last_verified=snapshot_date, source_url=""))
                continue
            p = r.pivot_table(index="tenor_days", columns="amount", values="rate", aggfunc="first").reindex(index=days, columns=amounts)
            meta = r.set_index(["tenor_days", "amount"])
            for d in days:
                for a in amounts:
                    v = p.at[d, a]
                    hit = meta.loc[(d, a)] if (d, a) in meta.index else None
                    std_rows.append(dict(snapshot_date=snapshot_date, run_id=rid, extraction_timestamp=extracted_at, bank=bank, deposit_type=policy,
                                         deposit_period=periods.label_for(d), compare_at_days=d, amount_slab=labels[a], compare_at_amount_cr=a,
                                         rate_pct=None if pd.isna(v) else float(v), rate_type=rate_type,
                                         reason=("" if pd.notna(v) else _reason(orig, a, d, True)) + ("; older rate (stale)" if pd.notna(v) and "stale" in stat else ""),
                                         effective_date=(hit.get("effective", "") if hit is not None and pd.notna(v) else ""), last_verified=snapshot_date,
                                         source_url=url))
            grid = p.copy()
            grid.index = [periods.label_for(d) for d in grid.index]
            grid.columns = [labels[a] for a in amounts]
            reasons = pd.DataFrame([[None if pd.notna(p.at[d, a]) else _reason(orig, a, d, True) for a in amounts] for d in days], index=grid.index, columns=grid.columns)
            sheets[f"{bank[:22]} {policy}"[:31]] = (grid, reasons, orig.sort_values(["amt_lo", "d_lo"]), url, rate_type, pending)

    std, original, summ = pd.DataFrame(std_rows), pd.DataFrame(orig_rows), pd.DataFrame(summary)
    readme = pd.DataFrame(
        [
            ("Run / snapshot", f"{rid}  (snapshot date {snapshot_date}, extracted {extracted_at})"),
            ("Source of every rate", "this one stored Live run - nothing is copied from Raw or reference data"),
            ("Sberbank", "pending: its Live page could not be read from this network, so only older (stale) rates exist; validate from the office network" if (summ[summ.bank == "Sberbank"].status.astype(str).str.contains("stale")).any() else "freshly read in this run"),
            ("Matrix", "12 standard amount slabs x the standard deposit periods; value = the bank's exact published rate at the slab's compare-at amount and the period's compare-at day (% p.a.)"),
            ("Blank cells", "always carry a reason: product not published / amount not covered / period not published / no rate for that combination - never estimated"),
            ("Proxy / default tables", "HDFC and HSBC use a bulk-deposit table as proxy (not a corporate-only table): flagged 'business confirmation needed'"),
            ("Compare-at amounts (Rs Cr)", ", ".join(f"{labels[a]} = {a:g}" for a in amounts)),
            ("Compare-at days", ", ".join(f"{periods.label_for(d)} = {d}" for d in days)),
            ("Sheets", "Validation_Summary | Standardized_Rates (all banks, long form) | Original_Rates (all banks, as published) | one sheet per bank and deposit type"),
        ], columns=["Item", "Value"])

    xlsx = out / f"FD_Standardized_Rates_{rid}.xlsx"
    with pd.ExcelWriter(xlsx, engine="openpyxl") as w:
        readme.to_excel(w, sheet_name="README", index=False)
        summ.to_excel(w, sheet_name="Validation_Summary", index=False)
        std.to_excel(w, sheet_name="Standardized_Rates", index=False)
        original.to_excel(w, sheet_name="Original_Rates", index=False)
        for name, (grid, reasons, orig, url, rtype, pending) in sheets.items():
            grid.to_excel(w, sheet_name=name, startrow=3)
            ws = w.sheets[name]
            ws.cell(1, 1, f"{name}: standardized comparison matrix (% p.a.)").font = Font(bold=True, size=13)
            ws.cell(2, 1, f"{rtype}   |   source: {url}")
            if url:
                ws.cell(2, 1).hyperlink = url.split(" | ")[0]
            for ci in range(1, len(grid.columns) + 2):
                c = ws.cell(4, ci)
                c.font, c.fill, c.alignment = Font(bold=True, color="FFFFFF"), HEAD, Alignment(horizontal="center", wrap_text=True)
            for ri in range(len(grid)):
                ws.cell(5 + ri, 1).font = Font(bold=True)
                for ci in range(len(grid.columns)):
                    cell = ws.cell(5 + ri, 2 + ci)
                    if cell.value is None:
                        cell.value, cell.fill, cell.alignment = "N/A", BAD, Alignment(horizontal="center")
                        cell.comment = __import__("openpyxl").comments.Comment(reasons.iat[ri, ci] or "", "export")
                    else:
                        cell.number_format, cell.alignment = "0.00", Alignment(horizontal="center")
                        cell.fill = WARN if pending or "proxy" in rtype.lower() or "older" in rtype.lower() else SOFT
            ws.freeze_panes = "B5"
            ws.column_dimensions["A"].width = 30
            for ci in range(2, len(grid.columns) + 2):
                ws.column_dimensions[get_column_letter(ci)].width = 14
            start = len(grid) + 9
            ws.cell(start - 1, 1, "Original published records").font = Font(bold=True, size=12)
            orig[["amt_label", "tenor_label", "amt_lo", "amt_hi", "d_lo", "d_hi", "rate", "status", "effective", "source_id"]].to_excel(w, sheet_name=name, startrow=start - 1, index=False)
        for sname in ("README", "Validation_Summary", "Standardized_Rates", "Original_Rates"):
            ws = w.sheets[sname]
            for c in ws[1]:
                c.font, c.fill, c.alignment = Font(bold=True, color="FFFFFF"), HEAD, Alignment(wrap_text=True, vertical="center")
            ws.freeze_panes = "A2"
            if sname != "README":
                ws.auto_filter.ref = ws.dimensions
            for ci, col in enumerate(ws.iter_cols(min_row=1, max_row=min(ws.max_row, 200)), start=1):
                width = max((len(str(c.value)) if c.value is not None else 0) for c in col)
                ws.column_dimensions[get_column_letter(ci)].width = min(max(width + 2, 10), 60 if sname != "README" else 140)
            header = {c.value: c.column for c in ws[1]}
            for col_name in ("rate_pct", "rate_pct", "rate"):
                if col_name in header:
                    for r in range(2, ws.max_row + 1):
                        ws.cell(r, header[col_name]).number_format = "0.00"
            if "source_url" in header:  # clickable links (the first address when a bank has two pages)
                for r in range(2, ws.max_row + 1):
                    v = ws.cell(r, header["source_url"]).value
                    if v and str(v).startswith("http"):
                        ws.cell(r, header["source_url"]).hyperlink = str(v).split(" | ")[0]
                        ws.cell(r, header["source_url"]).font = Font(color="0563C1", underline="single")

    std.to_csv(out / f"standardized_rates_{rid}.csv", index=False)
    original.to_csv(out / f"original_rates_{rid}.csv", index=False)
    summ.to_csv(out / f"validation_summary_{rid}.csv", index=False)
    report = out / f"validation_report_{rid}.md"
    report.write_text(_report(rid, snapshot_date, extracted_at, summ, std), encoding="utf-8")
    return dict(folder=str(out), workbook=str(xlsx), report=str(report), sheets=len(sheets), summary=summ, note=readme.iloc[2, 1])


def _report(rid, snap, ts, summ, std) -> str:
    """A plain-English validation report: what is complete, what is flagged, and why cells are blank."""
    lines = [f"# Standardized rate validation report - run {rid}", "", f"Snapshot date: {snap}   Extraction timestamp: {ts}", "",
             "Every rate comes from this one stored Live run. Nothing is averaged, interpolated, extrapolated or copied from Raw / reference data.", "",
             "## Per bank and deposit type", "", "| Bank | Type | Original records | Cells with a rate | N/A cells | Rate type | Business confirmation |", "|---|---|---|---|---|---|---|"]
    for _, r in summ.iterrows():
        lines.append(f"| {r.bank} | {r.deposit_type} | {r.original_records} | {r.cells_with_a_rate}/{r.matrix_cells} | {r.cells_not_available} | {r.rate_type} | {r.needs_business_confirmation} |")
    na = std[std.rate_pct.isna()].copy()
    na["kind"] = na.reason.str.replace("N/A: ", "", regex=False).str.split(" \\(").str[0]
    lines += ["", "## Why cells are N/A", ""]
    for kind, n in na.groupby("kind").size().sort_values(ascending=False).items():
        lines.append(f"- {n} cells: {kind}")
    flagged = summ[summ.needs_business_confirmation == "YES"]
    lines += ["", "## Needs business confirmation", ""] + [f"- {r.bank} ({r.deposit_type}): {r.rate_type}" for _, r in flagged.iterrows()] or ["- none"]
    lines += ["", "## Not verified here", "", "- Sberbank's Live page cannot be reached from this network: its Live extraction is pending and must be validated from the office network.",
              "- Rates were stored from the official bank pages by the refresh; re-check them with `python -m src.main verify-sources` before relying on them."]
    return "\n".join(lines) + "\n"
