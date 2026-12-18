"""Phase 1 safety fixes: GigaChat-only mode, crash recovery + rollback, access keys / approver identity, stricter number check, dates."""

import os

import pytest

from src.agent.guardrails import unverified_numbers
from src.datastore.files import PromotionError
from src.llm import factory
from src.llm.offline import OfflineLLM
from src.service import FDService
from src.tools.acquire import detect_effective_date, effective_dates

# ---------- numbers ----------
EV = ["Sberbank 90d 10Cr rate 7.25", "HDFC 90d 10Cr rate 6.50"]


def test_rate_given_to_the_wrong_bank_is_flagged():
    assert unverified_numbers("Sberbank pays 6.50% for 90 days.", EV) == [6.5]
    assert unverified_numbers("Sberbank pays 7.25% for 90 days.", EV) == []


def test_small_integers_must_read_as_counts():
    assert unverified_numbers("Sberbank ranks 3 of 5; top 3 banks; 1 year; at 10 Cr.", EV) == []
    assert unverified_numbers("Sberbank is 5 better.", EV) == [5.0]


# ---------- dates ----------
def test_effective_date_is_latest_not_first_and_ignores_expiry_and_future():
    t = "Rates effective 02-Nov-2026. Earlier circular w.e.f. 10/01/2025. Offer valid till 31-Dec-2026. Revised w.e.f. 01.01.2030"
    assert detect_effective_date(t) == "2026-11-02"
    assert effective_dates(t) == ["2025-01-10", "2026-11-02"]


# ---------- LLM policy ----------
def test_no_third_party_model_can_be_selected(monkeypatch):
    monkeypatch.setattr(factory.GigaChatClient, "problems", lambda self: ["no certificate"])
    assert factory.get_llm("auto").is_offline  # GigaChat unavailable -> offline rules, never another provider
    with pytest.raises(ValueError):
        factory.get_llm("openrouter")


# ---------- dataset files ----------
def _promote(files, store, browser, rid):
    from tests.test_files import run

    run(store, browser, files, rid)
    FDService(store, OfflineLLM(), files).approve(rid)


def test_crash_between_the_two_renames_is_recovered(store, browser, fixture_site, files):
    _promote(files, store, browser, "r1")
    os.replace(files.current, files._old())  # simulate: process died after step 1 of the swap
    assert not files.current.exists()
    assert files.manifest()["run_id"] == "r1"  # reader recovers the live data instead of seeing nothing
    assert files.current.exists()


def test_previous_dataset_is_kept_and_rollback_works(store, browser, fixture_site, files):
    _promote(files, store, browser, "r1")
    from tests.test_files import run

    assert run(store, browser, files, "r2").status == "published"
    assert files.manifest()["run_id"] == "r2" and files.previous.exists()
    files.rollback()
    assert files.manifest()["run_id"] == "r1"
    files.rollback()  # and forward again
    assert files.manifest()["run_id"] == "r2"


def test_rollback_without_previous_fails(files):
    with pytest.raises(PromotionError):
        files.rollback()


# ---------- access keys ----------
def test_planner_repairs_raw_newlines_and_trailing_commas():
    from src.agent.planner import parse_action

    a = parse_action('```json\n{"thought": "line one\nline two", "action": "compare", "args": {"amount_cr": 10,},}\n```')
    assert a.name == "compare" and a.args == {"amount_cr": 10} and "line two" in a.thought
