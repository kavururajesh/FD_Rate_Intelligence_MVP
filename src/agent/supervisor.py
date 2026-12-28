"""Supervisor agent: runs the whole refresh. It orders the work (list -> collect each source -> finalize -> brief),
but the publish decision is made by code policy, and publishing always needs a human."""

from dataclasses import dataclass, field

import pandas as pd

from src.agent.collector import CollectorAgent, CollectResult
from src.agent.executor import ReActExecutor
from src.agent.guardrails import unverified_numbers
from src.agent.parallel import ParallelCollector
from src.agent.state import Trace
from src.config import settings as S
from src.datastore.files import DatasetFiles, PromotionError
from src.datastore.publisher import Publisher
from src.domain.schema import COLUMNS
from src.domain.validation import diff_runs, validate_dataset
from src.memory.store import Store
from src.prompts.system_prompts import get_system_prompt
from src.tools.registry import ToolRegistry
from src.tools.sources import SourceConfig
from src.utils.helpers import dumps


@dataclass
class RunContext:
    run_id: str
    sources: list[SourceConfig]
    prev: pd.DataFrame | None
    prev_id: str | None
    results: dict[str, CollectResult] = field(default_factory=dict)
    df: pd.DataFrame | None = None
    status: str = "running"
    reasons: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    brief: str = ""
    finished: bool = False
    carried: list[str] = field(default_factory=list)
    from_workbook: list[str] = field(default_factory=list)
    confirmed: dict = field(default_factory=dict)  # source id -> business confirmation (page not read, rates checked by a person)
    last_known: dict = field(default_factory=dict)  # source id -> run its carried-forward rates come from


def _default_browser_factory():
    from src.tools.browser import BrowserManager

    return BrowserManager()


class Supervisor:
    def __init__(self, llm, store: Store, browser, trace: Trace, files: DatasetFiles = None, workers: int = None, browser_factory=None):
        self.llm, self.store, self.browser, self.trace = llm, store, browser, trace
        self.workers, self.browser_factory = workers, browser_factory
        self.files = files or DatasetFiles()
        self.publisher = Publisher(store, self.files)
        self.collector = CollectorAgent(llm, store, browser, trace, self.files.staging)
        self.parallel = ParallelCollector(llm, store, trace, self.files.staging, browser_factory=browser_factory or _default_browser_factory, workers=workers)

    def collect_many(self, ctx: "RunContext", sources) -> dict:
        """Collect the given sources (in parallel when workers > 1) and store the results in ctx."""
        todo = [s for s in sources if s.id not in ctx.results]
        got = self.parallel.collect(todo, ctx.run_id, ctx.prev, browser=self.browser)
        ctx.results.update(got)
        return got

    # ---------------- tools ----------------
    def _tools(self, ctx: RunContext) -> ToolRegistry:
        reg = ToolRegistry()
        by_id = {s.id: s for s in ctx.sources}

        def list_sources():
            return [dict(id=s.id, bank=s.bank, product=s.product, status=s.status, kind=s.kind, done=s.id in ctx.results) for s in ctx.sources]

        def collect_source(source_id):
            if source_id not in by_id:
                raise ValueError(f"unknown source id '{source_id}'. Valid: {list(by_id)}")
            if source_id in ctx.results:
                return f"{source_id} was already collected ({'ok' if ctx.results[source_id].ok else 'failed'})"
            r = self.collector.collect(by_id[source_id], ctx.run_id, ctx.prev)
            ctx.results[source_id] = r
            return dict(source_id=source_id, ok=r.ok, method=r.method, rows=0 if r.df is None else len(r.df), errors=r.errors[:2], warnings=r.warnings[:3])

        def collect_all_sources():
            got = self.collect_many(ctx, ctx.sources)
            return dict(
                collected=len(got),
                ok=sum(r.ok for r in got.values()),
                failed=[dict(source_id=k, error=(r.errors[0] if r.errors else "")[:160]) for k, r in got.items() if not r.ok],
                slowest_s=max([r.metrics.get("seconds", 0) for r in got.values()] or [0]),
            )

        def finalize_run():
            self._finalize(ctx)
            return dict(status=ctx.status, reasons=ctx.reasons, errors=ctx.errors[:4], rows=0 if ctx.df is None else len(ctx.df))

        def write_review_brief():
            if ctx.df is None:
                raise ValueError("call finalize_run first")
            self._write_brief(ctx)
            return "brief written"

        def finish(summary=""):
            ctx.finished = True
            return "done"

        reg.register("list_sources", "list all sources with their ids and whether they are collected", list_sources, {})
        reg.register(
            "collect_source",
            "read one source (opens the page, extracts, validates, self-heals if needed)",
            collect_source,
            {"source_id": "id from list_sources"},
        )
        reg.register("collect_all_sources", "read ALL sources at once, in parallel (use this instead of many collect_source calls)", collect_all_sources, {})
        reg.register("finalize_run", "combine, validate and stage the collected data (decides review status)", finalize_run, {})
        reg.register("write_review_brief", "write the review brief for the human approver", write_review_brief, {})
        reg.register("finish", "end the run", finish, {"summary": "2-3 line summary"}, required=[])
        return reg

    # ---------------- run ----------------
    def run(self, run_id: str, sources: list[SourceConfig], mode: str) -> RunContext:
        prev_id, prev = self.store.published(0)
        ctx = RunContext(run_id, sources, prev, prev_id)
        self.trace.emit("supervisor", "info", f"Run {run_id}: {len(sources)} sources; previous published run: {prev_id or 'none'}")
        reg = self._tools(ctx)
        goal = f"Refresh the FD rate benchmark. Source ids: {[s.id for s in sources]}. Follow the procedure."
        res = ReActExecutor(self.llm, reg, "supervisor", "supervisor", self.trace, S.SUPERVISOR_MAX_STEPS).run(goal, stop_when=lambda: ctx.finished)
        # Safety net: whatever the LLM skipped, the standard procedure completes - a flaky model cannot leave a run half-done.
        if res.status not in ("final", "done") or len(ctx.results) < len(sources) or ctx.df is None:
            self.trace.emit("supervisor", "warning", f"Supervisor LLM ended with '{res.status}'; completing the standard procedure in code")
        if any(s.id not in ctx.results for s in sources):
            self.collect_many(ctx, sources)
        if ctx.df is None:
            self._finalize(ctx)
        if not ctx.brief:
            self._write_brief(ctx)
        self._save(ctx, mode)
        self.trace.emit("supervisor", "final", f"Run {run_id} staged as '{ctx.status}'. " + ("; ".join(ctx.reasons) if ctx.reasons else "No issues."))
        return ctx

    # ---------------- finalize / policy ----------------
    def _finalize(self, ctx: RunContext):
        frames, ctx.carried, ctx.from_workbook, ctx.confirmed, ctx.last_known = [], [], [], {}, {}
        notes = []  # warnings found while choosing each source's rows (added to the validation warnings below)
        for s in ctx.sources:
            r = ctx.results.get(s.id)
            if r and r.ok and r.df is not None:
                frames.append(r.df)
            else:
                from src.domain import confirmed_rates

                conf, meta, why = confirmed_rates.load(s.id)  # a person checked the official page today: usable, but never published silently
                if conf is not None:
                    frames.append(conf)
                    ctx.confirmed[s.id] = meta
                    continue
                if why and "no business-confirmed" not in why:
                    notes.append(f"{s.bank} {s.product}: {why}")
                old = ctx.prev[ctx.prev.source_id == s.id].copy() if ctx.prev is not None and len(ctx.prev) else pd.DataFrame(columns=COLUMNS)
                from_workbook = False
                if not len(old):  # no published run has it: newest earlier run that holds it (any status), so a bank never just disappears
                    old, rid = self._last_known(s.id, ctx)
                    if len(old):
                        ctx.last_known[s.id] = rid
                if not len(old):  # never read live: fall back to the shared workbook (kept visible as 'stale')
                    old, from_workbook = self._raw_rows(s.id), True
                if len(old):
                    old["status"] = "stale"
                    frames.append(old[COLUMNS])
                    ctx.carried.append(s.id)
                    if from_workbook:
                        ctx.from_workbook.append(s.id)
        ctx.df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=COLUMNS)
        errors, warnings = validate_dataset(ctx.df, ctx.prev)
        warnings += notes
        reasons = []
        for s in ctx.sources:
            r = ctx.results.get(s.id)
            if s.id in ctx.confirmed:
                m = ctx.confirmed[s.id]
                msg = f"{s.bank} {s.product}: page could not be read - rates confirmed by {m.get('confirmed_by', 'the business')} on {m['confirmed_on']} against the official page ({m.get('evidence', 'no evidence noted')})"
                warnings.append(msg)
                reasons.append(msg + "; approve to publish")
                continue
            if r is None or not r.ok:
                own = f"{s.bank} {s.product}" == S.SBER  # our own rates must be fresh: never carry them forward silently
                # unattended production: our own last verified rates are carried (marked stale, listed as a flag) instead of stopping the refresh
                blocks = own and not (S.AUTO_PUBLISH_FLAGGED and s.id in ctx.carried)
                (errors if blocks else warnings).append(  # one unreadable peer must not stop the whole refresh
                    f"{s.bank} {s.product}: could not be read"
                    + (
                        (
                            f" - shared workbook values{self._workbook_date(s.id)} shown instead, marked stale"
                            if s.id in ctx.from_workbook
                            else (
                                f" - rates of run {ctx.last_known[s.id]} carried forward and marked stale"
                                if s.id in ctx.last_known
                                else " - previous published rates carried forward and marked stale"
                            )
                        )
                        if s.id in ctx.carried
                        else ""
                    )
                    + (f" ({r.errors[0]})" if r and r.errors else "")
                )
                continue
            warnings += [f"{s.id}: {w}" for w in r.warnings]
            if r.healed:
                first = s.layout is None and self.store.get_spec(s.id) is None
                reasons.append(
                    f"{s.bank} {s.product}: "
                    + ("layout calibrated by the agent for the first time" if first else "layout changed - agent healed it")
                    + " (check evidence)"
                )
            moved = r.metrics.get("max_move_pp")
            if moved and moved > S.MAX_RATE_MOVE_PP:
                reasons.append(f"{s.bank} {s.product}: a rate moved by {moved:g} pp (limit {S.MAX_RATE_MOVE_PP:g})")
            det, conf = r.evidence.get("effective_detected"), s.effective
            if det and conf and det != conf:
                reasons.append(f"{s.bank} {s.product}: effective date on page is {det}, configured {conf}")
        if ctx.carried:
            reasons.append("carried-forward (stale) sources: " + ", ".join(ctx.carried))
        if ctx.prev is None:
            warnings.append("first live run - there is no earlier live data to compare with")
        ctx.errors, ctx.warnings = errors, warnings
        if errors:
            ctx.status = "blocked"
            ctx.reasons = errors + reasons
        elif (reasons and not S.AUTO_PUBLISH_FLAGGED) or not S.AUTO_PUBLISH_CLEAN:
            ctx.status = "pending_review"
            ctx.reasons = reasons or ["every run needs human approval (auto-publish is off)"]
        else:  # clean, or flagged in unattended mode: the flags stay on the run for information
            ctx.status = "published"
            ctx.reasons = reasons

    def _last_known(self, source_id: str, ctx: "RunContext"):
        """(rows, run_id) of the newest stored run (any status except rejected, at most CARRY_MAX_DAYS old) that holds this source."""
        from datetime import datetime, timedelta

        limit = (datetime.now() - timedelta(days=S.CARRY_MAX_DAYS)).isoformat()
        try:
            runs = self.store.list_runs(40)
            for rid, created, status in zip(runs.run_id, runs.created, runs.status):
                if status == "rejected" or rid == ctx.run_id or str(created) < limit:
                    continue
                rows = self.store.load_rates(rid)
                rows = rows[rows.source_id == source_id]
                if len(rows):
                    return rows.copy(), rid
        except Exception:  # history trouble must never stop a refresh
            pass
        return pd.DataFrame(columns=COLUMNS), None

    @staticmethod
    def _raw_rows(source_id: str) -> pd.DataFrame:
        """Rows of one source from the converted shared workbook (empty if the workbook is not available)."""
        try:
            from src.domain import raw_workbook

            _, raw = raw_workbook.load()
            return raw[raw.source_id == source_id].copy() if raw is not None else pd.DataFrame(columns=COLUMNS)
        except Exception:
            return pd.DataFrame(columns=COLUMNS)

    @classmethod
    def _workbook_date(cls, source_id: str) -> str:
        """' (effective <date>)' of a source's rows in the shared workbook, or '' when the workbook gives none."""
        rows = cls._raw_rows(source_id)
        dates = sorted({str(v) for v in rows.get("effective", []) if str(v).strip() and str(v).lower() != "nan"}) if len(rows) else []
        return f" (effective {dates[-1]})" if dates else ""

    # ---------------- brief ----------------
    def _write_brief(self, ctx: RunContext):
        changes = diff_runs(ctx.df, ctx.prev)
        data = dict(
            status=ctx.status,
            reasons=ctx.reasons,
            errors=ctx.errors[:6],
            warnings=ctx.warnings[:8],
            sources=[
                dict(id=s.id, ok=ctx.results[s.id].ok, method=ctx.results[s.id].method, rows=0 if ctx.results[s.id].df is None else len(ctx.results[s.id].df))
                for s in ctx.sources
                if s.id in ctx.results
            ],
            n_sources=sum(1 for s in ctx.sources if s.id in ctx.results),
            n_sources_ok=sum(1 for s in ctx.sources if s.id in ctx.results and ctx.results[s.id].ok),
            n_sources_failed=sum(1 for s in ctx.sources if s.id in ctx.results and not ctx.results[s.id].ok),  # counts the brief may quote
            n_rate_changes=int(len(changes)),
            biggest_changes=changes.head(5)[["series", "amt_label", "tenor_label", "old", "new", "change_pp"]].to_dict("records"),
        )
        blob = dumps(data)
        text = ""
        try:
            text = self.llm.chat(
                [{"role": "system", "content": get_system_prompt("brief")}, {"role": "user", "content": "DATA:\n" + blob}], task="brief", temperature=0.1
            ).strip()
            bad = unverified_numbers(text, [blob])
            if bad:
                self.trace.emit("supervisor", "warning", f"Brief contained unverified figures {bad}; using the deterministic brief")
                text = ""
        except Exception as e:
            self.trace.emit("supervisor", "warning", f"Brief by LLM failed ({e}); using the deterministic brief")
        ctx.brief = text or self._plain_brief(data)

    @staticmethod
    def _plain_brief(d):
        lines = [f"- Status: {d['status']}."]
        lines += [f"- {r}" for r in d["reasons"][:5]]
        lines += [f"- Warning: {w}" for w in d["warnings"][:4]]
        lines.append(f"- {d['n_rate_changes']} rate cell(s) differ from the last published data.")
        lines.append(
            ("- Published automatically; the points above are for information." if d["reasons"] else "- All checks passed; the live dataset was replaced automatically.")
            if d["status"] == "published"
            else "- Check the evidence (screenshot / file) of any healed or flagged source, then approve or reject."
        )
        return "\n".join(lines)

    def _save(self, ctx: RunContext, mode: str):
        results = [
            dict(source_id=s.id, ok=ctx.results[s.id].ok, method=ctx.results[s.id].method, detail=ctx.results[s.id].detail())
            for s in ctx.sources
            if s.id in ctx.results
        ]
        qa = dict(errors=ctx.errors, warnings=ctx.warnings, carried=ctx.carried, prev_run=ctx.prev_id)
        wanted = ctx.status
        self.store.save_run(ctx.run_id, "pending_review" if wanted == "published" else wanted, mode, ctx.df, results, ctx.reasons, qa, ctx.brief)
        if wanted == "blocked":  # nothing is staged; evidence stays for diagnosis until the next good run
            return
        meta = dict(mode=mode, sources=[dict(id=s.id, ok=ctx.results[s.id].ok, method=ctx.results[s.id].method) for s in ctx.sources if s.id in ctx.results])
        self.publisher.stage(ctx.run_id, ctx.df, meta)
        if wanted == "published":  # clean + validated: replace the live dataset automatically
            try:
                self.publisher.publish(ctx.run_id, "auto")
            except PromotionError as e:
                ctx.status = "pending_review"
                ctx.reasons = [f"automatic replacement failed, previous data kept: {e}"]
                self.trace.emit("supervisor", "error", ctx.reasons[0])
