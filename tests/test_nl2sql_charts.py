"""Charts for 'Ask the data' answers: chosen from the result's shape by fixed rules; every plotted value is a cell of the result."""

from src.config import settings as S
from src.nl2sql import charting


def _cells(rows):
    return {float(v) for r in rows for v in r if isinstance(v, (int, float)) and not isinstance(v, bool)}


def _plotted(spec):
    return {v for s in spec["series"] for v in s["values"] if v is not None}


def test_banks_at_one_point_give_a_bar_with_sberbank_named_like_the_dashboard():
    cols = ["bank", "product", "rate_pct", "gap_to_sberbank_bps"]
    rows = [["RBL", "callable", 7.0, -300.0], ["HDFC", "withdrawable", 6.5, -250.0], ["Sberbank", "corporate", 4.0, None]]
    ch = charting.suggest(cols, rows, "Top banks at 25 Cr for 1 year")
    assert ch["kind"] == "bar" and ch["x"] == ["RBL callable", "HDFC withdrawable", S.SBER] and ch["series"][0]["values"] == [7.0, 6.5, 4.0]
    assert _plotted(ch) <= _cells(rows) and ch["unit"] == "%"


def test_question_about_gaps_plots_the_gap_not_the_rate():
    cols = ["scenario_id", "sberbank_rate_pct", "peer_median_pct", "gap_to_median_bps"]
    rows = [["₹50 Cr · 1y", 4.0, 6.8, -280.0], ["₹25 Cr · 3y", 4.0, 6.575, -257.5]]
    ch = charting.suggest(cols, rows, "Where are we lagging?")
    assert ch["kind"] == "bar" and ch["series"][0]["values"] == [-280.0, -257.5] and ch["unit"] == "bps"
    assert "Widest shortfall" in ch["facts"][0]


def test_measures_across_tenor_labels_give_lines_in_query_order_with_sberbank_first():
    cols = ["tenor_label", "peer_median_pct", "sberbank_rate_pct", "gap_to_median_bps"]
    rows = [["7d", 3.7, 3.75, 5.0], ["90d", 5.1, 7.0, 190.0], ["1y", 6.4, 4.0, -240.0]]
    ch = charting.suggest(cols, rows, "Sberbank against the median by tenor")
    assert ch["kind"] == "line" and ch["x"] == ["7d", "90d", "1y"]
    assert [s["name"] for s in ch["series"]] == [S.SBER, "Peer median"]  # % only: bps never shares the axis
    assert _plotted(ch) <= _cells(rows)


def test_one_line_per_bank_across_tenors():
    cols = ["bank", "product", "tenor_days", "rate_pct"]
    rows = [["Sberbank", "corporate", 90, 7.0], ["Sberbank", "corporate", 365, 4.0], ["HDFC", "withdrawable", 90, 5.5], ["HDFC", "withdrawable", 365, 6.5]]
    ch = charting.suggest(cols, rows, "")
    assert ch["kind"] == "line" and [s["name"] for s in ch["series"]] == [S.SBER, "HDFC withdrawable"] and ch["x"] == ["90d", "1y"]


def test_amount_by_tenor_grid_gives_a_heatmap():
    cols = ["amount_cr", "tenor_days", "gap_to_median_bps"]
    rows = [[5, 90, 10.0], [5, 365, -20.0], [10, 90, 30.0], [10, 365, -40.0]]
    ch = charting.suggest(cols, rows, "")
    assert ch["kind"] == "heatmap" and [s["name"] for s in ch["series"]] == ["₹5 Cr", "₹10 Cr"] and ch["series"][1]["values"] == [30.0, -40.0]


def test_no_chart_when_it_would_need_merging_or_there_is_nothing_to_plot():
    assert charting.suggest(["bank", "rate_pct"], [["RBL", 7.0]], "") is None  # one row: the table is enough
    assert charting.suggest(["bank", "effective"], [["RBL", "2026-10-21"], ["SBI", "2026-10-17"]], "") is None  # no numbers
    dup = [["RBL", "callable", 90, 7.0], ["RBL", "callable", 90, 6.9], ["SBI", "callable", 90, 6.0]]
    assert charting.suggest(["bank", "product", "tenor_days", "rate_pct"], dup, "") is None  # two values for one point: never merged


def test_rate_question_plots_the_rate_and_gaps_say_their_sign():
    cols = ["bank", "rate_pct", "gap_to_sberbank_bps"]
    rows = [["RBL", 7.0, -300.0], ["HDFC", 6.8, -280.0]]
    ch = charting.suggest(cols, rows, "Which banks pay more than 6.5% at 25 Cr for 1 year?")
    assert ch["series"][0]["values"] == [7.0, 6.8] and ch["unit"] == "%"  # the question is about rates
    gap = charting.suggest(cols, rows, "What is each bank's gap to Sberbank in bps?")
    assert gap["series"][0]["name"] == "Sberbank minus bank" and "(bps)" in gap["title"]
    assert any("pays MORE than Sberbank" in f for f in gap["facts"])  # negative gap explained, never read backwards
