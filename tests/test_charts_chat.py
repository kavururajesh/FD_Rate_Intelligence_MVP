import json

import pytest

from src.domain import charts as C
from src.llm.offline import OfflineLLM
from src.service import FDService


@pytest.fixture()
def live(store, fixture_site, files):
    svc = FDService(store, OfflineLLM(), files)
    ctx = svc.refresh()
    svc.approve(ctx.run_id)
    return svc


def test_chart_specs_come_from_data(live):
    _, df, _ = live.data()
    spec = C.rate_curve(df, 10)
    assert spec["kind"] == "line" and spec["series"][0]["name"].startswith("Sberbank") and len(spec["x"]) == len(spec["series"][0]["values"])
    assert C.bank_ranking(df, 10, 90)["series"][0]["values"][0] == 7.0
    pie = C.lead_share(df, 10)
    assert pie["kind"] == "pie" and sum(pie["series"][0]["values"]) == 20
    assert C.gap_heatmap(df)["kind"] == "heatmap" and C.deposit_size(df, 90)["kind"] == "bar_line"
    h = C.history(live.store.history(), 10, 90)
    assert h["series"][0]["values"][-1] == 7.0
    json.dumps(spec)  # specs are plain JSON


def test_comparison_question_gets_a_chart_with_explanation(live):
    a = live.ask("Compare Sberbank with other banks at 10 cr across tenors")
    assert a.chart and a.chart["kind"] == "line" and a.chart_note and a.grounded
    assert "16 of 20" in a.chart_note  # callable deposits only, like the dashboard


def test_simple_question_gets_the_matching_chart(live):
    """A lookup gets the bank ranking for that amount and tenor - built by Python from the same data as the text."""
    a = live.ask("What is the rate for 10 cr for 90 days?")
    assert "7%" in a.text and a.grounded
    assert a.chart and a.chart["kind"] == "bar" and a.chart["title"] == "Banks compared: ₹10 Cr, 90d" and a.chart_note


@pytest.mark.parametrize(
    "tool,args,kind",
    [
        ("get_rates", {"amount_cr": 10, "days": 90}, "bar"),
        ("compare_tenors", {"amount_cr": 10}, "line"),
        ("size_sensitivity", {"days": 90}, "bar_line"),
        ("get_findings", {"amount_cr": 10}, "pie"),
        ("scorecard", {}, "heatmap"),
    ],
)
def test_every_data_tool_offers_a_chart(live, tool, args, kind):
    from src.tools.analytics_tools import build_analytics_tools

    _, df, prev = live.data()
    fallback = []
    ok, _ = build_analytics_tools(df, prev, sink=[], fallback=fallback).call(tool, args)
    assert ok and fallback and fallback[-1]()["kind"] == kind


def test_chart_the_agent_drew_wins_over_the_default(live):
    from src.agent.analyst import AnalystAgent
    from src.llm.offline import ScriptedLLM

    _, df, prev = live.data()
    llm = ScriptedLLM(
        [
            json.dumps(dict(thought="a", action="get_rates", args=dict(amount_cr=10, days=90))),
            json.dumps(dict(thought="b", action="plot", args=dict(subject="lead_share", amount_cr=10))),
            json.dumps(dict(thought="c", final="Sberbank is shown against peers.")),
            "Sberbank is competitive.",
        ]
    )
    assert AnalystAgent(llm, df, prev).ask("rates at 10 cr?").chart["kind"] == "pie"


def test_no_chart_without_data(live):
    from src.agent.analyst import AnalystAgent
    from src.llm.offline import ScriptedLLM

    _, df, prev = live.data()
    llm = ScriptedLLM([json.dumps(dict(thought="a", action="data_quality", args={})), json.dumps(dict(thought="b", final="All sources are current."))])
    assert AnalystAgent(llm, df, prev).ask("which sources are stale?").chart is None  # data quality is a table answer, no chart


def test_chart_note_never_contains_invented_numbers(live):
    from src.agent.analyst import AnalystAgent
    from src.llm.offline import ScriptedLLM

    _, df, prev = live.data()
    llm = ScriptedLLM(
        [
            json.dumps(dict(thought="x", action="plot", args=dict(subject="lead_share", amount_cr=5))),
            json.dumps(dict(thought="y", final="Here is the split.")),
            "Sberbank leads at 99 of 100 points.",
        ]
    )  # invented figures in the explanation
    a = AnalystAgent(llm, df, prev).ask("what share of tenors does Sberbank lead at 5 cr?")
    assert a.chart and "99" not in a.chart_note and "deposit periods" in a.chart_note  # falls back to the computed facts


def test_unknown_chart_subject_is_reported_to_the_agent(live):
    from src.tools.analytics_tools import build_analytics_tools

    _, df, prev = live.data()
    ok, obs = build_analytics_tools(df, prev, sink=[]).call("plot", {"subject": "radar"})
    assert not ok and "subject must be one of" in obs


def test_model_that_answers_without_tools_is_pushed_to_use_them(live):
    """A model that invents numbers on its first reply must be sent back to call a tool; the final answer then comes from data."""
    from src.agent.analyst import AnalystAgent
    from src.llm.offline import ScriptedLLM

    _, df, prev = live.data()
    llm = ScriptedLLM(
        [
            json.dumps(dict(thought="x", final="Best is BankX at 7.45%.")),  # no tool: made-up
            json.dumps(dict(thought="ok", action="plot", args=dict(subject="rate_curve", amount_cr=10))),
            json.dumps(dict(thought="y", final="Sberbank is shown against peers.")),
            "Sberbank is competitive.",
        ]
    )
    a = AnalystAgent(llm, df, prev).ask("Compare Sberbank with other banks at 10 cr across tenors")
    assert a.chart and "7.45" not in a.text and any("without using any data tool" in s for s in a.steps)
