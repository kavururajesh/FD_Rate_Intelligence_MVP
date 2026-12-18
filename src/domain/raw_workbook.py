"""The RAW data: the reference workbook shared by the business (one sheet per bank table, each bank in its own layout).
This module converts every sheet into the app's ONE standard rate table (same columns as live data) and stores it as a dataset
(data/raw/current/rates.csv + manifest.json). Nothing in the app reads the workbook layout directly - only the converted data.

Sheet -> source mapping is fixed below because the workbook has a fixed structure (title rows 1-2, header on row 3: Tenor | amount slabs...).
Original bank labels (e.g. '>₹4–5.60Cr', '241 days–<1 year') are kept in amt_label / tenor_label; numeric ranges come from them."""

import hashlib
import json
from pathlib import Path

import openpyxl
import pandas as pd

from src.config import settings as S
from src.domain.schema import COLUMNS, to_canonical
from src.utils.helpers import now_iso

# sheet name -> source (same ids/series as the live sources, so Raw and Live can be compared side by side)
RAW_SOURCES = {
    "Sberbank Raw": dict(id="sber_corporate", bank="Sberbank", product="corporate", status="current", effective="2026-10-21"),
    "HDFC Raw": dict(id="hdfc_withdrawable", bank="HDFC", product="withdrawable", status="proxy", effective="2026-10-21"),
    "RBL Callable Raw": dict(id="rbl_callable", bank="RBL", product="callable", status="current", effective="2026-10-21"),
    "RBL Noncall Raw": dict(id="rbl_noncallable", bank="RBL", product="noncallable", status="current", effective="2026-10-21"),
    "IDFC Callable 30Apr": dict(id="idfc_callable", bank="IDFC FIRST", product="callable", status="stale", effective="2026-04-30"),
    "IDFC Noncall 30Apr": dict(id="idfc_noncallable", bank="IDFC FIRST", product="noncallable", status="stale", effective="2026-04-30"),
    "SBI Raw": dict(id="sbi_callable", bank="SBI", product="callable", status="current", effective="2026-10-17"),
    "ICICI Default Current": dict(id="icici_callable", bank="ICICI", product="callable", status="default_table", effective="2026-10-21"),
    "ICICI Default Noncall": dict(id="icici_noncallable", bank="ICICI", product="noncallable", status="default_table", effective="2026-10-21"),
}
HEADER_ROW = 3  # 1-based row that holds 'Tenor' | amount slabs


class RawWorkbookError(ValueError):
    pass


def read_sheet(ws):
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    if len(rows) <= HEADER_ROW or str(rows[HEADER_ROW - 1][0]).strip().lower() != "tenor":
        raise RawWorkbookError(f"sheet '{ws.title}': expected 'Tenor' in cell A{HEADER_ROW}")
    header = [str(c).strip() for c in rows[HEADER_ROW - 1] if c is not None]
    data = [r[: len(header)] for r in rows[HEADER_ROW:] if r and r[0] is not None]
    return header, data


def tidy(header, data) -> pd.DataFrame:
    out = []
    for r in data:
        for amt, v in zip(header[1:], r[1:]):
            if isinstance(v, (int, float)) and not pd.isna(v):
                out.append(dict(tenor_label=str(r[0]).strip(), amt_label=amt, rate=float(v)))
    return pd.DataFrame(out, columns=["tenor_label", "amt_label", "rate"])


UPLOADED = S.RAW_DIR / "uploaded_workbook.xlsx"  # a workbook dropped into the app replaces the shared sample
UPLOADED_CSV = (
    S.RAW_DIR / "uploaded_standard.csv"
)  # ...or a file already in our standard table (any number of banks - new banks appear everywhere automatically)


def active_path() -> Path:
    """Uploaded workbook > the shipped standard-format file (samples/raw_standard.csv) > the original shared workbook."""
    if UPLOADED_CSV.exists():
        return UPLOADED_CSV
    if UPLOADED.exists():
        return UPLOADED
    return Path(S.RAW_STANDARD) if Path(S.RAW_STANDARD).exists() else Path(S.RAW_WORKBOOK)


def read_standard(path) -> pd.DataFrame:
    """The Raw data set already in our standard table (no workbook layout involved). Validated before use."""
    df = pd.read_csv(path)
    miss = [c for c in COLUMNS if c not in df.columns]
    if miss:
        raise RawWorkbookError(f"{Path(path).name}: standard columns missing: {miss}")
    if df.empty or df[["amt_lo", "amt_hi", "d_lo", "d_hi", "rate"]].isna().any().any():
        raise RawWorkbookError(f"{Path(path).name}: empty or incomplete rates")
    df["effective"] = df["effective"].fillna("").astype(str)
    problems = validate_standard(df)
    if problems:
        raise RawWorkbookError(f"{Path(path).name}: " + "; ".join(problems))
    return df[COLUMNS]


def validate_standard(df: pd.DataFrame) -> list:
    """Business checks on a standard-format table. Returns a list of problems (empty = acceptable)."""
    bad = []
    unknown = sorted(set(df.status) - set(S.STATUSES))
    if unknown:
        bad.append(f"status must be one of {S.STATUSES}; found {unknown}")
    if ((df.rate < 0) | (df.rate > 25)).any():
        bad.append("rates must be between 0 and 25 (% p.a.)")
    if (df.amt_lo >= df.amt_hi).any() or (df.d_lo > df.d_hi).any() or (df.amt_lo < 0).any() or (df.d_lo < 0).any():
        bad.append("each row needs amt_lo < amt_hi and d_lo <= d_hi, both not negative")
    if df[["bank", "product", "series", "source_id"]].isna().any().any():
        bad.append("bank, product, series and source_id cannot be blank")
    key = ["series", "amt_lo", "amt_hi", "d_lo", "d_hi"]
    conflict = df.groupby(key).rate.nunique()
    if (conflict > 1).any():
        bad.append(f"{int((conflict > 1).sum())} band(s) are listed twice with different rates - fix the conflict")
    return bad


def convert(path=None) -> pd.DataFrame:
    """Reference workbook -> canonical rate table (all banks)."""
    path = Path(path or active_path())
    if not path.exists():
        raise RawWorkbookError(f"raw data not found: {path}")
    if path.suffix.lower() == ".csv":
        return read_standard(path)
    wb = openpyxl.load_workbook(path, data_only=True)
    missing = [s for s in RAW_SOURCES if s not in wb.sheetnames]
    if missing:
        raise RawWorkbookError(f"these sheets are missing in the workbook: {missing}")
    frames = []
    for sheet, meta in RAW_SOURCES.items():
        header, data = read_sheet(wb[sheet])
        t = tidy(header, data)
        if t.empty:
            raise RawWorkbookError(f"sheet '{sheet}' has no rates")
        frames.append(to_canonical(t, meta, meta["effective"]))
    df = pd.concat(frames, ignore_index=True)
    return df[COLUMNS]


def build_dataset(path=None, out_dir=None) -> dict:
    """Convert and store the raw dataset. Returns its manifest."""
    path = Path(path or active_path())
    df = convert(path)
    d = Path(out_dir or (S.RAW_DIR / "current"))
    d.mkdir(parents=True, exist_ok=True)
    csv = d / "rates.csv"
    df.to_csv(csv, index=False, encoding="utf-8")
    manifest = dict(
        run_id="raw-" + hashlib.sha256(path.read_bytes()).hexdigest()[:10],
        created=now_iso(),
        rows=int(len(df)),
        columns=COLUMNS,
        sha256=hashlib.sha256(csv.read_bytes()).hexdigest(),
        mode="raw",
        workbook=path.name,
        banks=int(df.series.nunique()),
        sources=[dict(id=m["id"], ok=True, method="raw_workbook") for m in RAW_SOURCES.values()],
    )
    (d / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def load(rebuild: bool = False):
    """(manifest, rates) of the raw dataset. Built on first use and rebuilt whenever the workbook file changed."""
    d = S.RAW_DIR / "current"
    mf = d / "manifest.json"
    path = active_path()
    stale = rebuild or not mf.exists() or not (d / "rates.csv").exists()
    if not stale and path.exists():
        try:
            stale = json.loads(mf.read_text(encoding="utf-8")).get("run_id") != "raw-" + hashlib.sha256(path.read_bytes()).hexdigest()[:10]
        except Exception:
            stale = True
    if stale:
        if not path.exists():
            return None, None
        build_dataset(path)
    return json.loads(mf.read_text(encoding="utf-8")), pd.read_csv(d / "rates.csv")


def update_from_live(live: pd.DataFrame, target: Path | None = None, all_banks: bool = False) -> dict:
    """Refresh the Raw data set with the latest Live rates.

    all_banks=False: only the Raw workbook's own sources (the 6 banks / 9 tables above).
    all_banks=True : every bank in the Live check, so Raw holds ALL banks. A bank that Raw does not have yet is added; if the
                     Live check only carried it forward (status 'stale') it is added with that status, never as a fresh rate.

    Only sources read fresh in that check replace their Raw rows. A source that was carried forward (status 'stale') keeps its
    previous Raw rows - this is how Sberbank's own Raw table (read from its official page) survives a Live check that could not
    open its page - so Raw never loses a bank. The previous file is kept as a dated backup, and the result passes the same
    checks as any Raw file before it is written."""
    target = Path(target or S.RAW_STANDARD)
    old = read_standard(target) if target.exists() else convert(S.RAW_WORKBOOK)
    ids = [m["id"] for m in RAW_SOURCES.values()]
    if all_banks:
        ids = sorted(set(ids) | set(live.source_id) | set(old.source_id))
    fresh = live[live.source_id.isin(ids) & (live.status != "stale")]
    updated = sorted(set(fresh.source_id))
    kept = sorted(set(old.source_id) - set(updated))  # every bank Raw already holds stays unless it was read fresh
    parts = [fresh[COLUMNS], old[old.source_id.isin(kept)][COLUMNS]]
    added_stale = sorted(s for s in set(live.source_id) - set(updated) - set(kept) if s in ids) if all_banks else []
    if added_stale:
        parts.append(live[live.source_id.isin(added_stale)][COLUMNS])
    new = pd.concat(parts, ignore_index=True)
    new["effective"] = new["effective"].fillna("").astype(str)
    problems = validate_standard(new)
    if problems:
        raise RawWorkbookError("the updated Raw data failed its checks: " + "; ".join(problems))
    backup = None
    if target.exists():
        backup = target.parent / "archive" / f"{target.stem}_{now_iso()[:19].replace(':', '').replace('-', '')}.csv"
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(target.read_bytes())
    new.sort_values(["source_id", "d_lo", "amt_lo"]).to_csv(target, index=False)
    if target.resolve() == active_path().resolve():
        load(rebuild=True)
    return dict(updated=updated, kept=kept, added_stale=added_stale, rows=int(len(new)), file=str(target), backup=str(backup) if backup else "", active=str(active_path()))
