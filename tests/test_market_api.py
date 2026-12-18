"""Market-intelligence API + grounded chart/dashboard Q&A (raw dataset = the shared workbook in our standard format; no mocks of results)."""

import json

import pytest
from fastapi.testclient import TestClient

from src.api import web
from src.api.routes import create_app
from src.config import settings as S
from src.domain.periods import band_of
from src.domain import raw_workbook
from src.llm.offline import OfflineLLM, ScriptedLLM
from src.service import FDService


@pytest.fixture()
def client(store, files, tmp_path, monkeypatch):
    monkeypatch.setattr(S, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(raw_workbook, "UPLOADED", tmp_path / "raw" / "uploaded_workbook.xlsx")
    monkeypatch.setattr(web, "svc", FDService(store, OfflineLLM(), files))
    return TestClient(create_app())


def test_overview_numbers_match_the_dataset(client):
    j = client.get("/api/market/overview", params=dict(mode="raw", amount=10, tenor=365)).json()
    h = j["headline"]
    AT = band_of(365).at  # '1 year to under 2 years' is compared at its own day (config/period_bands.yaml)
    assert j["source"]["mode"] == "raw" and h["amount"] == 10 and h["tenor_days"] == AT == 450
    # independent check straight from the standard table: Sberbank corporate at 10 Cr / 1y
    df = raw_workbook.load()[1]
    s = df[(df.series == S.SBER) & (df.amt_lo <= 10) & (df.amt_hi > 10) & (df.d_lo <= AT) & (df.d_hi >= AT)]
    assert h["sb_rate"] == float(s.rate.iloc[0])
    assert set(j["charts"]) == {"curve", "position", "heatmap", "lead_cost"} and j["findings"]


def test_filters_are_validated(client):
    assert client.get("/api/market/overview", params=dict(mode="raw", policy="weird")).status_code == 422
    assert client.get("/api/market/simulate", params=dict(mode="raw", adj_bps=7)).status_code == 422
    assert client.get("/api/market/simulate", params=dict(mode="raw", adj_bps=305)).status_code == 422
    assert client.get("/api/market/overview", params=dict(mode="nope")).status_code == 422
    assert client.get("/api/market/overview", params=dict(mode="raw", amounts="abc")).status_code == 422


def test_simulator_matches_formula_and_moves_rank(client):
    base = client.get("/api/market/simulate", params=dict(mode="raw", amount=10, tenor=365, adj_bps=0)).json()["scenario"]
    up = client.get("/api/market/simulate", params=dict(mode="raw", amount=10, tenor=365, adj_bps=100)).json()["scenario"]
    assert up["adj_cost_lakh"] == round(10 * 100 * 450 / 36500, 2) == 12.33  # compared at the band's day (450 days)
    assert up["proj_rank"] <= base["sb_rank"] and up["sb_rank"] == base["sb_rank"]


def test_new_bank_in_the_standard_file_flows_to_every_view(client, tmp_path, monkeypatch):
    df = raw_workbook.load()[1]
    new = df[df.bank == "HDFC"].copy()
    new["bank"], new["series"], new["source_id"] = "Canara Bank", "Canara Bank Callable FD", "canara"
    new["rate"] = new.rate + 0.4
    f = tmp_path / "std.csv"
    pd_concat = __import__("pandas").concat([df, new], ignore_index=True)
    pd_concat.to_csv(f, index=False)
    monkeypatch.setattr(S, "RAW_STANDARD", f)
    raw_workbook.build_dataset()  # what the app does when the Raw file changes
    opts = client.get("/api/market/options", params=dict(mode="raw")).json()
    assert "Canara Bank" in opts["banks"]
    cmp = client.get("/api/market/compare", params=dict(mode="raw", amount=10, tenor=90)).json()
    assert "Canara Bank" in [r["bank"] for r in cmp["table"]] and "Canara Bank" in cmp["chart"]["x"]


def test_offline_answer_is_built_from_computed_facts(client):
    r = client.post("/api/market/ask", json=dict(question="Where do we lag?", mode="raw", scope="dashboard")).json()
    assert r["engine"] == "offline" and "comparable amount and period cases" in r["text"]


def test_chart_question_uses_that_chart_only(client):
    chart = client.get("/api/market/curves", params=dict(mode="raw", amount=10)).json()["charts"]["curve"]
    r = client.post("/api/market/ask", json=dict(question="Why is there a gap at long tenors?", mode="raw", scope="chart", chart=chart)).json()
    assert r["grounded"] and r["text"]
    assert client.post("/api/market/ask", json=dict(question="x", mode="raw", scope="chart")).status_code == 422


def test_llm_answer_with_invented_numbers_is_replaced_by_facts(client, monkeypatch):
    bad = ScriptedLLM(["Sberbank pays 9.87% and leads by 431 bps everywhere.", "Still 9.87% and 431 bps."])
    bad.is_offline = False
    monkeypatch.setattr(web.svc, "llm", bad)
    r = client.post("/api/market/ask", json=dict(question="How are we doing?", mode="raw", scope="dashboard")).json()
    assert r["engine"] == "fallback" and "9.87" not in r["text"] and "431" not in r["text"]


def test_llm_answer_with_verified_numbers_is_kept(client, monkeypatch):
    ov = client.get("/api/market/overview", params=dict(mode="raw", amount=10, tenor=90)).json()["headline"]
    good = ScriptedLLM([f"At 10 Cr for 90d Sberbank pays {ov['sb_rate']:g}% against a peer median of {ov['peer_median']:g}%."])
    good.is_offline = False
    monkeypatch.setattr(web.svc, "llm", good)
    r = client.post("/api/market/ask", json=dict(question="Compare us with the median", mode="raw", scope="dashboard")).json()
    assert r["engine"] == "llm" and f"{ov['sb_rate']:g}%" in r["text"]


def test_simulator_question_sees_the_simulated_rate(client, monkeypatch):
    sim = client.get("/api/market/simulate", params=dict(mode="raw", amount=3, tenor=270, adj_bps=100)).json()["scenario"]
    llm = ScriptedLLM([f"After the change Sberbank pays {sim['sb_rate_adj']:g}%."])
    llm.is_offline = False
    monkeypatch.setattr(web.svc, "llm", llm)
    r = client.post(
        "/api/market/ask", json=dict(question="What is our rate after the change?", mode="raw", scope="dashboard", amount=3, tenor=270, adj_bps=100)
    ).json()
    sent = llm.calls[0][1][1]["content"]
    assert '"simulation"' in sent and '"sb_rate_adj"' in sent and sent.index('"simulation"') < sent.index('"scenarios"')  # never cut off by the size limit
    assert r["engine"] == "llm" and f"{sim['sb_rate_adj']:g}%" in r["text"]


def test_long_context_is_shortened_by_whole_rows_not_cut(monkeypatch):
    from src.agent import market_qa

    ctx = dict(scope="dashboard", headline=dict(sb_rate=7.0), simulation=dict(change_bps=25), scenarios=[dict(id=i, pad="x" * 200) for i in range(200)])
    out = json.loads(market_qa._fit(ctx, limit=5000))  # still valid JSON: nothing cut mid-way
    assert out["simulation"]["change_bps"] == 25 and out["headline"]["sb_rate"] == 7.0 and 0 < len(out["scenarios"]) < 200


def test_heatmap_chart_and_ask_ai_use_the_page_filters(client, monkeypatch):
    allh = client.get("/api/market/heatmap", params=dict(mode="raw")).json()["chart"]
    lag = client.get("/api/market/heatmap", params=dict(mode="raw", position="Lagging")).json()

    def filled(ch):
        return sum(v is not None for s in ch["series"] for v in s["values"])

    assert 0 < filled(lag["chart"]) < filled(allh) and filled(lag["chart"]) == len(lag["table"]["rows"] if isinstance(lag["table"], dict) else lag["table"])
    llm = ScriptedLLM(["ok"])
    llm.is_offline = False
    monkeypatch.setattr(web.svc, "llm", llm)
    client.post("/api/market/ask", json=dict(question="Summarise", mode="raw", scope="dashboard", position="Lagging"))
    sent = llm.calls[0][1][1]["content"]
    assert '"position":"Lagging"' in sent and '"Leader"' not in sent.split('"scenarios"')[1]  # only the filtered scenarios reach the AI


def test_overview_lists_each_banks_exact_rates_inside_the_selected_period(client):
    j = client.get("/api/market/overview", params=dict(mode="raw", amount=10, tenor=90)).json()
    p = j["period"]
    assert (p["label"], p["from_day"], p["to_day"], p["compared_at"]) == ("31-90 days", 31, 90, 66)
    sber = next(b for b in p["banks"] if b["bank"] == "Sberbank")
    assert sber["ranges"] and all(31 <= r["from_day"] <= r["to_day"] <= 90 for r in sber["ranges"])  # only days inside the band, never outside
    for b in p["banks"]:
        days = [(r["from_day"], r["to_day"]) for r in b["ranges"]]
        assert days == sorted(days) and all(a[1] < n[0] for a, n in zip(days, days[1:]))  # no overlap
        assert all(r["rate"] > 0 for r in b["ranges"])
    # the headline rate (read at day 66) must be one of the rates listed for the day ranges that contain day 66
    h = j["headline"]["sb_rate"]
    assert any(r["from_day"] <= 66 <= r["to_day"] and r["rate"] == h for r in sber["ranges"])


def test_exact_day_is_read_at_that_very_day_not_at_the_band_day(client):
    band = client.get("/api/market/overview", params=dict(mode="raw", amount=10, tenor=90)).json()
    exact = client.get("/api/market/overview", params=dict(mode="raw", amount=10, tenor=90, day=90)).json()
    assert band["selected"]["tenor"] == 66 and exact["selected"]["tenor"] == 90 and exact["period"]["exact"] and exact["period"]["compared_at"] == 90
    # Sberbank's exact 90-day rate is the one published for a range that contains day 90
    sber = next(b for b in exact["period"]["banks"] if b["bank"] == "Sberbank")
    last = [r for r in sber["ranges"] if r["from_day"] <= 90 <= r["to_day"]]
    assert last and exact["headline"]["sb_rate"] == last[0]["rate"]
    assert client.get("/api/market/overview", params=dict(mode="raw", amount=10, tenor=90, day=0)).status_code == 422
