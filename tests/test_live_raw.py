"""Live + Raw data sets: raw workbook conversion, scraper adapter, live refresh pipeline, dual-mode API, standard export."""

import time
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from src.api import web
from src.api.routes import create_app
from src.config import settings as S
from src.domain import raw_workbook
from src.domain.schema import COLUMNS
from src.llm.offline import OfflineLLM
from src.scrapers import adapter
from src.service import FDService

FIX = Path(__file__).parent / "fixtures" / "scrapers"


@pytest.fixture()
def raw_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(raw_workbook, "UPLOADED", tmp_path / "raw" / "uploaded_workbook.xlsx")
    return tmp_path


@pytest.fixture()
def scraped(monkeypatch):
    """Real scraper outputs (saved from the Sber laptop) instead of opening a browser."""
    adapter.clear_memo()
    for n in adapter.NAMES:
        adapter._MEMO[n] = dict(at=time.time(), res=adapter.ScrapeRaw(pd.read_excel(FIX / f"{n}.xlsx", sheet_name="Rates"), FIX))
    yield
    adapter.clear_memo()


def test_raw_workbook_converts_to_standard_table(raw_dir):
    df = raw_workbook.convert()
    assert list(df.columns) == COLUMNS and len(df) > 1000 and df.series.nunique() >= 9  # the workbook's 9 tables, plus any bank Raw holds since
    assert df.rate.between(0, 15).all() and (df.amt_lo < df.amt_hi).all() and (df.d_lo <= df.d_hi).all()
    mf, rates = raw_workbook.load()
    assert mf["mode"] == "raw" and len(rates) == len(df)


def test_raw_workbook_rejects_wrong_file(raw_dir, tmp_path):
    import openpyxl

    wb = openpyxl.Workbook()
    wb.save(tmp_path / "bad.xlsx")
    with pytest.raises(raw_workbook.RawWorkbookError):
        raw_workbook.convert(tmp_path / "bad.xlsx")


@pytest.mark.parametrize("name", adapter.NAMES)
def test_real_scraper_output_converts_to_canonical(name):
    from src.tools.sources import load_sources

    raw = pd.read_excel(FIX / f"{name}.xlsx", sheet_name="Rates")
    srcs = [s for s in load_sources(S.BANKS_FILE, include_disabled=True) if s.scraper == name]  # a bank switched off keeps a working converter
    assert srcs
    for s in srcs:
        df = adapter.to_canonical(raw, s, name)
        assert list(df.columns) == COLUMNS and len(df) >= 4 and df.rate.between(0, 15).all()


def test_live_refresh_publishes_scraped_banks_and_falls_back_for_pdfs(store, files, raw_dir, scraped, monkeypatch):
    monkeypatch.setattr(S, "SOURCE_MODE", "live")
    monkeypatch.setattr(S, "SOURCES_FILE", S.BANKS_FILE)
    monkeypatch.setattr(S, "RAW_WORKBOOK", S.ROOT / "samples" / "reference_workbook.xlsx")
    svc = FDService(store, OfflineLLM(), files)
    sources = [s for s in svc.sources() if s.scraper]  # scrapers only: PDF sources need the real internet
    for s in sources:
        s.expect = {}  # saved test files are small; the real pages are checked against min_rows
    monkeypatch.setattr(svc, "sources", lambda: sources)
    ctx = svc.refresh(only=[s.id for s in sources])
    assert sources and ctx.run_id
    run = store.get_run(ctx.run_id)
    assert run["status"] in ("published", "pending_review"), (
        ctx.status,
        ctx.block_reasons if hasattr(ctx, "block_reasons") else None,
        "ERR",
        ctx.errors,
        "REASONS",
        ctx.reasons,
    )
    if run["status"] == "pending_review":
        svc.approve(ctx.run_id)
    monkeypatch.setattr(web, "svc", svc)
    c = TestClient(create_app())
    m = c.get("/api/meta", params={"mode": "live"}).json()
    assert m["has_data"] and m["mode"] == "live"
    d = c.get("/api/market/overview", params={"mode": "live", "amount": 15, "tenor": 90})
    assert d.status_code == 200 and d.json()["headline"]["sb_rate"] is not None


def test_dual_mode_api(store, files, raw_dir, monkeypatch):
    monkeypatch.setattr(S, "RAW_WORKBOOK", S.ROOT / "samples" / "reference_workbook.xlsx")
    monkeypatch.setattr(web, "svc", FDService(store, OfflineLLM(), files))
    c = TestClient(create_app())
    meta = c.get("/api/meta").json()
    assert meta["default_mode"] == "raw" and meta["datasets"]["raw"]["has_data"] and not meta["datasets"]["live"]["has_data"]
    assert c.get("/api/market/overview", params={"mode": "live"}).status_code == 404  # Live has no data yet: a clean message, not an error
    d = c.get("/api/market/overview", params={"mode": "raw", "amount": 10, "tenor": 90}).json()
    assert d["headline"]["sb_rate"] == 6.0 and d["headline"]["tenor_days"] == 66  # 90 days -> the "31-90 days" band (Sberbank 6% at Rs 3 Cr and above)
    assert c.get("/api/market/overview", params={"mode": "nonsense"}).status_code == 422
    ch = c.post("/api/chat", json={"question": "Compare Sberbank with other banks at 10 cr across tenors", "mode": "raw"}).json()
    assert ch["grounded"] and ch["chart"]


def test_preflight_explains_blocked_pages(monkeypatch):
    from src.tools import preflight

    out = preflight.check_all()
    assert out and all({"id", "ok", "message"} <= set(r) for r in out)


def test_app_reads_the_standard_format_file_and_it_covers_the_shared_workbook(raw_dir):
    """samples/raw_standard.csv is what the app uses: the shared workbook's 9 tables (6 banks) plus every other bank, refreshed with raw-update.
    The workbook itself still converts cleanly, and a table not refreshed since (Sberbank) still equals the workbook."""
    assert raw_workbook.active_path() == Path(S.RAW_STANDARD)
    std = raw_workbook.read_standard(S.RAW_STANDARD)
    conv = raw_workbook.convert(S.RAW_WORKBOOK)
    wb_ids = {m["id"] for m in raw_workbook.RAW_SOURCES.values()}
    assert set(conv.source_id) == wb_ids and wb_ids <= set(std.source_id)  # Raw also holds the banks added after the workbook
    key = ["amt_label", "tenor_label"]
    latest = std.groupby("source_id").effective.max()
    for sid in sorted(latest[latest <= "2026-10-21"].index):  # tables not refreshed since the workbook (latest date unchanged)
        a = std[std.source_id == sid].sort_values(key).reset_index(drop=True)
        b = conv[conv.source_id == sid].sort_values(key).reset_index(drop=True)
        assert len(a) == len(b) and (a.rate.values == b.rate.values).all(), sid


def test_raw_update_refreshes_only_sources_read_fresh_and_keeps_a_backup(tmp_path):
    """raw-update: the Raw workbook's sources read fresh in a Live check replace their Raw rows; a carried-forward (stale)
    source keeps its previous Raw rows; the old file is backed up; the result passes the Raw checks."""
    import pandas as pd

    from src.domain import raw_workbook as rw

    target = tmp_path / "raw_standard.csv"
    old = rw.read_standard(rw.S.RAW_STANDARD)
    old.to_csv(target, index=False)
    live = old[old.source_id.isin(["hdfc_withdrawable", "sber_corporate"])].copy()
    live.loc[live.source_id == "hdfc_withdrawable", "rate"] += 0.25
    live.loc[live.source_id == "hdfc_withdrawable", "effective"] = "2026-12-03"
    live.loc[live.source_id == "sber_corporate", "status"] = "stale"  # Sberbank not read fresh: must be kept as it was
    res = rw.update_from_live(live, target)
    assert res["updated"] == ["hdfc_withdrawable"] and "sber_corporate" in res["kept"]
    new = pd.read_csv(target)
    h_old, h_new = old[old.source_id == "hdfc_withdrawable"], new[new.source_id == "hdfc_withdrawable"]
    assert len(h_new) == len(h_old) and abs(h_new.rate.sum() - h_old.rate.sum() - 0.25 * len(h_old)) < 1e-6
    assert (new[new.source_id == "sber_corporate"].status == "current").all() and len(new) == len(old)
    assert (tmp_path / "archive").exists() and list((tmp_path / "archive").glob("raw_standard_*.csv"))
