import pandas as pd
import pytest

from src.domain.layout import LayoutError, LayoutSpec, apply_layout, suggest_layout
from src.domain.parsing import parse_amount, parse_days_arg, parse_tenor
from src.domain.schema import to_canonical
from src.domain.validation import diff_runs, validate_source


def test_tenor_parsing():
    assert parse_tenor("7–14 days") == (7, 14)
    assert parse_tenor("211d–<1y") == (211, 364)
    assert parse_tenor("1–<2 years") == (365, 729)
    assert parse_days_arg("1y") == 365 and parse_days_arg("6m") == 180


def test_amount_parsing_slab_edges():
    assert parse_amount("₹3Cr–<₹10Cr") == (3.0, 10.0)  # [3,10)
    lo, hi = parse_amount(">₹3.50–4Cr")  # (3.5,4]
    assert lo > 3.5 and hi > 4.0 and lo < 3.51
    assert parse_amount("₹3Cr to ₹10Cr")[0] == 3.0


def test_bad_labels_rejected():
    for bad in ("Home loan", "Notice", ""):
        with pytest.raises(ValueError):
            parse_tenor(bad)


def raw(rows):
    return pd.DataFrame(rows)


GOOD = [["Tenor", "<₹3Cr", "₹3Cr–<₹10Cr"], ["7–14 days", "0.25%", "3.75%"], ["15–30 days", "0.5%", "4.75%"], ["31–90 days", "0.75%", "6%"]]


def test_layout_suggest_and_apply():
    t = raw(GOOD)
    spec = suggest_layout(t)
    assert spec and spec["orientation"] == "tenor_rows" and spec["value_cols"] == [1, 2]
    tidy = apply_layout(t, LayoutSpec.from_dict({k: v for k, v in spec.items() if not k.startswith("_")}))
    assert len(tidy) == 6 and tidy.rate.max() == 4.75 + 1.25 or tidy.rate.max() == 6.0


def test_layout_transposed_and_decoy():
    transposed = raw([["Amount", "7–14d", "15–30d", "31–45d"], ["₹3–5Cr", 4.75, 5, 5], [">₹5–10Cr", 4.75, 5, 5]])
    s = suggest_layout(transposed)
    assert s and s["orientation"] == "amount_rows"
    assert suggest_layout(raw([["Loan", "Rate"], ["Home", "8.5%"], ["Car", "8.9%"]])) is None


def test_wrong_layout_raises_clear_error():
    with pytest.raises(LayoutError):
        apply_layout(raw(GOOD), LayoutSpec.from_dict({"table_index": 0, "value_cols": [9]}))


def meta(i="x"):
    return dict(id=i, bank="B", product="p", status="current", effective="2026-10-21")


def canon(t=GOOD, i="x"):
    spec = suggest_layout(raw(t))
    tidy = apply_layout(raw(t), LayoutSpec.from_dict({k: v for k, v in spec.items() if not k.startswith("_")}))
    return to_canonical(tidy, meta(i))


def test_canonical_and_validation():
    df = canon()
    assert set(df.columns) >= {"series", "amt_lo", "d_lo", "rate"} and df.series.iloc[0] == "B p"
    ok = validate_source(df, {"min_rows": 4})
    assert not ok["errors"]
    assert validate_source(df, {"min_rows": 50})["errors"]
    bad = df.copy()
    bad.loc[0, "rate"] = 80
    assert validate_source(bad)["errors"]


def test_big_move_and_row_drift_flagged():
    prev = canon()
    cur = prev.copy()
    cur.loc[0, "rate"] += 2
    assert validate_source(cur, {"min_rows": 1}, prev)["warnings"]
    assert validate_source(cur.head(2), {"min_rows": 1}, prev)["errors"]  # >35% rows lost


def test_diff_runs():
    prev = canon()
    cur = prev.copy()
    cur.loc[0, "rate"] += 0.5
    d = diff_runs(cur, prev)
    assert len(d) == 1 and d.iloc[0].change_pp == 0.5


def test_bank_config_is_one_file_and_every_enabled_source_has_a_scraper():
    from src.config import settings as S
    from src.scrapers.adapter import available_scrapers
    from src.tools.sources import load_banks, load_sources

    live = load_sources(S.BANKS_FILE, include_disabled=True)
    ids = [s.id for s in live]
    assert len(ids) == len(set(ids)) and len({b["id"] for b in load_banks()}) == len(load_banks())
    on = [s for s in live if s.enabled]
    assert {"Sberbank", "HDFC", "ICICI", "SBI", "IDFC FIRST", "RBL"} <= {s.bank for s in on}  # the banks shared by the business are on
    assert all(s.url.startswith("https://") for s in on)
    assert all(s.scraper in available_scrapers() for s in on)  # every enabled source uses a proven scraper
    assert {"rbl_callable", "rbl_noncallable", "idfc_callable", "idfc_noncallable"} <= {s.id for s in on}
    assert not any(s.enabled for s in live if s.bank == "PNB Housing Finance")  # separate institution stays off


def test_dotenv_inline_comments_are_ignored(tmp_path, monkeypatch):
    import os

    from src.config import settings as S

    f = tmp_path / ".env"
    f.write_text('T_MODE=local     # local = snapshots | live\nT_QUOTED="a # b"  # c\nT_URL=https://h/v1#frag\n')
    for k in ("T_MODE", "T_QUOTED", "T_URL"):
        monkeypatch.delenv(k, raising=False)
    S._load_dotenv(f)
    assert (os.environ["T_MODE"], os.environ["T_QUOTED"], os.environ["T_URL"]) == ("local", "a # b", "https://h/v1#frag")
    for k in ("T_MODE", "T_QUOTED", "T_URL"):
        os.environ.pop(k, None)


def test_gigachat_client_uses_mutual_tls_and_parses_the_answer(monkeypatch, tmp_path):
    from src.llm import client as C

    files = [tmp_path / n for n in ("c.crt", "c.key", "chain.pem")]
    for f in files:
        f.write_text("x")
    llm = C.GigaChatClient(base_url="https://giga.example/v1", cert=str(files[0]), key=str(files[1]), chain=str(files[2]), retries=1)
    assert llm.problems() == []
    seen = {}

    class R:
        status_code = 200

        def json(self):
            return {"choices": [{"message": {"content": "hello"}}]}

    def fake_post(url, json=None, headers=None, cert=None, verify=None, timeout=None):
        seen.update(url=url, cert=cert, verify=verify, model=json["model"])
        return R()

    monkeypatch.setattr(C.requests, "post", fake_post)
    assert llm.chat([{"role": "user", "content": "hi"}]) == "hello"
    assert seen["url"] == "https://giga.example/v1/chat/completions" and seen["cert"] == (str(files[0]), str(files[1]))
    assert seen["verify"] == str(files[2])  # TLS verification uses the bank chain, never False


def test_gigachat_errors_are_clear_and_not_retried_forever(monkeypatch, tmp_path):
    from src.llm import client as C

    assert C.GigaChatClient(base_url="", cert="nope", key="nope", chain="nope").problems()  # missing config listed, no crash
    for n in ("a", "b", "c"):
        (tmp_path / n).write_text("x")
    llm = C.GigaChatClient(base_url="https://g/v1", cert=str(tmp_path / "a"), key=str(tmp_path / "b"), chain=str(tmp_path / "c"), retries=3)
    calls = []

    class R:
        status_code = 401
        text = "unauthorized"

    monkeypatch.setattr(C.requests, "post", lambda *a, **k: calls.append(1) or R())
    with pytest.raises(C.LLMError, match="HTTP 401"):
        llm.chat([{"role": "user", "content": "hi"}])
    assert len(calls) == 1  # a 401 is not retried


def test_factory_offers_only_gigachat_or_offline_rules(monkeypatch):
    from src.llm import factory

    monkeypatch.setattr(factory.GigaChatClient, "problems", lambda self: ["no certificate"])
    assert factory.get_llm("auto").is_offline and factory.get_llm("offline").is_offline
    assert factory.get_llm("gigachat").name == "GigaChat"
    monkeypatch.setattr(factory.GigaChatClient, "problems", lambda self: [])
    assert factory.llm_status(factory.get_llm("auto")) == "GigaChat"
    for other in ("openai", "claude", "groq", "openrouter", "ollama"):
        with pytest.raises(ValueError):
            factory.get_llm(other)
