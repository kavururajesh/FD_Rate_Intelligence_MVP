"""JSON API shared by the MVP screens. Every data endpoint takes  mode=raw|live  (the global Raw / Live switch):
raw = the shared reference workbook in our standard format, live = the latest published refresh from the bank websites.
GET  /api/meta    app state: both datasets, as-of date, language engine
POST /api/chat    AI Assistant (verified answers, charts)        DELETE /api/chat  start a new conversation
"""

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from src.api.routes import svc
from src.api.security import require_viewer
from src.config import settings as S
from src.config.logging_config import get_logger
from src.domain.parsing import fmt_day
from src.utils.helpers import clean

router = APIRouter(prefix="/api", dependencies=[Depends(require_viewer)])
log = get_logger(__name__)

STATUS_HELP = {
    "current": "Official corporate rates",
    "proxy": "Large-deposit table, not corporate-only",
    "default_table": "Default amount tab only",
    "stale": "Older sheet, not refreshed",
}


def _records(df: pd.DataFrame, limit: int | None = None):
    if df is None or df.empty:
        return []
    return clean(df.head(limit).to_dict("records") if limit else df.to_dict("records"))


def _mode(mode: str | None) -> str:
    if mode not in (None, "live", "raw"):
        raise HTTPException(422, "mode must be 'live' or 'raw'")
    return mode or "live"


def data_info(mode="live", date=None) -> dict:
    """Which dataset answers the request: its real date, whether it is today's, and a freshness warning. Raw is one fixed reference set."""
    if _mode(mode) == "raw":
        man = svc.manifest("raw")
        return dict(kind="raw", requested=None, data_date="", is_today=False, exact=True, warning="", run_id=man.get("run_id"), dates=[])
    try:
        return dict(kind="live", **svc.resolve_date(date))
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    except LookupError as e:
        raise HTTPException(404, str(e)) from None


def _snapshot(mode, datasets):
    try:
        return data_info(mode) if datasets["live"]["has_data"] or mode == "raw" else None
    except HTTPException:
        return None


def _need_data(mode="live", run_id=None, date=None):
    if date and _mode(mode) == "live" and not run_id:
        run_id = data_info(mode, date)["run_id"]  # a chosen day -> that day's validated snapshot
    rid, df, prev = svc.data(run_id, _mode(mode))
    if df is None or df.empty:
        raise HTTPException(
            404,
            "no rates yet - they appear after the daily scheduled refresh"
            if mode == "live"
            else "the raw workbook is not available",
        )
    return rid, df, prev


def _asof(sber) -> str:
    """Effective date of Sberbank's rates (blank when the bank page shows none)."""
    vals = [str(v) for v in sber.effective.dropna() if str(v).strip() and str(v).lower() != "nan"] if len(sber) else []
    return sorted(vals)[-1] if vals else ""


def _summary(mode):
    rid, df, _ = svc.data(mode=mode)
    man = svc.manifest(mode)
    if df is None or df.empty:
        return dict(has_data=False, rows=0, banks=0, updated="", as_of="", run_id=None)
    sber = df[df.series == S.SBER]
    return dict(has_data=True, rows=int(len(df)), banks=int(df.series.nunique()), updated=man.get("created", ""), as_of=_asof(sber), run_id=rid)


def _statuses(df, raw: str | None) -> list[str]:
    present = [s for s in S.STATUSES if s in set(df.status)]
    picked = [s for s in (raw or "").split(",") if s in present] if raw is not None else [s for s in S.DEFAULT_STATUSES if s in present]
    return list(dict.fromkeys(["current"] + picked))


def _refresh_report() -> dict:
    try:
        return svc.refresh_report()
    except Exception as e:  # the notice must never break the screens
        log.warning("refresh report failed: %s", e)
        return dict(run_id=None, at="", status="unknown", problems=[])


# ---------------------------------------------------------------- app state
@router.get("/meta")
def meta(mode: str = "live"):
    mode = _mode(mode)
    rid, df, _ = svc.data(mode=mode)
    man = svc.manifest(mode)
    datasets = {m: _summary(m) for m in ("live", "raw")}
    out = dict(
        has_data=df is not None and not df.empty,
        llm=svc.llm_label,
        llm_offline=bool(svc.llm.is_offline),
        mode=mode,
        datasets=datasets,
        default_mode="live" if datasets["live"]["has_data"] else "raw",
        source_mode=S.SOURCE_MODE,
        run_id=rid,
        updated=man.get("created", ""),
        snapshot=_snapshot(mode, datasets),
        suggestions=[
            "Compare Sberbank with other banks at 10 cr across tenors",
            "What is the best rate for 10 cr for 90 days?",
            "Show how deposit size changes the rate at 90 days",
            "What share of tenors does Sberbank lead at 5 cr?",
        ],
        status_help=STATUS_HELP,
        sber=S.SBER,
        tenors=[dict(days=d, label=fmt_day(d)) for d in S.TENOR_GRID],
        link_check=S.LINK_CHECK,
        as_of="",
        sber_stale=False,  # True when Sberbank's own page could not be read: only its older, carried-forward rates exist
        peers=[],
        statuses=[],
        default_statuses=[],
        rows=0,
        banks=0,
        last_refresh=_refresh_report(),  # what did not work in the newest refresh (shown on Overview, pops up once)
    )  # always present, so the first start (no data yet) renders
    if df is not None and not df.empty:
        sber = df[df.series == S.SBER]
        out.update(
            as_of=_asof(sber),
            sber_stale=bool(len(sber)) and set(sber.status) <= {"stale"},
            peers=sorted(set(df.series) - {S.SBER}),
            statuses=[s for s in S.STATUSES if s in set(df.status)],
            default_statuses=[s for s in S.DEFAULT_STATUSES if s in set(df.status)],
            rows=int(len(df)),
            banks=int(df.series.nunique()),
        )
    return out


# ---------------------------------------------------------------- assistant
class ChatIn(BaseModel):
    question: str
    mode: str = "live"
    date: str | None = None  # a historical day (YYYY-MM-DD); None = today / the last verified dataset


def follow_ups(question: str, banks: list[str]) -> list[str]:
    """Three natural next questions built from the amount, tenor and bank in the question just asked (no AI needed)."""
    from src.nl2sql import params as P

    f = P.extract(question, banks)
    amt, ten, bank = f.get("amount") or 10, f.get("tenor"), f.get("bank")

    def words(d):
        return f"{d // 365} year{'s' if d // 365 > 1 else ''}" if d >= 365 and d % 365 == 0 else f"{d} days"

    other = 365 if not ten or ten < 365 else 90
    out = [
        f"And for {words(other)} at {amt:g} Cr?" if ten else f"Which banks pay more than Sberbank at {amt:g} Cr for 90 days?",
        f"How much would Sberbank need to add to be #1 at {amt:g} Cr for {words(ten or 90)}?",
    ]
    if bank:
        out.append(f"Compare Sberbank with {bank} across tenors at {amt:g} Cr")
    else:
        out.append(f"Where is Sberbank furthest below the market at {amt:g} Cr?")
    return [x for x in out if x.lower() != question.lower()][:3]


@router.post("/chat")
def chat(body: ChatIn, user: dict = Depends(require_viewer)):
    q = body.question.strip()
    if not q:
        raise HTTPException(422, "empty question")
    mode = _mode(body.mode)
    rid = data_info(mode, body.date)["run_id"] if body.date and mode == "live" else None
    a = svc.ask(q, run_id=rid, mode=mode, user=user["name"])
    _, df, _ = svc.data(rid, mode)
    banks = sorted(set(df.bank)) if df is not None and not df.empty else []
    nxt = follow_ups(q, banks) if a.status not in ("no_data",) else []
    return clean(
        dict(text=a.text, grounded=a.grounded, unverified=a.unverified, steps=a.steps, chart=a.chart, note=a.chart_note, status=a.status, follow_ups=nxt)
    )


@router.delete("/chat")
def chat_reset(user: dict = Depends(require_viewer)):
    """Start a new conversation (the request is refused when it comes from another website)."""
    svc.memory_for(user["name"]).clear()
    return dict(ok=True)
