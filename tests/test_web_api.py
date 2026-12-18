"""JSON API used by the MVP screens: app state, AI Assistant, Raw / Live switch, same access for everyone, removed screens are gone."""

import pytest
from fastapi.testclient import TestClient

from src.api import web
from src.api.routes import create_app
from src.config import settings as S
from src.llm.offline import OfflineLLM
from src.service import FDService


@pytest.fixture()
def empty(store, files, monkeypatch):
    monkeypatch.setattr(web, "svc", FDService(store, OfflineLLM(), files))
    return TestClient(create_app())


@pytest.fixture()
def client(store, fixture_site, files, monkeypatch, browser):  # `browser` skips these tests when no browser is installed (HDFC is read through one)
    svc = FDService(store, OfflineLLM(), files)
    ctx = svc.refresh()
    svc.approve(ctx.run_id)
    monkeypatch.setattr(web, "svc", svc)
    return TestClient(create_app())


def test_first_start_live_has_no_data_but_the_app_still_answers(empty):
    m = empty.get("/api/meta").json()
    assert m["has_data"] is False and "pending_review" not in m
    assert empty.post("/api/chat", json={"question": "hi"}).json()["status"] == "no_data"
    r = empty.get("/api/market/overview", params={"mode": "live"})
    assert r.status_code == 404 and "scheduled refresh" in r.json()["detail"]


def test_meta_lists_both_datasets(client):
    m = client.get("/api/meta").json()
    assert m["has_data"] and m["peers"] and "Sberbank corporate" not in m["peers"]
    assert set(m["datasets"]) == {"live", "raw"} and m["datasets"]["live"]["has_data"]


def test_chat_returns_chart_and_note(client):
    a = client.post("/api/chat", json={"question": "Compare Sberbank with other banks at 10 cr across tenors"}).json()
    assert a["chart"]["kind"] == "line" and a["note"] and a["grounded"]
    t = client.post("/api/chat", json={"question": "What is the best rate for 10 cr for 90 days?"}).json()
    assert t["chart"]["kind"] == "bar" and t["text"]  # a lookup gets the bank ranking chart
    assert client.post("/api/chat", json={"question": "  "}).status_code == 422
    assert client.delete("/api/chat").json() == {"ok": True}


def test_everyone_has_the_same_access_but_other_websites_cannot_post(empty):
    assert empty.get("/api/meta").status_code == 200  # no sign-in
    evil = {"origin": "http://evil.example"}
    assert empty.post("/api/chat", json={"question": "hi"}, headers=evil).status_code == 403
    assert empty.delete("/api/chat", headers=evil).status_code == 403


def test_removed_screens_are_gone(empty):
    for url in (
        "/api/ops/summary",
        "/api/ops/health",
        "/api/admin/banks",
        "/api/auth/me",
        "/api/standard",
        "/api/export",
        "/api/report",
        "/api/dashboard",
        "/api/nl2sql/schema",
        "/api/market/export",
        "/api/market/quality",
    ):
        assert empty.get(url).status_code in (404, 405), url


def test_spa_is_served_and_unknown_paths_fall_back(client):
    from src.config import settings as S

    if (S.ROOT / "web" / "dist" / "index.html").exists():
        assert '<div id="root">' in client.get("/").text
        assert '<div id="root">' in client.get("/some/client/route").text
    assert client.get("/api/meta").headers["content-type"].startswith("application/json")


def test_meta_says_when_sberbank_was_not_read(empty, monkeypatch):
    """The UI warns when Sberbank has only carried-forward (stale) rates, so an older rate is never read as current."""
    raw = empty.get("/api/meta", params={"mode": "raw"}).json()
    assert raw["has_data"] and raw["sber_stale"] is False and raw["as_of"]
    _, df = web.svc.raw_data()
    stale = df.assign(status=df.status.where(df.series != S.SBER, "stale"))
    monkeypatch.setattr(web.svc, "raw_data", lambda: ({"run_id": "raw-test"}, stale))
    assert empty.get("/api/meta", params={"mode": "raw"}).json()["sber_stale"] is True
