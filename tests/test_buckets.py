"""Fixed amount buckets: exact rate at the representative amount, the in-bucket range when a bank's rate varies (never averaged),
exact matching for a specific amount, original slabs untouched."""

import math
from datetime import date

import pandas as pd
import pytest

from src.domain import buckets as B
from src.domain import market as M

OPEN = 1e9
T = date(2026, 11, 16)


def mk(rows):
    """rows: (bank, product, amt_lo, amt_hi, d_lo, d_hi, rate) -> the app's standard rate table."""
    out = []
    for bank, product, lo, hi, dlo, dhi, rate in rows:
        out.append(
            dict(
                source_id=f"{bank}_{product}".lower(),
                bank=bank,
                product=product,
                series=f"{bank} {product}".strip(),
                status="current",
                effective="2026-11-01",
                amt_label=f"{lo}-{hi}",
                tenor_label=f"{dlo}-{dhi}d",
                amt_lo=lo,
                amt_hi=hi,
                d_lo=dlo,
                d_hi=dhi,
                rate=rate,
            )
        )
    return pd.DataFrame(out)


DF = mk(
    [
        ("Sberbank", "corporate", 0, 3, 7, 3650, 0.75),
        ("Sberbank", "corporate", 3, OPEN, 7, 3650, 6.0),  # "< 3 Cr" and "3 Cr and above"
        ("HDFC", "callable", 5, 10, 7, 3650, 6.5),  # one rate for 5-10 Cr
        ("Axis", "callable", 5, 7.5, 7, 3650, 6.6),
        ("Axis", "callable", 7.5, 10, 7, 3650, 6.4),  # 5-7.5 and 7.5-10 Cr
        ("SBI", "callable", 3, 25.000000001, 7, 3650, 6.1),  # "3 Cr up to and including 25 Cr"
        ("RBL", "callable", 25, OPEN, 7, 3650, 6.3),  # "25 Cr and above"
    ]
)


def _rows(**kw):
    return M.scenarios(DF, tenors=[90], policy="best", today=T, **kw)["rows"]


def test_dashboards_use_a_few_fixed_buckets_with_a_representative_amount_inside_each():
    b = B.amount_buckets()
    assert [k.label for k in b] == [
        "< ₹3 Cr",
        "₹3–5 Cr",
        "₹5–10 Cr",
        "₹10–12.5 Cr",
        "₹12.5–15 Cr",
        "₹15–20 Cr",
        "₹20–25 Cr",
        "₹25–30 Cr",
        "₹30–50 Cr",
        "₹50–75 Cr",
        "₹75–100 Cr",
        "₹100 Cr+",
    ]  # the 12 standard slabs
    assert all(k.lo < k.rep < k.hi for k in b) and math.isinf(b[-1].hi)
    assert sorted(_rows().amount.unique()) == [k.rep for k in b]  # one row per bucket, not per bank boundary


def test_value_is_the_exact_rate_at_the_representative_amount_and_the_range_is_shown_when_it_varies():
    r = {(x.bank, x.amount_band): x for x in _rows().itertuples()}
    axis, hdfc = r[("Axis", "₹5–10 Cr")], r[("HDFC", "₹5–10 Cr")]
    assert axis.rate == 6.6  # Axis's own slab that contains Rs 7.25 Cr - not an average
    assert (axis.bucket_rate_min, axis.bucket_rate_max, axis.bucket_rates) == (6.4, 6.6, 2)  # flagged: Axis varies inside 5-10 Cr
    assert axis.bucket_detail == "₹5–7.5 Cr 6.6% · ₹7.5–10 Cr 6.4%"  # ... with its exact sub-ranges
    assert hdfc.rate == 6.5 and hdfc.bucket_rates == 1 and hdfc.bucket_detail == ""  # HDFC: one rate for the whole bucket
    assert pd.isna(r[("HDFC", "₹3–5 Cr")].rate) and pd.isna(r[("HDFC", "₹10–12.5 Cr")].rate)  # never moved to a neighbouring bucket
    assert r[("Sberbank", "< ₹3 Cr")].rate == 0.75 and r[("Sberbank", "₹100 Cr+")].rate == 6.0


def test_inclusive_edge_encodings_do_not_create_a_fake_range():
    sbi = {x.amount_band: x for x in _rows().itertuples() if x.bank == "SBI"}
    assert sbi["₹20–25 Cr"].bucket_rates == 1 and pd.isna(sbi["₹25–30 Cr"].rate)  # "up to 25 Cr" (25.000000001) does not leak into 25-30 Cr
    assert sbi["₹25–30 Cr"].bucket_rates == 0 and sbi["₹20–25 Cr"].bucket_detail == ""


def test_a_specific_amount_is_matched_exactly_not_through_a_bucket():
    r = {x.bank: x for x in _rows(amounts=[6]).itertuples()}
    assert r["Axis"].rate == 6.6 and r["HDFC"].rate == 6.5 and r["Axis"].amount_band == "₹6 Cr"
    s = M.scenarios(DF, amounts=[8], tenors=[365], adj_bps=100, today=T)["scen"].iloc[0]
    assert s.adj_cost_lakh == 8.0  # 8 Cr x 100 bps x 365 d = Rs 8 lakh


def test_bucket_config_is_validated():
    with pytest.raises(ValueError):
        B._load.__wrapped__(_write_bad())


def _write_bad():
    import tempfile

    p = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8")
    p.write("buckets:\n  - {from: 0, to: 3, at: 5}\n")  # representative amount outside its bucket
    p.close()
    return p.name


# ---------- rate ladder: every original slab in a range, no averaging, open-ended slabs capped at the highest boundary shown ----------
from src.domain import market_charts as MC  # noqa: E402


def _ladder(lo, hi, banks=None):
    spec, table = MC.slab_ladder(DF, lo, hi, 90, ["current"], "best", banks)
    return {s["name"]: s["segments"] for s in spec["series"]}, spec, table


def test_ladder_shows_every_slab_rate_inside_a_fixed_range():
    seg, spec, table = _ladder(5, 10)
    assert [(x["lo"], x["hi"], x["rate"]) for x in seg["Axis callable"]] == [(5, 7.5, 6.6), (7.5, 10, 6.4)]  # two steps, exact rates
    assert [(x["lo"], x["hi"], x["rate"]) for x in seg["HDFC callable"]] == [(5, 10, 6.5)]
    assert spec["x_range"] == [5, 10] and not any(x["open"] for v in seg.values() for x in v)  # closed range: nothing "and above"
    assert {(r["bank"], r["rate_pct"]) for r in table} >= {("Axis", 6.6), ("Axis", 6.4), ("HDFC", 6.5)}  # table = original slabs


def test_open_ended_slabs_stop_at_the_highest_boundary_of_the_banks_shown():
    seg, spec, _ = _ladder(0, math.inf)
    assert spec["x_range"][1] == 25  # highest finite boundary among these banks (SBI / RBL at 25 Cr)
    sb = seg["Sberbank corporate"]
    assert sb[-1]["open"] and sb[-1]["hi"] == 25 and sb[-1]["rate"] == 6.0  # "Rs 3 Cr and above" drawn to 25 Cr and marked open
    seg2, spec2, _ = _ladder(0, math.inf, banks=["HDFC", "Axis"])
    assert spec2["x_range"][1] == 10  # the scale follows the SELECTED banks


def test_back_to_back_slabs_with_the_same_rate_draw_one_step_but_keep_every_slab_in_the_table():
    df = mk(
        [
            ("Sberbank", "corporate", 3, OPEN, 7, 3650, 6.0),
            ("RBL", "callable", 3, 4, 7, 3650, 5.4),
            ("RBL", "callable", 4, 10, 7, 3650, 5.4),
            ("RBL", "callable", 10, 25, 7, 3650, 5.6),
        ]
    )
    spec, table = MC.slab_ladder(df, 3, 25, 90, ["current"], "best")
    rbl = next(s for s in spec["series"] if s["name"] == "RBL callable")["segments"]
    assert [(x["lo"], x["hi"], x["rate"], x["slabs"]) for x in rbl] == [(3, 10, 5.4, 2), (10, 25, 5.6, 1)]
    assert sum(r["bank"] == "RBL" for r in table) == 3


def test_slab_note_lists_exact_subranges_and_stays_quiet_when_one_rate():
    rows = _rows()
    note = M.slab_note(rows, 7.25, 90)
    assert note and "Axis (₹5–7.5 Cr 6.6% · ₹7.5–10 Cr 6.4%)" in note and "HDFC" not in note
    assert M.slab_note(rows, 11.5, 90) is None  # every bank has one rate in 10-12.5 Cr
    assert "Axis" in M.grid_slab_note(rows) and M.grid_slab_note(rows, "Sberbank") is None


def test_subranges_cut_to_the_slab_and_join_equal_neighbours():
    k = B.Bucket(20, 25, 22.5)
    parts = B.subranges_in_bucket([10, 22, 24.75], [22, 24.75, 50], [5.5, 5.5, 4.0], k)
    assert parts == [(20, 24.75, 5.5), (24.75, 25, 4.0)]  # cut at 20 and 25; 10-22 and 22-24.75 joined
    assert B.describe_subranges(parts) == "₹20–24.75 Cr 5.5% · ₹24.75–25 Cr 4%"


@pytest.mark.parametrize("amount,label", [(2.99, "< ₹3 Cr"), (3, "₹3–5 Cr"), (4.99, "₹3–5 Cr"), (5, "₹5–10 Cr"), (12.49, "₹10–12.5 Cr"),
                                          (12.5, "₹12.5–15 Cr"), (74.99, "₹50–75 Cr"), (75, "₹75–100 Cr"), (99.99, "₹75–100 Cr"), (100, "₹100 Cr+")])  # fmt: skip
def test_standard_slab_boundaries_lower_edge_included_upper_edge_excluded(amount, label):
    assert B.bucket_for(B.amount_buckets(), amount).label == label


def test_exact_amount_on_a_bank_boundary_follows_the_banks_own_wording():
    """'up to and including ₹75 Cr' keeps ₹75 Cr in the lower slab; 'below ₹75 Cr' moves it to the next one."""
    df = mk(
        [
            ("Sberbank", "corporate", 50, 75.000001, 365, 366, 7.7),  # "₹50 Cr up to ₹75 Cr (inclusive)"
            ("Sberbank", "corporate", 75.000001, 100, 365, 366, 8.25),
            ("Axis", "callable", 50, 75, 365, 366, 7.0),  # "₹50 Cr to below ₹75 Cr"
            ("Axis", "callable", 75, 100, 365, 366, 7.5),
        ]
    )
    rows = M.scenarios(df, amounts=[75, 100], tenors=[365], policy="best", today=T)["rows"]
    at = {(r.bank, r.amount): r.rate for r in rows.itertuples()}
    assert at[("Sberbank", 75)] == 7.7 and at[("Axis", 75)] == 7.5
    assert pd.isna(at[("Sberbank", 100)]) and pd.isna(at[("Axis", 100)])  # 100 is outside both "…to ₹100 Cr (excl.)" ranges - never borrowed
