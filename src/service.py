"""FDService: the one façade used by the UI, the API and the CLI. Wires store + LLM + agents together."""

import threading
from collections import OrderedDict
from collections.abc import Callable

from src.agent.analyst import AnalystAgent, Answer, commentary
from src.agent.memory import ConversationMemory
from src.agent.state import Trace, TraceEvent
from src.agent.supervisor import RunContext, Supervisor
from src.config import settings as S
from src.config.logging_config import get_logger
from src.datastore.files import DatasetFiles, PromotionError
from src.datastore.publisher import Publisher
from src.llm.factory import get_llm, llm_status
from src.memory.store import Store
from src.tools.browser import BrowserManager
from src.tools.sources import load_sources
from src.utils.helpers import new_run_id

log = get_logger(__name__)
_refresh_lock = threading.Lock()


class FDService:
    def __init__(self, store: Store = None, llm=None, files: DatasetFiles = None):
        self.store = store or Store()
        self.llm = llm or get_llm()
        self.files = files or DatasetFiles()
        self.publisher = Publisher(self.store, self.files)
        self.memory = ConversationMemory()  # single-user callers (CLI)
        self._memories: OrderedDict[str, ConversationMemory] = OrderedDict()  # web: one conversation per signed-in person
        self._mem_lock = threading.Lock()

    MAX_CONVERSATIONS = 200

    def memory_for(self, user: str | None) -> ConversationMemory:
        """The conversation of one person. Never shared: one user's questions and answers must not reach another user's prompt."""
        if not user:
            return self.memory
        with self._mem_lock:
            mem = self._memories.pop(user, None) or ConversationMemory()
            self._memories[user] = mem  # most recently used last
            while len(self._memories) > self.MAX_CONVERSATIONS:
                self._memories.popitem(last=False)
            return mem

    # ---------- info ----------
    @property
    def llm_label(self):
        return llm_status(self.llm)

    def sources(self):
        if S.SOURCE_MODE == "local":
            from src.localsite import fixture_server

            fixture_server.start()
        return load_sources()

    # ---------- refresh (data agents) ----------
    def refresh(self, callback: Callable[[TraceEvent], None] | None = None, only: list = None) -> RunContext:
        if not _refresh_lock.acquire(blocking=False):
            raise RuntimeError("a refresh is already running")
        browser = BrowserManager()
        run_id = new_run_id()
        try:
            sources = self.sources()
            if only:
                sources = [s for s in sources if s.id in only]
            trace = Trace(run_id, self.store, callback)
            return Supervisor(self.llm, self.store, browser, trace, self.files).run(run_id, sources, S.SOURCE_MODE)
        finally:
            browser.close()
            _refresh_lock.release()

    def approve(self, run_id, by="reviewer"):
        run = self.store.get_run(run_id)
        if not run or run["status"] not in ("pending_review",):
            raise ValueError(f"run {run_id} cannot be approved (status: {run['status'] if run else 'not found'})")
        try:
            self.publisher.publish(run_id, by)
        except PromotionError as e:
            raise ValueError(str(e)) from e

    def refresh_report(self) -> dict:
        """What did not work in the newest refresh, for the notice on Overview: every bank table that could not be read, a refresh
        that was stopped or is waiting, and a day without any refresh. problems == [] means everything worked."""
        from datetime import date

        runs = self.store.list_runs(1)
        if not len(runs):
            return dict(run_id=None, at="", status="none", problems=["No refresh has run yet - rates appear after the first scheduled refresh."])
        run = self.store.get_run(runs.run_id.iloc[0]) or {}
        try:  # what the run really holds for each source (carried = 'stale', business-confirmed = any other status)
            held = self.store.load_rates(run["run_id"]).groupby("source_id").status.agg(set).to_dict() if run.get("run_id") else {}
        except Exception:
            held = {}
        listed = load_sources(include_disabled=True)
        names = {s.id: f"{s.bank} {s.product}" for s in listed}
        order = {s.id: i for i, s in enumerate(listed)}  # the bank list's order, so the notice reads the same every time
        problems = []
        if run.get("status") == "blocked":
            why = (run.get("reasons") or ["a data check failed"])[0]
            problems.append(f"The refresh was stopped ({why}). The previous rates are still shown; the next scheduled refresh tries again.")
        elif run.get("status") == "pending_review":
            problems.append("The refresh is waiting for approval (AUTO_PUBLISH_FLAGGED is off). The previous rates are still shown.")
        for r in sorted(run.get("sources") or [], key=lambda x: (order.get(x["source_id"], len(order)), x["source_id"])):
            if r.get("ok"):
                continue
            err = ((r.get("detail") or {}).get("errors") or [""])[0]
            err = err.split(": ", 1)[-1][:160] if err else ""
            st = held.get(r["source_id"]) or set()
            kept = ("no rates are shown for it" if not st else "its last verified rates are shown, marked as older" if st <= {"stale"}
                    else "the rates a person confirmed against the official page are shown")
            problems.append(f"{names.get(r['source_id'], r['source_id'])}: could not be read - {kept}." + (f" Reason: {err}" if err else ""))
        day = str(run.get("created") or "")[:10]
        if day and day < date.today().isoformat():
            problems.append(f"No refresh has run today (last refresh: {day}). Check the daily schedule on the server.")
        return dict(run_id=run.get("run_id"), at=run.get("created", ""), status=run.get("status", ""), problems=problems)

    def import_history(self, other_db) -> list[str]:
        """Adds missing stored days from another copy of the database; the live data set follows when one of them is the newest day."""
        added = self.store.import_days(other_db)
        ids = self.store.published_ids()
        if added and ids[0] in {d["run_id"] for d in added}:
            self.files.stage(ids[0], self.store.load_rates(ids[0]), dict(mode="live", imported_from=str(other_db)))
            self.files.promote(ids[0])
        return [d["date"] for d in added]

    def reject(self, run_id, by="reviewer"):
        run = self.store.get_run(run_id)
        if not run or run["status"] in ("published",):
            raise ValueError(f"run {run_id} cannot be rejected")
        self.store.set_status(run_id, "rejected", by)
        import shutil

        shutil.rmtree(self.files.staging_dir(run_id), ignore_errors=True)

    # ---------- analyst ----------
    def raw_data(self):
        """(manifest, rates) of the RAW dataset = the shared reference workbook converted to our standard table.
        A source switched off in config/banks.yaml is left out here too, so a bank that is off appears on no screen."""
        from src.domain import raw_workbook
        from src.tools.sources import load_sources

        man, df = raw_workbook.load()
        off = {s.id for s in load_sources(include_disabled=True) if not s.enabled}
        if df is None or not off or not df.source_id.isin(off).any():
            return man, df
        df = df[~df.source_id.isin(off)].reset_index(drop=True)
        man = dict(man, rows=int(len(df)), banks=int(df.source_id.nunique()), sources=[x for x in man.get("sources", []) if x.get("id") not in off])
        return man, df

    def manifest(self, mode="live"):
        return (self.raw_data()[0] if mode == "raw" else self.files.manifest()) or {}

    def resolve_date(self, requested: str | None = None) -> dict:
        """Which validated daily snapshot answers `requested` (YYYY-MM-DD; None = today).
        * a day that has a snapshot -> exactly that snapshot;
        * today with no snapshot yet -> the last verified dataset, with its REAL date and a freshness warning;
        * any other day without a snapshot -> LookupError (history is never generated or estimated)."""
        from datetime import date as _d

        today = _d.today().isoformat()
        want = requested or today
        try:
            _d.fromisoformat(want)
        except ValueError:
            raise ValueError("date must look like 2026-12-03") from None
        if want > today:
            raise LookupError(f"{want} is in the future - no rates exist for it")
        days = self.store.snapshot_days()
        info = dict(requested=want, today=today, dates=[d["date"] for d in days])
        hit = next((d for d in days if d["date"] == want), None)
        if hit:
            return dict(
                info,
                run_id=hit["run_id"],
                data_date=want,
                exact=True,
                is_today=want == today,
                days_old=(_d.fromisoformat(today) - _d.fromisoformat(want)).days,
                warning="",
            )
        if want == today:  # nothing validated yet today: show the last verified dataset under ITS date
            rid, df = self.files.load_current()
            last = days[0] if days else None
            if last and (rid is None or rid == last["run_id"] or df is None):
                rid, dd = last["run_id"], last["date"]
            else:
                man = self.files.manifest() or {}
                dd = str(man.get("created", ""))[:10] or (last["date"] if last else "")
            if rid is None and last is None:
                raise LookupError("no validated rate snapshot exists yet")
            age = (_d.fromisoformat(today) - _d.fromisoformat(dd)).days if dd else None
            warn = (
                "Today's validated rates are not available yet. Showing the last verified dataset"
                + (f" from {dd}" + (f" ({age} day{'s' if age != 1 else ''} old)" if age else "") if dd else "")
                + "."
            )
            return dict(info, run_id=rid, data_date=dd, exact=False, is_today=False, days_old=age, warning=warn)
        raise LookupError(f"No validated rates were collected on {want}. Available dates: {', '.join(info['dates'][:10]) or 'none yet'}")

    def data(self, run_id=None, mode="live"):
        """(run_id, rates, previous rates) for one dataset: mode 'live' = data/current (latest successful refresh), 'raw' = converted workbook."""
        if mode == "raw":
            man, df = self.raw_data()
            return (man["run_id"], df, None) if df is not None else (None, None, None)
        ids = self.store.published_ids()
        if run_id:
            df = self.store.load_rates(run_id)
            if run_id in ids:  # a published run: compare with the one published just BEFORE it
                i = ids.index(run_id)
                prev = self.store.load_rates(ids[i + 1]) if i + 1 < len(ids) else None
            else:  # not published (e.g. waiting for review): compare with what is live now
                prev = self.store.load_rates(ids[0]) if ids else None
            return run_id, df, prev
        rid, df = self.files.load_current()
        if df is None:  # first start after a migration: fall back to the database copy
            rid, df = self.store.published(0)
        if df is None:
            return None, None, None
        prev = self.store.load_rates(ids[1]) if len(ids) > 1 and ids[0] == rid else None
        return rid, df, prev

    def ask(self, question: str, run_id=None, include_stale=False, mode="live", user: str | None = None) -> Answer:
        _, df, prev = self.data(run_id, mode)
        if df is None or df.empty:
            return Answer("No rates yet - they appear after the daily scheduled refresh.", grounded=False, status="no_data")
        return AnalystAgent(self.llm, df, prev, self.memory_for(user), history=lambda: self.store.history() if mode == "live" else []).ask(
            question, include_stale
        )

    def commentary(self, amount, run_id=None, mode="live") -> Answer:
        _, df, _ = self.data(run_id, mode)
        return commentary(self.llm, df, amount)
