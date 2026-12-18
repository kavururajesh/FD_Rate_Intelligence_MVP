from datetime import date

import pandas as pd

from src.domain import market as M

COLS = ["source_id", "bank", "product", "series", "status", "effective", "amt_label", "tenor_label", "amt_lo", "amt_hi", "d_lo", "d_hi", "rate"]


def mk(rows):
    out = []
    for bank, product, lo, hi, dlo, dhi, rate, *eff in rows:
        out.append(
            dict(
                source_id=bank,
                bank=bank,
                product=product,
                series=f"{bank} {product}",
                status="current",
                effective=(eff[0] if eff else "2026-11-01"),
                amt_label=f"{lo}-{hi}",
                tenor_label=f"{dlo}-{dhi}",
                amt_lo=lo,
                amt_hi=hi,
                d_lo=dlo,
                d_hi=dhi,
                rate=rate,
            )
        )
    return pd.DataFrame(out, columns=COLS)


T = date(2026, 11, 13)


def test_half_open_amount_and_inclusive_tenor():
    df = mk([("Sberbank", "corporate", 3, 5, 90, 180, 6.0), ("Sberbank", "corporate", 5, 10, 90, 180, 7.0), ("HDFC", "Callable", 3, 10, 90, 180, 6.5)])
    r = M.scenarios(df, amounts=[3, 5], tenors=[90, 180, 181], today=T)["scen"].set_index(["amount", "tenor_days"])
    assert r.loc[(3, 90), "sb_rate"] == 6.0 and r.loc[(3, 180), "sb_rate"] == 6.0  # tenor edges inclusive
    assert r.loc[(5, 90), "sb_rate"] == 7.0  # 5 Cr belongs to [5,10), not [3,5)
    assert pd.isna(r.loc[(3, 181), "sb_rate"]) and r.loc[(3, 181), "position"] == "Not comparable"


def test_conflicting_overlap_is_blocked_not_maxed():
    df = mk([("Sberbank", "corporate", 3, 10, 0, 365, 6.0), ("HDFC", "Callable", 3, 10, 0, 365, 5.0), ("HDFC", "Callable", 3, 10, 0, 365, 9.0)])
    rows = M.scenarios(df, amounts=[5], tenors=[90], today=T)["rows"]
    h = rows[rows.bank == "HDFC"].iloc[0]
    assert pd.isna(h.rate) and h.match_quality == "Conflicting overlap"


def test_identical_duplicates_are_fine():
    df = mk([("Sberbank", "corporate", 3, 10, 0, 365, 6.0), ("HDFC", "Callable", 3, 10, 0, 365, 5.0), ("HDFC", "Callable", 3, 10, 0, 365, 5.0)])
    h = M.scenarios(df, amounts=[5], tenors=[90], today=T)["rows"].query("bank=='HDFC'").iloc[0]
    assert h.rate == 5.0 and h.match_quality == "Overlap (same rate)"


def test_rank_ties_position_and_severity():
    df = mk(
        [
            ("Sberbank", "corporate", 3, 10, 0, 365, 6.0),
            ("A", "Callable", 3, 10, 0, 365, 6.0),
            ("B", "Callable", 3, 10, 0, 365, 5.0),
            ("C", "Callable", 3, 10, 0, 365, 4.0),
        ]
    )
    s = M.scenarios(df, amounts=[5], tenors=[90], today=T)["scen"].iloc[0]
    assert s.sb_rank == 1 and s.position == "Leader" and s.peer_median == 5.0 and s.gap_median_bps == 100.0 and s.severity == "Medium"
    df2 = mk([("Sberbank", "corporate", 3, 10, 0, 365, 4.9), ("A", "Callable", 3, 10, 0, 365, 6.0), ("B", "Callable", 3, 10, 0, 365, 5.0)])
    s2 = M.scenarios(df2, amounts=[5], tenors=[90], today=T)["scen"].iloc[0]
    assert s2.sb_rank == 3 and s2.position == "Lagging"  # median 5.5; 4.9 < 5.5-0.25

    df3 = mk([("Sberbank", "corporate", 3, 10, 0, 365, 5.25), ("A", "Callable", 3, 10, 0, 365, 6.0), ("B", "Callable", 3, 10, 0, 365, 5.0)])
    s3 = M.scenarios(df3, amounts=[5], tenors=[90], today=T)["scen"].iloc[0]
    assert s3.position == "Competitive" and s3.gap_median_bps == -25.0 and s3.severity == "Low"  # exactly median-0.25 = Competitive; 25 bps = Low


def test_cost_formula_and_simulator():
    df = mk([("Sberbank", "corporate", 3, 100, 0, 3650, 6.0), ("A", "Callable", 3, 100, 0, 3650, 6.5), ("B", "Callable", 3, 100, 0, 3650, 6.2)])
    s = M.scenarios(df, amounts=[10], tenors=[365], adj_bps=100, today=T)["scen"].iloc[0]
    assert s.adj_cost_lakh == 10.0  # 10 Cr x 100 bps x 365 d = Rs 10 lakh
    assert s.sb_rank == 3 and s.proj_rank == 1 and s.rank_improvement == 2
    assert s.cost_to_lead_lakh == 5.0  # 50 bps to reach 6.5%
    z = M.scenarios(df, amounts=[10], tenors=[365], adj_bps=50, today=T)["scen"].iloc[0]
    assert z.proj_rank == 1 + 0 or z.proj_rank == 2  # 6.5 ties A at 6.5 -> tie is not "strictly above" -> joint leader
    assert z.proj_rank == 1


def test_policy_callable_vs_noncallable_and_best_is_labelled():
    df = mk([("Sberbank", "corporate", 3, 10, 0, 365, 6.0), ("A", "Callable FD", 3, 10, 0, 365, 5.0), ("A", "Non-callable FD", 3, 10, 0, 365, 5.8)])

    def g(pol):
        return M.scenarios(df, amounts=[5], tenors=[90], policy=pol, today=T)["rows"].query("bank=='A'").iloc[0]

    assert g("callable").rate == 5.0 and g("noncallable").rate == 5.8
    b = g("best")
    assert b.rate == 5.8 and "best of" in b.product_note


def test_freshness_and_tier():
    df = mk(
        [
            ("Sberbank", "corporate", 3, 10, 0, 365, 7.2, "2026-11-10"),
            ("A", "Callable", 3, 10, 0, 365, 5.6, "2026-07-01"),
            ("B", "Callable", 3, 10, 0, 365, 4.0, "2026-10-01"),
        ]
    )
    r = M.scenarios(df, amounts=[5], tenors=[90], today=T)["rows"].set_index("bank")
    assert r.loc["Sberbank", "freshness"] == "Fresh" and r.loc["A", "freshness"] == "Stale" and r.loc["B", "freshness"] == "Aging"
    assert r.loc["Sberbank", "rate_tier"] == "High" and r.loc["A", "rate_tier"] == "Medium" and r.loc["B", "rate_tier"] == "Low"


def test_new_bank_appears_without_code_change():
    df = mk([("Sberbank", "corporate", 3, 10, 0, 365, 6.0), ("A", "Callable", 3, 10, 0, 365, 5.0)])
    n1 = M.scenarios(df, amounts=[5], tenors=[90], today=T)["scen"].iloc[0].peer_count
    df2 = pd.concat([df, mk([("Canara", "Callable", 3, 10, 0, 365, 5.5)])], ignore_index=True)
    s = M.scenarios(df2, amounts=[5], tenors=[90], today=T)["scen"].iloc[0]
    assert (n1, s.peer_count) == (1, 2)
