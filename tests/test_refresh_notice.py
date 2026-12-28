"""The Overview notice of the newest refresh: what did not work is listed, everything fine = no notice, and /meta always carries it."""

from datetime import datetime, timedelta

import pandas as pd
from fastapi.testclient import TestClient

from src.api import web
from src.api.routes import create_app
from src.domain.schema import COLUMNS
from src.llm.offline import OfflineLLM
from src.service import FDService


def _rows(source_id, status):
    r = dict.fromkeys(COLUMNS, "")
    r.update(source_id=source_id, bank="RBL", product="callable", series="RBL callable", status=status, amt_label="₹3Cr to ₹10Cr",
             tenor_label="7 days", amt_lo=3.0, amt_hi=10.0, d_lo=7, d_hi=14, rate=6.5)
    return pd.DataFrame([r])[COLUMNS]


def _fail(source_id, msg="ScrapeError: rbl: scraper stopped (timeout)"):
    return dict(source_id=source_id, ok=False, method="failed", detail=dict(errors=[msg]))


def _ok(source_id):
    return dict(source_id=source_id, ok=True, method="scraper", detail={})


def test_no_refresh_yet_is_reported(store, files):
    r = FDService(store, OfflineLLM(), files).refresh_report()
    assert r["run_id"] is None and r["problems"] and "No refresh has run yet" in r["problems"][0]


def test_a_clean_refresh_today_has_no_notice(store, files):
    store.save_run("r1", "published", "live", _rows("rbl_callable", "current"), [_ok("rbl_callable")], [], {})
    assert FDService(store, OfflineLLM(), files).refresh_report()["problems"] == []


def test_each_bank_that_failed_is_listed_with_what_is_shown(store, files):
    df = pd.concat([_rows("rbl_callable", "stale"), _rows("axis_callable", "current")])
    store.save_run("r1", "published", "live", df, [_fail("rbl_callable"), _fail("kotak_callable"), _ok("axis_callable")], [], {"carried": ["rbl_callable"]})
    p = FDService(store, OfflineLLM(), files).refresh_report()["problems"]
    assert len(p) == 2
    assert p[0].startswith("RBL callable: could not be read - its last verified rates are shown, marked as older") and "timeout" in p[0]
    assert p[1].startswith("Kotak Mahindra callable: could not be read - no rates are shown for it")


def test_a_stopped_refresh_and_a_missing_day_are_reported(store, files):
    store.save_run("r1", "blocked", "live", None, [], ["duplicate rate cells in the combined dataset"], {})
    p = FDService(store, OfflineLLM(), files).refresh_report()["problems"]
    assert "stopped" in p[0] and "duplicate rate cells" in p[0] and "next scheduled refresh" in p[0]
    old = (datetime.now() - timedelta(days=2)).isoformat(timespec="seconds")
    with store._conn() as con:
        con.execute("UPDATE runs SET created=? WHERE run_id='r1'", (old,))
    assert any("No refresh has run today" in x for x in FDService(store, OfflineLLM(), files).refresh_report()["problems"])


def test_meta_always_carries_the_notice_and_never_breaks(store, files, monkeypatch):
    svc = FDService(store, OfflineLLM(), files)
    monkeypatch.setattr(web, "svc", svc)
    client = TestClient(create_app())
    assert client.get("/api/meta").json()["last_refresh"]["problems"]  # no refresh yet
    monkeypatch.setattr(svc, "refresh_report", lambda: 1 / 0)
    assert client.get("/api/meta").json()["last_refresh"]["problems"] == []  # a broken report never breaks the screens
