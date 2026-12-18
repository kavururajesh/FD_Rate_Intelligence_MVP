r"""The ONE output contract every bank scraper follows, whatever it reads (HTML, PDF, a browser page...).

A scraper is a module  src/scrapers/banks/<name>.py  that can be run as
    python -m src.scrapers.banks.<name> --out-dir DIR [--channel msedge] [--headed]
and writes  DIR/<name>_fd_rates_<YYYY-MM-DD>.xlsx  whose sheet "Rates" has one row per published rate with at least REQUIRED columns:

    product          callable | noncallable | ... (whatever the bank's product is; sources pick rows with `filter` in config/banks.yaml)
    effective        ISO date the bank prints next to the rates ('' if none)
    amount_band      the bank's own slab label, e.g. 'Above Rs.3.50 Cr to Rs. 4 Cr'
    amount_min_cr    \  amount slab in Rs crore, used as  amount_min_cr <= deposit < amount_max_cr .
    amount_max_cr    /  'Above X' = X + 0.000001, 'to Y' (Y included) = Y + 0.000001, no upper limit = 1e9
    tenor_label      the bank's own tenor label
    tenor_min_days   \  both ends included; 1 month = 30 days, 12/24/36/60 months = 1/2/3/5 years of 365 days
    tenor_max_days   /
    rate_pct         % p.a.; a cell the bank marks NA / not offered is simply not written
    source_url       the page or PDF the row came from
Extra columns (customer, citizen, table_no ...) are allowed and can be used in a source's `filter`.

save_rates() writes that file (plus a "Run info" sheet) and refuses rows that break the contract, so a scraper can never publish a broken table.
The pipeline checks the same rules again (validate_rates) before the rows are used or cached as "last verified"."""

from collections.abc import Iterable
from pathlib import Path

import pandas as pd

REQUIRED = [
    "product",
    "effective",
    "amount_band",
    "amount_min_cr",
    "amount_max_cr",
    "tenor_label",
    "tenor_min_days",
    "tenor_max_days",
    "rate_pct",
    "source_url",
]
RATE_RANGE = (0.0, 20.0)
BIG = 10**9
EPS_CR = 1e-6


def validate_rates(df: pd.DataFrame) -> list[str]:
    """Contract problems of a scraper's Rates table ([] = fine)."""
    if df is None or df.empty:
        return ["no rates"]
    missing = [c for c in REQUIRED if c not in df.columns]
    if missing:
        return [f"missing column(s): {', '.join(missing)}"]
    out = []
    num = {c: pd.to_numeric(df[c], errors="coerce") for c in ("amount_min_cr", "amount_max_cr", "tenor_min_days", "tenor_max_days", "rate_pct")}
    for c, s in num.items():
        if s.isna().any():
            out.append(f"{int(s.isna().sum())} row(s) with an empty or non-numeric {c}")
    if (num["amount_min_cr"] >= num["amount_max_cr"]).any():
        out.append("amount_min_cr must be below amount_max_cr")
    if (num["tenor_min_days"] > num["tenor_max_days"]).any() or (num["tenor_min_days"] < 1).any():
        out.append("tenor_min_days must be >= 1 and <= tenor_max_days")
    bad = ~num["rate_pct"].between(*RATE_RANGE)
    if bad.any():
        out.append(f"{int(bad.sum())} rate(s) outside {RATE_RANGE[0]:g}-{RATE_RANGE[1]:g}%")
    if df["product"].astype(str).str.strip().eq("").any():
        out.append("empty product")
    return out


def save_rates(rows: Iterable[dict], name: str, out_dir, info: list[tuple[str, object]] = (), stamp: str = "") -> Path:
    """Write <name>_fd_rates_<date>.xlsx (Rates + Rate card + Run info). Raises ValueError if the rows break the contract."""
    from datetime import datetime

    df = pd.DataFrame(list(rows))
    problems = validate_rates(df)
    if problems:
        raise ValueError(f"{name}: rows break the output contract: " + "; ".join(problems))
    df = df.drop_duplicates([c for c in ("product", "amount_band", "tenor_label", "customer", "citizen", "table_no") if c in df.columns], keep="first")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{name}_fd_rates_{stamp or datetime.now().strftime('%Y-%m-%d')}.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as w:
        df.to_excel(w, sheet_name="Rates", index=False)
        df.pivot_table(index=["product", "tenor_label"], columns="amount_band", values="rate_pct", aggfunc="first", sort=False).reset_index().to_excel(
            w, sheet_name="Rate card", index=False
        )
        pd.DataFrame(list(info), columns=["Item", "Value"]).to_excel(w, sheet_name="Run info", index=False)
        for ws in w.book.worksheets:
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = min(max(len(str(c.value or "")) for c in col) + 3, 60)
            ws.freeze_panes = "A2"
    return path
