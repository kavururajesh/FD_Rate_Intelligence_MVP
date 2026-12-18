"""MVP additions: the all-banks comparison chart and the optional bank link check (no network needed)."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from src.api import links_api
from src.api.routes import create_app
from src.config import settings as S
from src.tools import preflight
from src.tools.sources import load_sources


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app())


def test_all_banks_chart_has_every_bank_with_sberbank_first(client):
    ch = client.get("/api/market/pricing", params=dict(mode="raw", amount=15)).json()["charts"]["detail"]
    names = [s["name"] for s in ch["series"]]
    assert ch["kind"] == "line" and ch["title"].startswith("All banks by period") and names[0] == "Sberbank corporate" and len(names) >= 3
    assert all(len(s["values"]) == len(ch["x"]) for s in ch["series"]) and {"89d", "90d", "91d"} <= set(ch["x"])
    assert ch["facts"] and "periods" in ch["facts"][-1]
    one = client.get("/api/market/pricing", params=dict(mode="raw", amount=15, banks="HDFC")).json()["charts"]["detail"]
    assert [s["name"] for s in one["series"]] == ["Sberbank corporate", "HDFC"]  # follows the "Banks to compare" filter


def test_link_check_lists_every_enabled_bank_page():
    rows = links_api.targets()
    assert len(rows) >= 10 and all(r["url"].startswith("http") for r in rows)
    assert len({r["url"] for r in rows}) == len(rows)  # each page checked once
    assert "Sberbank" in {r["bank"] for r in rows}


def test_link_check_is_the_main_project_check(monkeypatch):
    """Same check as the full application (src/tools/preflight.py): same pages, results and messages."""
    main = Path(__file__).resolve().parents[2] / "FD_Rate_Analysis" / "src" / "tools" / "preflight.py"
    if main.exists():
        assert main.read_bytes() == Path(preflight.__file__).read_bytes()
    assert [r["url"] for r in links_api.targets()] == list(dict.fromkeys(s.url for s in load_sources(S.BANKS_FILE)))

    class R:
        def __init__(self, c):
            self.status_code = c

        def close(self):
            pass

    codes = {"https://a.test/ok": 200, "https://a.test/gone": 404, "https://b.test/blocked": 403}

    def fake_get(url):
        if url not in codes:
            raise ConnectionError("[Errno 11004] getaddrinfo failed")
        return R(codes[url])

    srcs = [SimpleNamespace(id=f"s{i}", bank="X", product="P", url=u) for i, u in enumerate([*codes, "https://c.test/down", "https://a.test/ok"])]
    monkeypatch.setattr(preflight, "load_sources", lambda _p: srcs)
    monkeypatch.setattr(preflight, "_get", fake_get)
    r = links_api.check_all()
    assert r["total"] == 4 and r["ok"] == 1  # the repeated page is checked once
    by = {x["url"]: x for x in r["rows"]}
    assert by["https://a.test/ok"]["message"] == "Reachable" and by["https://a.test/ok"]["code"] == 200
    assert "403" in by["https://b.test/blocked"]["message"] and "404" in by["https://a.test/gone"]["message"]
    assert by["https://c.test/down"]["message"].startswith("Cannot connect") and by["https://c.test/down"]["code"] == 0
    assert r["rows"][-1]["ok"]  # problems listed first


def test_link_check_is_an_optional_endpoint(client):
    assert client.get("/api/meta", params=dict(mode="raw")).json()["link_check"] is True
    r = client.get("/api/links/targets")  # no network: lists the pages only
    assert r.status_code == 200 and r.json()["total"] == len(links_api.targets())


def test_sberbank_pricing_matches_the_reference_workbook_sheet1(client):
    """Sheet1 of the reference workbook: 31-90d pricing by size, the small-balance weak spot, the Rs100Cr+ drop, the 91-day turning point."""
    d = client.get("/api/market/pricing", params=dict(mode="raw", amount=4, tenor=90)).json()["charts"]
    size = d["by_size"]
    assert size["x"][-3:] == ["₹50–75 Cr", "₹75–100 Cr", "₹100 Cr+"]  # split at Sberbank's own Rs 75 Cr step
    assert size["series"][0]["values"] == [0.75] + [6.0] * 11  # 31-90 days, the 12 standard slabs: Sberbank publishes two rates (below / from Rs 3 Cr), the 3 Cr+ rate applies to every higher slab
    assert not any("more than one rate" in f for f in size["facts"])  # each Sberbank slab now has one rate
    assert "5.25 percentage points" in size["facts"][0]
    curves = {s["name"]: dict(zip(d["size_curves"]["x"], s["values"])) for s in d["size_curves"]["series"]}
    small, big = curves["Sberbank < ₹3 Cr"], curves["Sberbank ₹100 Cr+"]
    assert small["120d"] == 5.0 and small["210d"] == 1.25  # 91-180d 5%, 181-240d only 1.25%
    assert big["240d"] == 6.0 and big["270d"] == 4.5 and big["1y"] == 4.0  # Rs 3 Cr and above (every higher slab): 6% to 240d, then 4.5%, then 4%
    assert {"89d", "90d", "91d"} <= set(d["detail"]["x"])  # the 89-90-91 day boundary is visible
    # the competitor that overtakes Sberbank depends on the other banks' latest Raw rates (refreshed with raw-update)
    fact = d["detail"]["facts"][0]  # which bank is ahead depends on the latest Raw rates of all 16 banks, so only the shape is fixed
    assert ("loses the lead at" in fact or "is behind from" in fact) and "Sberbank" in fact and "%" in fact
