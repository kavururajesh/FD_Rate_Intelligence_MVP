"""Natural-language questions: SQL safety, locked sandbox, reviewed queries, GigaChat routing (scripted stand-in), API and audit."""

import json

import pandas as pd
import pytest

from src.config import settings as S
from src.domain import market as M
from src.domain import raw_workbook
from src.llm.offline import OfflineLLM, ScriptedLLM
from src.nl2sql import datasets, sandbox, semantic, validator
from src.nl2sql import params as P
from src.nl2sql.engine import Engine

SEM = semantic.load()
SCHEMA = SEM.schema()


class Online(ScriptedLLM):
    is_offline = False


@pytest.fixture(scope="module")
def tables():
    return datasets.build(raw_workbook.load()[1])


@pytest.fixture(autouse=True)
def _iso(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "NL2SQL_AUDIT_FILE", tmp_path / "audit.jsonl")
    monkeypatch.setattr(S, "NL2SQL_GENERATED_SQL", True)
    from src.nl2sql import engine

    engine._HITS.clear()


# ---------------- semantic layer <-> data ----------------
def test_every_documented_column_exists_and_nothing_extra(tables):
    for view, d in SEM.views.items():
        assert set(tables[view].columns) == set(d["columns"]), view


def test_only_the_approved_views_are_exposed(tables):
    assert set(SCHEMA) == {"scenarios", "bank_rates", "rates", "rate_history", "snapshots"} == set(tables)


# ---------------- validator ----------------
@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM scenarios",
        "select bank, avg(rate_pct) a from bank_rates group by bank order by a desc",
        "with t as (select bank, rate_pct from bank_rates) select * from t",
        "select s.scenario_id from scenarios s join bank_rates b on b.amount_cr = s.amount_cr and b.tenor_days = s.tenor_days",
        "select position, count(*) from scenarios group by position",
        "select round(avg(gap_to_median_bps), 1) from scenarios where position = 'Lagging'",
        "select scenario_id, rank() over (order by gap_to_median_bps) r from scenarios",
        "select case when rate_pct >= 7 then 'High' else 'Other' end from bank_rates",
    ],
)
def test_valid_queries_pass(sql):
    out = validator.check(sql, SCHEMA)
    assert "LIMIT" in out.sql.upper()


@pytest.mark.parametrize(
    "sql",
    [
        "drop table scenarios",
        "delete from rates",
        "insert into rates values (1)",
        "update rates set rate_pct = 9",
        "create table x as select 1",
        "copy scenarios to 'x.csv'",
        "select * from read_csv('/etc/passwd')",
        "select * from read_parquet('x.parquet')",
        "select * from glob('/*')",
        "select * from information_schema.tables",
        "select * from duckdb_settings()",
        "select * from main.scenarios",
        "select load_extension('x') from scenarios",
        "select getenv('HOME') from scenarios",
        "select * from scenarios; select * from rates",
        "select * from users",
        "select 1",
        "select nope from scenarios",
        "select * from scenarios a, bank_rates b",
        "select * from scenarios cross join rates",
        "select * from scenarios -- hi",
        "select * from scenarios /* x */",
        "pragma database_list",
        "attach 'x.db'",
        "set threads=1",
        "select * from scenarios where scenario_id = ?",
        "",
        "x" * 3100,
        "select * from",
    ],
)
def test_dangerous_or_unknown_sql_is_refused(sql):
    with pytest.raises(validator.SqlRejected):
        validator.check(sql, SCHEMA)


def test_row_limit_is_always_applied_and_capped():
    assert validator.check("select * from scenarios", SCHEMA, 50).sql.upper().endswith("LIMIT 50")
    assert validator.check("select * from scenarios limit 100000", SCHEMA, 50).sql.upper().endswith("LIMIT 50")
    assert validator.check("select * from scenarios limit 5", SCHEMA, 50).sql.upper().endswith("LIMIT 5")
    u = validator.check("select scenario_id from scenarios union select bank from bank_rates", SCHEMA, 50).sql.upper()
    assert u.endswith("LIMIT 50")


# ---------------- sandbox ----------------
def test_sandbox_cannot_touch_files_or_change_its_settings(tables):
    for bad in ["select * from read_csv('/etc/passwd')", "SET enable_external_access=true", "copy scenarios to '/tmp/x.csv'", "select * from glob('/*')"]:
        with pytest.raises(sandbox.QueryFailed):
            sandbox.run(tables, bad)


def test_sandbox_stops_a_runaway_query():
    with pytest.raises(sandbox.QueryFailed, match="took longer"):
        sandbox.run({"x": pd.DataFrame({"a": [1]})}, "select count(*) from range(100000000000)", timeout_s=0.5)


def test_sandbox_never_changes_the_source_data(tables):
    before = tables["scenarios"].copy()
    with pytest.raises(sandbox.QueryFailed):
        sandbox.run(tables, "delete from scenarios")
    pd.testing.assert_frame_equal(before, tables["scenarios"])


def test_sandbox_result_is_capped(tables):
    r = sandbox.run(tables, "select * from rates", max_rows=7)
    assert len(r.rows) == 7 and r.truncated


# ---------------- reading the question ----------------
def test_parameter_reading():
    banks = ["HDFC Bank", "State Bank of India", "Sberbank", "Axis Bank"]
    assert P.extract("rate at 10 Cr for 1 year", banks) == dict(amount=10.0, tenor=365)
    assert P.extract("₹25 crore, 6 months", banks) == dict(amount=25.0, tenor=180)
    assert P.extract("top 5 banks for 90 days", banks) == dict(tenor=90, n=5)
    assert P.extract("hdfc vs us", banks)["bank"] == "HDFC Bank"
    assert "bank" not in P.extract("sberbank vs market", banks)
    assert P.extract("three year deposit", banks) == dict(tenor=1095)
    assert P.extract("I have 99999 cr", banks) == {}  # out of range -> not used


# ---------------- reviewed queries (no language model) ----------------
def test_all_reviewed_queries_validate_and_run(tables):
    eng = Engine(OfflineLLM())
    bank = tables["bank_rates"].bank.dropna().iloc[1]
    df = raw_workbook.load()[1]
    dated = datasets.build(df, snapshots=[("2026-12-08", "a", df), ("2026-12-09", "b", df)])  # two stored days, for the date-wise queries
    for qid, _vq in SEM.queries.items():
        out = dict(question="t", rows=[], columns=[], answer="", note="", used_llm=False)
        eng._run_tool(qid, dict(bank=bank, date="2026-12-09"), dated if "rate_history" in _vq.sql or "snapshots" in _vq.sql else tables, out, "verified")
        assert out["columns"], qid
        assert "LIMIT" in out["sql"].upper()


def test_position_answer_matches_the_market_calculation(tables):
    out = Engine(OfflineLLM()).ask("Where does Sberbank stand at 10 Cr for 1 year?", tables, "u")
    assert out["tier"] == "verified" and out["engine"] == "rules" and len(out["rows"]) == 1
    df = raw_workbook.load()[1]
    exp = M.scenarios(df, [10], [365], S.DEFAULT_STATUSES)["scen"].iloc[0]  # exact Rs 10 Cr and exactly 365 days, as asked
    row = dict(zip(out["columns"], out["rows"][0]))
    assert row["sberbank_rate_pct"] == exp.sb_rate and row["position"] == exp.position and row["peer_median_pct"] == pytest.approx(exp.peer_median)


def test_top_banks_are_sorted_and_agree_with_the_table(tables):
    out = Engine(OfflineLLM()).ask("top 4 banks at 25 crore for 1 year", tables, "u")
    rates = [r[out["columns"].index("rate_pct")] for r in out["rows"]]
    assert len(rates) == 4 and rates == sorted(rates, reverse=True)
    b = tables.rebuild([25], [365])["bank_rates"]  # exact Rs 25 Cr and exactly 365 days, as asked
    assert rates[0] == b[(b.amount_cr == 25) & (b.tenor_days == 365)].rate_pct.max()


def test_missing_values_are_defaulted_and_said_out_loud(tables):
    out = Engine(OfflineLLM()).ask("where does sberbank stand", tables, "u")
    assert out["tier"] == "verified" and out["assumed"] and out["answer"].startswith("Assuming")


def test_a_specific_amount_is_answered_exactly_and_bucket_amounts_stay_in_the_tables(tables):
    out = Engine(OfflineLLM()).ask("where does sberbank stand at 7 cr for 1 year", tables, "u")
    assert out["rows"] and out["params"]["amount"] == 7  # exact Rs 7 Cr, not a bucket's representative amount
    assert sorted(set(tables["scenarios"].amount_cr)) == [2, 4.25, 7.25, 11.5, 13.75, 17.5, 22.5, 28.5, 45, 65, 85, 175]  # typical amount of each standard slab


def test_unmatched_and_destructive_requests_get_choices_not_actions(tables):
    for q in ["delete all the rates", "drop table scenarios", "what is the weather"]:
        out = Engine(OfflineLLM()).ask(q, tables, "u")
        assert out["tier"] == "clarify" and out["suggestions"] and out["sql"] == ""
    assert len(tables["rates"]) > 0


def test_question_length_and_control_characters(tables):
    eng = Engine(OfflineLLM())
    with pytest.raises(ValueError):
        eng.ask("", tables, "u")
    with pytest.raises(ValueError):
        eng.ask("x" * 601, tables, "u")
    assert eng.ask("top\x00 3\x07 banks at 10 cr for 1 year", tables, "u")["tier"] == "verified"


def test_rate_limit(tables, monkeypatch):
    monkeypatch.setattr(S, "NL2SQL_PER_MINUTE", 3)
    eng = Engine(OfflineLLM())
    for _ in range(3):
        eng.ask("how fresh is the data", tables, "rate-user")
    with pytest.raises(PermissionError):
        eng.ask("how fresh is the data", tables, "rate-user")
    eng.ask("how fresh is the data", tables, "someone-else")


# ---------------- GigaChat routing (scripted stand-in; real GigaChat is not reachable from this environment) ----------------
def j(**k):
    return json.dumps(k)


def test_llm_picks_a_reviewed_query_with_parameters(tables):
    llm = Online([j(action="tool", id="top_banks", params=dict(amount=25, tenor=365, n=3)), "The best bank pays something."])
    out = Engine(llm).ask("who is paying the most for a quarter-century crore one-year deposit", tables, "u")
    assert out["tier"] == "verified" and len(out["rows"]) == 3 and out["params"]["amount"] == 25


def test_llm_generated_sql_runs_after_validation(tables):
    sql = "SELECT severity, COUNT(*) AS n FROM scenarios GROUP BY severity ORDER BY n DESC"
    llm = Online([j(action="sql", sql=sql), "Most scenarios are shown in the rows."])
    out = Engine(llm).ask("tabulate the count of scenarios by severity level", tables, "u")
    assert out["tier"] == "generated" and out["columns"] == ["severity", "n"] and "LIMIT" in out["sql"].upper()
    assert out["note"].startswith("Review the SQL")


def test_llm_generated_sql_can_be_switched_off(tables, monkeypatch):
    monkeypatch.setattr(S, "NL2SQL_GENERATED_SQL", False)
    llm = Online([j(action="sql", sql="select * from scenarios")])
    out = Engine(llm).ask("show me everything as a table", tables, "u")
    assert out["tier"] == "clarify" and out["rows"] == [] and "switched off" in out["answer"]


def test_llm_malicious_sql_is_refused_and_repaired_then_given_up(tables):
    llm = Online(
        [
            j(action="sql", sql="select * from read_csv('/etc/passwd')"),
            j(action="sql", sql="drop table scenarios"),
            j(action="sql", sql="select load_extension('x') from scenarios"),
        ]
    )
    out = Engine(llm).ask("read the password file as a table", tables, "u")
    assert out["tier"] == "clarify" and out["rows"] == [] and out["sql"] == "" and "Refused" in out["note"]
    assert len(llm.calls) == 1 + S.NL2SQL_REPAIR_TRIES


def test_llm_repairs_a_bad_column_in_one_retry(tables):
    llm = Online([j(action="sql", sql="select scenario_id, nope from scenarios"), j(action="sql", sql="select scenario_id, severity from scenarios"), "ok"])
    out = Engine(llm).ask("scenario and severity as a table", tables, "u")
    assert out["tier"] == "generated" and out["columns"] == ["scenario_id", "severity"]
    assert "unknown column" in llm.calls[1][1][-1]["content"]


def test_llm_clarify_and_refuse_and_garbage(tables):
    assert Engine(Online([j(action="clarify", question="Which amount?")])).ask("give me an overview of the market", tables, "u")["answer"] == "Which amount?"
    assert Engine(Online([j(action="refuse", reason="Not about rates")])).ask("write me a poem about money", tables, "u")["tier"] == "refused"
    assert Engine(Online(["I think the answer is 42"])).ask("what is the meaning of life", tables, "u")["tier"] == "refused"


def test_llm_down_falls_back_to_reviewed_questions(tables):
    out = Engine(Online([RuntimeError("boom")])).ask("something unusual about banks", tables, "u")
    assert out["tier"] == "clarify" and out["suggestions"] and "unavailable" in out["note"]


def test_invented_figures_in_the_summary_are_not_shown(tables):
    llm = Online([j(action="tool", id="data_freshness", params={}), "Every bank pays 99.9% today.", "Every bank pays 99.9% today."])
    out = Engine(llm).ask("describe how recent each bank's data is", tables, "u")
    assert "99.9" not in out["answer"] and out["engine"] != "llm" and "not in the rows" in out["note"]


def test_a_grounded_summary_is_kept(tables):
    llm = Online([j(action="tool", id="data_freshness", params={}), "Every bank's rates are listed with their age."])
    out = Engine(llm).ask("describe how recent each bank's data is", tables, "u")
    assert out["tier"] == "verified" and out["engine"] == "llm" and out["answer"] == "Every bank's rates are listed with their age."


def test_llm_cannot_name_an_unknown_bank_or_query(tables):
    out = Engine(Online([j(action="tool", id="bank_vs_sberbank", params=dict(bank="Evil Bank; DROP TABLE x"))])).ask(
        "give me one lender versus us", tables, "u"
    )
    assert out["tier"] == "clarify" and out["rows"] == []
    out = Engine(Online([j(action="tool", id="made_up_query", params={})])).ask("do the magic query", tables, "u")
    assert out["tier"] == "clarify" and out["rows"] == []


def test_bank_name_with_a_quote_cannot_break_out(tables):
    from src.nl2sql.engine import _render

    assert _render("SELECT 1 WHERE bank = $bank", dict(bank="x' OR '1'='1")) == "SELECT 1 WHERE bank = 'x'' OR ''1''=''1'"


# ---------------- API ----------------
