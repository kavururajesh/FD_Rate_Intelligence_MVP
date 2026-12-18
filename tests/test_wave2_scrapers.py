"""The 10 wave-2 scrapers, run offline on the bank pages / PDFs saved on 14-Nov-2026 (tests/fixtures/wave2). The expected counts and values
were checked cell by cell against an independent reading of the same documents before they were written here."""

import importlib
from pathlib import Path

import pandas as pd
import pytest

from src.scrapers.common.base import run
from src.scrapers.common.schema import validate_rates

FIX = Path(__file__).parent / "fixtures" / "wave2"
COUNTS = {"axis": 416, "kotak": 169, "indusind": 418, "pnb": 405, "bob": 261, "psb": 136, "hsbc": 1324, "au": 897, "bom": 72, "canara": 243}
# (product, customer or None, amount Rs Cr, tenor days) -> rate as printed by the bank (None = not offered)
SPOT = {
    "axis": [
        ("callable", "general", 4, 370, 6.25),
        ("callable", "general", 150, 370, 7.65),
        ("noncallable", "general", 700, 370, 7.70),
        ("callable", "senior", 4, 370, 6.75),
    ],
    "kotak": [("noncallable", None, 7, 200, 6.15), ("noncallable", None, 4, 200, None), ("callable", None, 4, 100, 4.25), ("callable", None, 50, 280, 7.20)],
    "indusind": [("callable", None, 120, 400, 7.84), ("noncallable", None, 4, 10, 5.5)],
    "pnb": [
        ("callable", "non_financial", 20, 365, 7.32),
        ("noncallable", "non_financial", 20, 365, 7.52),
        ("noncallable", "non_financial", 20, 10, None),
        ("callable", "retail", 2000, 100, 7.15),
    ],
    "bob": [("callable", None, 3.5, 400, 7.10), ("callable", None, 4.5, 400, 6.00), ("callable", None, 20, 365, 6.25), ("noncallable", None, 3.5, 400, 7.20)],
    "psb": [("callable", None, 12, 500, 7.00), ("callable", None, 4, 500, 6.80), ("noncallable", None, 12, 500, 7.15)],
    "hsbc": [("callable", "general", 3.1, 7, 4.35), ("callable", "general", 600, 7, 5.00), ("noncallable", "general", 3.1, 70, 4.90)],
    "au": [
        ("callable", "non_financial", 17, 365, 8.0),
        ("callable", "non_financial", 160, 365, 7.9),
        ("callable", "financial", 200, 600, 6.25),
        ("callable", "financial", 201, 600, 6.3),  # 200 Cr itself stays in '>150 to <=200'
        ("noncallable", "non_financial", 4, 365, 8.1),
    ],
    "bom": [("callable", None, 50, 365, 7.63), ("noncallable", None, 5, 200, None), ("callable", None, 5, 3000, 5.25)],
    "canara": [("callable", None, 75, 100, 7.05), ("callable", None, 5, 100, 4.25), ("noncallable", None, 5, 10, None), ("noncallable", None, 2000, 365, 7.67)],
}


@pytest.fixture(scope="module")
def outputs(tmp_path_factory):
    out = {}
    for name in COUNTS:
        mod = importlib.import_module(f"src.scrapers.banks.{name}")
        d = tmp_path_factory.mktemp(name)
        path = run(mod.NAME, mod.BANK, mod.collect, argv=["--offline", str(FIX / name), "--out-dir", str(d)])
        out[name] = pd.read_excel(path, sheet_name="Rates")
    return out


@pytest.mark.parametrize("name", list(COUNTS))
def test_scraper_reads_every_rate_in_the_standard_schema(outputs, name):
    df = outputs[name]
    assert validate_rates(df) == [] and len(df) == COUNTS[name]
    for product in ("callable", "noncallable"):
        assert (df["product"] == product).any(), product


@pytest.mark.parametrize("name", list(COUNTS))
def test_spot_values_match_the_bank_document(outputs, name):
    df = outputs[name]
    for product, customer, amt, day, want in SPOT[name]:
        d = df[(df["product"] == product) & (df.amount_min_cr <= amt) & (amt < df.amount_max_cr) & (df.tenor_min_days <= day) & (day <= df.tenor_max_days)]
        if customer:
            d = d[d.customer == customer]
        got = d.rate_pct.tolist()
        assert got == ([] if want is None else [want]), (name, product, customer, amt, day, got)


@pytest.mark.parametrize("name", list(COUNTS))
def test_tenors_and_slabs_join_up(outputs, name):
    df = outputs[name]
    for (product, customer, slab), g in df.groupby(["product", "customer", "amount_band"]):
        g = g.sort_values("tenor_min_days")
        assert (g.tenor_min_days.values[1:] > g.tenor_max_days.values[:-1]).all(), (product, customer, slab)  # no overlap


def test_a_broken_page_saves_nothing(tmp_path):
    from src.scrapers.banks import canara

    (tmp_path / "canara_page.html").write_text("<html><body><table><tr><td>nothing</td></tr></table></body></html>", encoding="utf-8")
    with pytest.raises(SystemExit):
        run(canara.NAME, canara.BANK, canara.collect, argv=["--offline", str(tmp_path), "--out-dir", str(tmp_path / "o")])
    assert not list((tmp_path / "o").glob("*.xlsx"))
