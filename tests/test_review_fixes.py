"""Regression tests for the code-review fixes: evidence path traversal, per-user chat memory, no MAX on conflicting overlaps,
parallel workers whose browser cannot start, and the 'previous run' used for change comparison."""

import time

import pandas as pd
import pytest

from src.agent.collector import CollectResult
from src.agent.parallel import ParallelCollector
from src.agent.state import Trace
from src.domain import analytics as A
from src.llm.offline import OfflineLLM
from src.service import FDService
from src.tools.sources import SourceConfig

SBER = "Sberbank corporate"


# ---------------------------------------------------------------- evidence path traversal
@pytest.mark.parametrize("name", ["..\\..\\..\\secret.env", "../secret.env", "..", "C:secret.env", "a\\b.png", ".hidden"])
def test_find_evidence_refuses_names_that_leave_the_folder(files, tmp_path, name):
    (tmp_path / "secret.env").write_text("SECRET=1")
    (files.staging_dir("r1") / "evidence").mkdir(parents=True)
    assert files.find_evidence("r1", name) is None


@pytest.mark.parametrize("run_id", ["..", "..\\..", "a/b", ""])
def test_find_evidence_refuses_bad_run_ids(files, run_id):
    assert files.find_evidence(run_id, "x.png") is None


def test_find_evidence_still_finds_real_files(files):
    d = files.staging_dir("20261113-101500") / "evidence"
    d.mkdir(parents=True)
    (d / "sber_corp.png").write_bytes(b"png")
    assert files.find_evidence("20261113-101500", "sber_corp.png").name == "sber_corp.png"


# ---------------------------------------------------------------- chat memory per person
# ---------------------------------------------------------------- no MAX on conflicting overlaps
def _rates(rows):
    cols = ["source_id", "bank", "product", "series", "status", "effective", "amt_label", "tenor_label", "amt_lo", "amt_hi", "d_lo", "d_hi", "rate"]
    return pd.DataFrame([dict(zip(cols, r)) for r in rows])


def test_conflicting_overlap_is_blocked_not_maxed():
    df = _rates(
        [
            ("s", "Sberbank", "corporate", SBER, "current", "2026-11-01", "1-5", "1-90", 1, 5, 1, 90, 7.0),
            ("p", "Peer", "callable", "Peer callable", "current", "2026-11-01", "1-5", "1-90", 1, 5, 1, 90, 7.5),
            ("p", "Peer", "callable", "Peer callable", "current", "2026-11-01", "1-5", "30-90", 1, 5, 30, 90, 8.0),  # disagrees
            ("q", "Other", "callable", "Other callable", "current", "2026-11-01", "1-5", "1-90", 1, 5, 1, 90, 6.5),
            ("q", "Other", "callable", "Other callable", "current", "2026-11-01", "1-5", "1-90", 1, 5, 1, 90, 6.5),  # identical duplicate: fine
        ]
    )
    here = A.rates_at(df, 3, 60)
    assert "Peer callable" not in set(here.name)  # neither 7.5 nor 8.0 is picked
    assert float(here.loc[here.name == "Other callable", "rate"].iloc[0]) == 6.5
    g = A.grid_long(df, [3], [60, 10])
    assert set(g[g.series == "Peer callable"].day) == {10}  # day 10 has only one record -> kept; day 60 conflicts -> blocked
    c = A.comparison(df, [3], [60])
    assert c.best_peer.iloc[0] == "Other callable" and c.best_rate.iloc[0] == 6.5


# ---------------------------------------------------------------- parallel workers that cannot start
def test_run_ends_quickly_when_no_browser_can_start(store):
    def broken_browser():
        raise RuntimeError("Edge is not installed")

    sources = [SourceConfig(id=f"s{i}", bank=f"B{i}", product="p", status="current", kind="html", url=f"https://h{i}.example/") for i in range(4)]
    pc = ParallelCollector(
        OfflineLLM(), store, Trace("t"), "unused", browser_factory=broken_browser, workers=3, total_deadline_s=60, agent_factory=lambda b: None
    )
    t0 = time.time()
    out = pc.collect(sources, "r1", None)
    assert time.time() - t0 < 10  # used to wait for the whole deadline
    assert all(not r.ok and "Edge is not installed" in r.errors[0] for r in out.values()) and len(out) == 4


def test_late_worker_cannot_change_results_after_the_deadline(store):
    class Slow:
        def collect(self, source, run_id, prev=None):
            time.sleep(1.5)
            return CollectResult(source.id, True, "spec_yaml")

    sources = [
        SourceConfig(id="s0", bank="B", product="p", status="current", kind="html", url="https://a.example/"),
        SourceConfig(id="s1", bank="C", product="p", status="current", kind="html", url="https://b.example/"),
    ]
    pc = ParallelCollector(
        OfflineLLM(), store, Trace("t"), "unused", browser_factory=lambda: None, workers=2, total_deadline_s=0.3, agent_factory=lambda b: Slow(), retries=0
    )
    out = pc.collect(sources, "r1", None)
    assert all(not r.ok for r in out.values())
    time.sleep(1.6)  # the slow workers finish now ...
    assert all(not r.ok for r in out.values())  # ... but the returned results stay as reported


# ---------------------------------------------------------------- job table does not grow forever
# ---------------------------------------------------------------- previous run for an older published run
def test_previous_of_an_older_run_is_the_run_before_it(store, files):
    df = _rates([("s", "Sberbank", "corporate", SBER, "current", "2026-11-01", "1-5", "1-90", 1, 5, 1, 90, 7.0)])
    for i, rid in enumerate(["20261101-000000", "20261102-000000", "20261103-000000"]):
        store.save_run(rid, "published", "live", df.assign(rate=7.0 + i), [])
        time.sleep(1.05)  # 'created' has one-second resolution
    svc = FDService(store, OfflineLLM(), files)
    _, cur, prev = svc.data("20261102-000000")
    assert float(cur.rate.iloc[0]) == 8.0 and float(prev.rate.iloc[0]) == 7.0  # used to be compared with the NEWER run (9.0)
    _, _, prev_first = svc.data("20261101-000000")
    assert prev_first is None
