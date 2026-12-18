"""Raw data of ALL banks: raw-update with every bank, Sberbank keeping its own Raw table, the Raw export for checking, and the
Punjab & Sind reader for the English slab headers the bank now prints."""

import pandas as pd
import pytest
from openpyxl import load_workbook

from src.config import settings as S
from src.domain import raw_workbook as rw
from src.domain.schema import COLUMNS
from src.scrapers.banks import psb
from src.tools import export_raw


def _row(bank, sid, rate, status="current", eff="2026-12-09", amt=(3.0, 1e9), days=(7, 14), product="callable"):
    return dict(bank=bank, product=product, series=f"{bank} {product}", source_id=sid, status=status, effective=eff, amt_lo=amt[0], amt_hi=amt[1],
                amt_label="3 Cr and above", d_lo=days[0], d_hi=days[1], tenor_label="7-14 days", rate=rate, **{c: None for c in COLUMNS if c not in
                ("bank", "product", "series", "source_id", "status", "effective", "amt_lo", "amt_hi", "amt_label", "d_lo", "d_hi", "tenor_label", "rate")})


def _std(rows):
    return pd.DataFrame(rows)[COLUMNS]


def test_raw_update_all_banks_adds_new_banks_and_never_loses_one(tmp_path):
    target = tmp_path / "raw.csv"
    old = _std([_row("Sberbank", "sber_corporate", 3.75), _row("ICICI", "icici_callable", 5.0)])
    old.to_csv(target, index=False)
    live = _std([
        _row("Sberbank", "sber_corporate", 9.99, status="stale"),   # Live could not read Sberbank: its own Raw table must stay
        _row("ICICI", "icici_callable", 5.25),                      # read fresh: replaces
        _row("Axis", "axis_callable", 6.0),                         # a bank Raw did not have: added
        _row("HDFC", "hdfc_withdrawable", 5.5, status="stale"),     # new bank only carried forward: added, still marked stale
    ])
    res = rw.update_from_live(live, target, all_banks=True)
    new = pd.read_csv(target)
    assert set(new.source_id) == {"sber_corporate", "icici_callable", "axis_callable", "hdfc_withdrawable"}
    assert new[new.source_id == "sber_corporate"].rate.tolist() == [3.75]
    assert new[new.source_id == "icici_callable"].rate.tolist() == [5.25]
    assert new[new.source_id == "hdfc_withdrawable"].status.tolist() == ["stale"] and res["added_stale"] == ["hdfc_withdrawable"]
    assert sorted(res["updated"]) == ["axis_callable", "icici_callable"] and res["kept"] == ["sber_corporate"]
    assert list((tmp_path / "archive").glob("raw_*.csv"))  # previous file kept


def test_raw_update_default_stays_on_the_workbook_banks(tmp_path):
    target = tmp_path / "raw.csv"
    _std([_row("Sberbank", "sber_corporate", 3.75)]).to_csv(target, index=False)
    live = _std([_row("Sberbank", "sber_corporate", 3.75, status="stale"), _row("Axis", "axis_callable", 6.0)])
    rw.update_from_live(live, target)
    assert set(pd.read_csv(target).source_id) == {"sber_corporate"}


def test_shipped_raw_data_covers_every_bank_with_sberbank_from_its_page():
    df = rw.read_standard(S.RAW_STANDARD)
    assert df.bank.nunique() >= 15 and {"Sberbank", "HDFC", "Axis", "Canara", "Punjab & Sind"} <= set(df.bank)
    sb = df[df.bank == "Sberbank"]
    two = sb.groupby(["d_lo", "d_hi"]).rate.apply(list).to_dict()   # two amount bands: < 3 Cr, 3 Cr and above (official page table)
    assert two[(31, 90)] == [0.75, 6.0] and two[(91, 180)] == [5.0, 6.0] and two[(1825, 3649)] == [2.75, 4.0]
    assert len(sb) == 20 and set(sb.status) == {"current"}


def test_export_raw_workbook_lists_every_bank_with_sberbank_first(tmp_path):
    res = export_raw.build(tmp_path, day="2026-12-09")
    wb = load_workbook(res["workbook"])
    assert wb.sheetnames[:3] == ["Summary", "Sberbank", "All rates"] and len(wb.sheetnames) > 10
    banks = {wb["Summary"].cell(row=r, column=1).value for r in range(6, wb["Summary"].max_row + 1)}
    assert {"Sberbank", "HDFC", "Axis"} <= banks and res["banks"] >= 15
    sber = wb["Sberbank"]
    assert [c.value for c in sber[4]][:3] == ["Tenor", "<₹3Cr", "₹3Cr and above"] or sber.cell(row=4, column=1).value == "Tenor"
    csv = pd.read_csv(res["csv"])
    assert len(csv) == res["rows"] and list(csv.columns) == COLUMNS


@pytest.mark.parametrize("text,lo,hi,excl", [
    ("‘ 3 Cr to 5 Cr", 3, 5, False), ("‘Above 5 Cr. to 10 Cr.", 5, 10, True), ("Above 50 to 75 Cr", 50, 75, True),
    ("Cr Above 75 to 100 Cr", 75, 100, True), ("Above 15 Cr to 25 Cr", 15, 25, True),
])
def test_psb_reads_english_slab_headers(text, lo, hi, excl):
    b = psb.band(text)
    assert b["lo"] == lo and b["hi"] == hi and (b["amount_min_cr"] > lo) is excl and b["amount_max_cr"] > hi


def test_psb_open_ended_and_unreadable_headers():
    b = psb.band("Cr Above 100 Cr")
    assert b["lo"] == 100 and b["amount_min_cr"] > 100
    assert psb.band("Rates") is None and psb.band("5 Cr") is None
