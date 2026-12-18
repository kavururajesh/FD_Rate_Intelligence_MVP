"""Market-intelligence API (read-only; the same access for every user). All numbers come from src/domain/market.py.
  GET  /api/market/options     filter choices (banks, amounts, tenors, policies ...) for the dataset in use
  GET  /api/market/overview    headline numbers, findings and the overview charts
  GET  /api/market/heatmap     amount x tenor heatmap + filtered scenario table
  GET  /api/market/curves      rate curves, cost-to-lead and the bank-by-tenor gap heatmap
  GET  /api/market/simulate    pricing simulator for one amount (adj_bps -100..300)
  GET  /api/market/compare     banks side by side for one amount and tenor
  GET  /api/market/slabs       rate ladder: every bank's original slabs in an amount range
  GET  /api/market/returns     returns calculator: interest, TDS and maturity amount at every bank that publishes a rate for this deposit
  GET  /api/market/days        two stored days side by side (date_from, date_to): every bank's rate on both days and all changes
  POST /api/market/ask         grounded question about one chart or the whole dashboard
Common filters: mode=live|raw, policy, statuses, banks, amounts, tenors, position, severity, group."""

import threading
from collections import OrderedDict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from src.agent import market_qa
from src.api import web
from src.api.security import require_viewer
from src.config import settings as S
from src.config.logging_config import get_logger
from src.domain import market as M
from src.domain import market_charts as MC
from src.domain import day_compare, returns
from src.domain.buckets import amount_buckets, bucket_for, label_for
from src.domain.periods import band_of
from src.domain.periods import label_for as fmt_day
from src.utils.helpers import clean

router = APIRouter(prefix="/api/market", dependencies=[Depends(require_viewer)])
ADJ_MIN, ADJ_MAX, ADJ_STEP = -100, 300, 5
_CACHE: "OrderedDict[tuple, dict]" = OrderedDict()  # scenario tables per (dataset run, filters); a new refresh/upload has a new run id
_CACHE_MAX, _CACHE_LOCK = 64, threading.Lock()


def _scenarios(rid, df, amounts, tenors, statuses, policy, adj_bps, banks):
    key = (rid, tuple(amounts or ()), tuple(tenors), tuple(statuses), policy, float(adj_bps), tuple(sorted(banks)) if banks else None)
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            _CACHE.move_to_end(key)
    if hit is None:
        hit = M.scenarios(df, amounts, tenors, statuses, policy, adj_bps, banks)
        with _CACHE_LOCK:
            _CACHE[key] = hit
            while len(_CACHE) > _CACHE_MAX:
                _CACHE.popitem(last=False)
    return {k: v.copy() for k, v in hit.items()}  # callers get their own copy, the cached tables never change


def warm():
    """Prepares the main views in the background when the server starts, so the first click is as fast as the next ones. Never stops the server."""
    log = get_logger(__name__)
    try:
        for d in web.svc.store.snapshot_days()[:2]:
            df = web.svc.store.load_rates(d["run_id"])
            st = web._statuses(df, None)
            for policy in ("callable", "noncallable"):
                _scenarios(d["run_id"], df, [], S.MARKET_TENORS, st, policy, 0.0, None)
        if web.svc.store.snapshot_days():
            pricing(amount=amount_buckets()[0].rep)
        log.info("main views are ready")
    except Exception as e:
        log.warning("warm-up skipped: %s", e)


def _floats(s: str | None, default):
    try:
        return [float(x) for x in s.split(",") if x.strip()] if s else list(default)
    except ValueError:
        raise HTTPException(422, "amounts/tenors must be numbers separated by commas") from None


class Ctx:
    """One request's resolved filters + computed scenario tables."""

    def __init__(self, mode, policy, statuses, banks, amounts, tenors, adj_bps=0.0, amount=None, date=None, day=None):
        if policy not in M.POLICIES:
            raise HTTPException(422, f"policy must be one of {M.POLICIES}")
        if not ADJ_MIN <= adj_bps <= ADJ_MAX or adj_bps % ADJ_STEP:
            raise HTTPException(422, f"adj_bps must be between {ADJ_MIN} and {ADJ_MAX} in steps of {ADJ_STEP}")
        self.mode, self.policy = web._mode(mode), policy
        self.rid, self.df, _ = web._need_data(self.mode, date=date)
        self.info = web.data_info(self.mode, date)
        self.statuses = web._statuses(self.df, statuses)
        self.banks = [b for b in banks.split(",") if b] if banks else None
        wanted = _floats(amounts, [])  # empty = every fixed bucket at its representative amount
        reps = [b.rep for b in amount_buckets()]
        if not wanted and amount is not None and float(amount) not in reps:
            wanted = reps + [float(amount)]  # a specific amount is matched exactly, next to the buckets
        self.tenors = [int(t) for t in _floats(tenors, S.MARKET_TENORS)]
        if day is not None and not 1 <= day <= 3650:
            raise HTTPException(422, "day must be between 1 and 3650")
        self.exact_day = day  # an exact deposit period typed by the user: read at that very day, not at its band's compare-at day
        if day is not None and day not in self.tenors:
            self.tenors.append(int(day))
        self.adj = adj_bps
        r = _scenarios(self.rid, self.df, wanted, self.tenors, self.statuses, policy, adj_bps, self.banks)
        self.rows, self.scen = r["rows"], r["scen"]
        if self.scen.empty:
            raise HTTPException(404, "no comparable data for these filters")
        self.buckets = amount_buckets()
        self.amounts = sorted(set(self.scen.amount))
        on_grid = self.scen[self.scen.amount.isin(reps)]
        self.grid = on_grid if len(on_grid) else self.scen  # page-wide charts and tables: the fixed buckets only

    def filters(self):
        return dict(
            mode=self.mode,
            policy=self.policy,
            statuses=self.statuses,
            banks=self.banks or "all",
            amounts=self.amounts,
            tenors=self.tenors,
            date=self.info.get("data_date") or None,
            warning=self.info.get("warning") or None,
        )

    def band(self, amount) -> str:
        """'₹5–10 Cr' for a bucket's representative amount, otherwise the exact amount."""
        return label_for(amount, self.buckets)

    def pick(self, amount, tenor=None):
        """An amount computed in this view as is; otherwise the representative amount of the fixed bucket it falls in."""
        amount = float(amount)
        a = amount if amount in self.amounts else bucket_for(self.buckets, amount).rep
        if a not in self.amounts:
            a = min(self.amounts, key=lambda x: abs(x - amount))
        if tenor is None:
            return a, None
        if self.exact_day is not None:
            return a, int(self.exact_day)  # an exact day typed by the user always wins over the period band
        band = band_of(tenor)  # a typed / asked period belongs to its band: 90 days -> '31-90 days' (compared at that band's day)
        inside = [x for x in self.tenors if band and band.lo <= x <= band.hi]
        return a, (inside[0] if inside else min(self.tenors, key=lambda x: abs(x - tenor)))


def ctx(
    mode: str = "live",
    policy: str = "callable",
    statuses: str | None = None,
    banks: str | None = None,
    amounts: str | None = None,
    tenors: str | None = None,
    adj_bps: float = 0.0,
    amount: float | None = None,
    date: str | None = None,
    day: int | None = None,
) -> Ctx:
    return Ctx(mode, policy, statuses, banks, amounts, tenors, adj_bps, amount, date, day)


def _table(scen, position=None, severity=None, group=None, limit=500):
    s = M.filter_scen(scen, position, severity, group)
    cols = [
        "scenario_id",
        "amount",
        "amount_band",
        "peers_varying_in_bucket",
        "tenor_days",
        "tenor_label",
        "tenor_group",
        "sb_rate",
        "sb_rank",
        "ranked",
        "peer_count",
        "peer_median",
        "peer_max",
        "peer_min",
        "best_peer_bank",
        "position",
        "gap_median_bps",
        "gap_best_bps",
        "bps_to_median",
        "bps_to_lead",
        "severity",
        "sufficiency",
        "peer_dispersion_bps",
        "proj_rank",
        "adj_cost_lakh",
        "cost_to_lead_lakh",
    ]
    return web._records(s[cols].sort_values(["amount", "tenor_days"]), limit)


def _note(chart, text):
    """Add the slab note (one bank paying more than one rate inside a standard slab) to a chart's facts."""
    if chart and text:
        chart["facts"] = list(chart.get("facts") or []) + [text]
    return chart


def _with_note(findings, text):
    """Key findings plus the slab note for the selected amount and period (when a bank pays more than one rate in the slab)."""
    return list(findings) + ([text] if text else [])


@router.get("/options")
def options(mode: str = "live", date: str | None = None):
    _, df, _ = web._need_data(mode, date=date)
    snap = web.data_info(mode, date)
    banks = sorted(df.bank.unique(), key=lambda b: (b != "Sberbank", b))
    buckets = amount_buckets()
    return clean(
        dict(
            snapshot=snap,
            sber_offers=sorted({M.product_class(p) for p in df[df.bank == "Sberbank"]["product"]}),  # deposit types Sberbank really publishes
            banks=banks,
            peers=[b for b in banks if b != "Sberbank"],
            amounts=[b.rep for b in buckets],
            amount_bands=[dict(value=b.rep, lo=b.lo, hi=None if b.hi == float("inf") else b.hi, label=b.label) for b in buckets],
            tenors=[dict(days=d, label=fmt_day(d), band_lo=getattr(band_of(d), "lo", d), band_hi=getattr(band_of(d), "hi", d)) for d in S.MARKET_TENORS],
            policies=list(M.POLICIES),
            default_policy="callable",
            positions=list(M.POSITIONS),
            severities=list(M.SEVERITIES),
            groups=[g[0] for g in M.TENOR_GROUPS],
            statuses=[s for s in S.STATUSES if s in set(df.status)],
            default_statuses=[s for s in S.DEFAULT_STATUSES if s in set(df.status)],
            simulator=dict(min=ADJ_MIN, max=ADJ_MAX, step=ADJ_STEP),
            thresholds=dict(
                competitive_pp=S.COMPETITIVE_TOLERANCE_PP,
                severity_low_bps=S.SEVERITY_LOW_BPS,
                severity_medium_bps=S.SEVERITY_MEDIUM_BPS,
                fresh_days=S.FRESH_DAYS,
                aging_days=S.AGING_DAYS,
                tier_high=S.TIER_HIGH_PCT,
                tier_medium=S.TIER_MEDIUM_PCT,
            ),
        )
    )


def _period(c, amount, tenor):
    """The selected deposit period with its exact days, and every bank's rates inside those days (see market.period_ranges)."""
    b = band_of(tenor)
    lo, hi = (b.lo, b.hi) if b else (tenor, tenor)
    return dict(label=b.label if b else fmt_day(tenor), from_day=lo, to_day=hi, compared_at=tenor, exact=c.exact_day is not None, banks=M.period_ranges(c.df, c.rows, amount, tenor, lo, hi))


@router.get("/overview")
def overview(amount: float = 10, tenor: int = 90, position: str | None = None, severity: str | None = None, group: str | None = None, c: Ctx = Depends(ctx)):
    amount, tenor = c.pick(amount, tenor)
    scen = M.filter_scen(c.grid, position, severity, group)
    sel = M.filter_scen(c.scen, position, severity, group)
    q = web._summary(c.mode)
    return clean(
        dict(
            filters=c.filters(),
            selected=dict(amount=amount, band=c.band(amount), tenor=tenor),
            source=dict(
                mode=c.mode,
                run_id=c.rid,
                as_of=web._asof(c.df[c.df.series == S.SBER]) or q["as_of"],
                updated=q["updated"],
                data_date=c.info.get("data_date") or None,
                is_today=c.info.get("is_today"),
                warning=c.info.get("warning") or None,
            ),
            headline=M.headline(sel if len(sel) else c.scen, amount, tenor),
            period=_period(c, amount, tenor),
            findings=_with_note(MC.findings(scen), M.slab_note(c.rows, amount, tenor)),
            charts=dict(
                curve=_note(MC.curve(c.scen, amount), M.slab_note(c.rows, amount)),
                position=MC.position_mix(scen),
                heatmap=_note(MC.gap_heatmap(scen if len(scen) else c.grid), M.grid_slab_note(c.rows)),
                lead_cost=_note(MC.lead_cost(c.scen, amount), M.slab_note(c.rows, amount)),
            ),
            weakest=_table(scen[scen.position == "Lagging"].sort_values("gap_median_bps").head(8) if len(scen) else scen),
        )
    )


@router.get("/heatmap")
def heatmap(metric: str = "gap_median_bps", position: str | None = None, severity: str | None = None, group: str | None = None, c: Ctx = Depends(ctx)):
    if metric not in ("gap_median_bps", "gap_best_bps", "bps_to_lead"):
        raise HTTPException(422, "metric must be gap_median_bps, gap_best_bps or bps_to_lead")
    scen = M.filter_scen(c.grid, position, severity, group)  # the chart and the table show the same filtered scenarios
    return clean(
        dict(
            filters=c.filters(),
            chart=_note(MC.gap_heatmap(scen if len(scen) else c.grid, metric), M.grid_slab_note(c.rows)),
            table=_table(c.grid, position, severity, group),
        )
    )


@router.get("/curves")
def curves(amount: float = 10, c: Ctx = Depends(ctx)):
    amount, _ = c.pick(amount)
    return clean(
        dict(
            filters=c.filters(),
            selected=dict(amount=amount, band=c.band(amount)),
            charts=dict(
                curve=_note(MC.curve(c.scen, amount), M.slab_note(c.rows, amount)), lead_cost=_note(MC.lead_cost(c.scen, amount), M.slab_note(c.rows, amount))
            ),
            table=_table(c.scen[c.scen.amount == amount]),
        )
    )


@router.get("/simulate")
def simulate(amount: float = 10, tenor: int = 90, c: Ctx = Depends(ctx)):
    amount, tenor = c.pick(amount, tenor)
    one = c.scen[(c.scen.amount == amount) & (c.scen.tenor_days == tenor)].iloc[0]
    return clean(
        dict(
            filters=c.filters(),
            selected=dict(amount=amount, band=c.band(amount), cost_basis=float(one["cost_basis_cr"]), tenor=tenor, adj_bps=c.adj),
            scenario=one.to_dict(),
            note="Cost = amount(Rs Cr) x bps x days / 36500 (simple interest, actual/365). Rank counts peers paying strictly more; a tie shares the better rank.",
            charts=dict(
                rank=_note(MC.sim_rank(c.scen, amount, c.adj), M.slab_note(c.rows, amount)),
                cost=_note(MC.sim_cost(c.scen, amount, c.adj), M.slab_note(c.rows, amount)),
            ),
            table=_table(c.scen[c.scen.amount == amount]),
        )
    )


@router.get("/compare")
def compare(amount: float = 10, tenor: int = 90, c: Ctx = Depends(ctx)):
    amount, tenor = c.pick(amount, tenor)
    r = c.rows[(c.rows.amount == amount) & (c.rows.tenor_days == tenor)].copy()
    r["rank"] = r.rate.rank(ascending=False, method="min")
    cols = [
        "bank",
        "product",
        "rate",
        "rank",
        "gap_bps",
        "bucket_rate_min",
        "bucket_rate_max",
        "bucket_rates",
        "bucket_detail",
        "rate_tier",
        "match_quality",
        "freshness",
        "effective",
        "status",
        "product_note",
        "matched_records",
    ]
    return clean(
        dict(
            filters=c.filters(),
            selected=dict(amount=amount, band=c.band(amount), tenor=tenor),
            chart=_note(MC.bank_bars(c.rows, amount, tenor), M.slab_note(c.rows, amount, tenor)),
            table=web._records(r.sort_values("rate", ascending=False, na_position="last")[cols]),
        )
    )


@router.get("/pricing")
def pricing(
    amount: float = 10,
    tenor: int = 90,
    mode: str = "live",
    policy: str = "callable",
    statuses: str | None = None,
    banks: str | None = None,
    date: str | None = None,
):
    """Sberbank's own pricing (the reference workbook's Sheet1 charts), on every published period boundary (60, 75, 89, 90, 91, 120 days ...)."""
    c = Ctx(mode, policy, statuses, banks, None, ",".join(str(d) for d in S.TENOR_GRID), 0.0, amount, date)
    amount, _ = c.pick(amount)
    tenor = min(c.tenors, key=lambda x: abs(x - tenor))
    reps = [b.rep for b in c.buckets if b.rep in c.amounts]
    labels = {a: c.band(a) for a in c.amounts}
    return clean(
        dict(
            filters=c.filters(),
            selected=dict(amount=amount, band=c.band(amount), tenor=tenor),
            charts=dict(
                detail=_note(MC.detail_curve(c.rows, amount), M.slab_note(c.rows, amount)),
                by_size=_note(MC.sber_by_size(c.rows, reps, tenor, labels), M.grid_slab_note(c.rows, "Sberbank", tenor)),
                size_curves=_note(MC.sber_size_curves(c.rows, reps, labels), M.grid_slab_note(c.rows, "Sberbank")),
            ),
        )
    )


@router.get("/slabs")
def slabs(
    amount: float = 15,
    tenor: int = 90,
    scope: str = "bucket",
    mode: str = "live",
    policy: str = "callable",
    statuses: str | None = None,
    banks: str | None = None,
    date: str | None = None,
):
    """Every bank's ORIGINAL slabs at one tenor, as a step chart + table: inside the fixed bucket that contains `amount` (scope=bucket)
    or across all amounts (scope=all). Nothing is averaged; open-ended slabs stop at the highest boundary any bank shown publishes."""
    if policy not in M.POLICIES:
        raise HTTPException(422, f"policy must be one of {M.POLICIES}")
    if scope not in ("bucket", "all"):
        raise HTTPException(422, "scope must be bucket or all")
    _, df, _ = web._need_data(web._mode(mode), date=date)
    st = web._statuses(df, statuses)
    chosen = [b for b in banks.split(",") if b] if banks else None
    if scope == "all":
        lo, hi, label = 0.0, float("inf"), "all amounts"
    else:
        k = bucket_for(amount_buckets(), float(amount))
        lo, hi, label = k.lo, k.hi, k.label
    spec, table = MC.slab_ladder(df, lo, hi, int(tenor), st, policy, chosen, label)
    if not spec["series"]:
        raise HTTPException(404, "no published rates for these filters")
    return clean(dict(selected=dict(scope=scope, range=label, tenor=int(tenor), tenor_label=fmt_day(int(tenor))), chart=spec, table=table))


@router.get("/returns")
def returns_calculator(
    rupees: int = 10_000_000,
    days: int = 365,
    method: str = "simple",
    mode: str = "live",
    policy: str = "callable",
    statuses: str | None = None,
    banks: str | None = None,
    date: str | None = None,
):
    """What this exact deposit earns at every bank. The rate is the bank's own published rate for this amount and day count."""
    if policy not in M.POLICIES:
        raise HTTPException(422, f"policy must be one of {M.POLICIES}")
    if method not in returns.METHODS:
        raise HTTPException(422, f"method must be one of {returns.METHODS}")
    _, df, _ = web._need_data(web._mode(mode), date=date)
    try:
        out = returns.calculate(df, rupees, days, policy, web._statuses(df, statuses), [b for b in banks.split(",") if b] if banks else None, method)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    info = web.data_info(mode, date)
    return clean(dict(out, period=fmt_day(days), source=dict(mode=web._mode(mode), data_date=info.get("data_date") or None, warning=info.get("warning") or None)))


@router.get("/days")
def two_days(
    date_from: str | None = None,
    date_to: str | None = None,
    amount: float = 10,
    tenor: int = 365,
    day: int | None = None,
    policy: str = "callable",
    statuses: str | None = None,
    banks: str | None = None,
):
    """Two stored days side by side (Live only). Empty dates = the two latest stored days. A day without a snapshot is refused, never estimated."""
    if policy not in M.POLICIES:
        raise HTTPException(422, f"policy must be one of {M.POLICIES}")
    days = [d["date"] for d in web.svc.store.snapshot_days()]  # newest first
    if len(days) < 2:
        raise HTTPException(404, f"Two stored days are needed to compare; {'only ' + days[0] + ' is stored' if days else 'none are stored yet'}. Each day's approved refresh adds one.")
    d2 = date_to or days[0]
    d1 = date_from or next((d for d in days if d < d2), None)
    for d in (d1, d2):
        if d not in days:
            raise HTTPException(404, f"No validated rates are stored for {d or 'an earlier day'}. Stored days: {', '.join(days[:10])}")
    if d1 == d2:
        raise HTTPException(422, "choose two different days")
    if d1 > d2:
        d1, d2 = d2, d1  # always earlier -> later
    if day is not None and not 1 <= day <= 3650:
        raise HTTPException(422, "day must be between 1 and 3650")
    (rid_a, a), (rid_b, b) = web.svc.store.snapshot_on(d1), web.svc.store.snapshot_on(d2)
    k = bucket_for(amount_buckets(), float(amount))
    amt = float(amount) if float(amount) != k.rep else k.rep
    band = band_of(tenor)
    ten = int(day) if day else (band.at if band else int(tenor))
    st = web._statuses(b, statuses)
    chosen = [x for x in banks.split(",") if x] if banks else None

    def run(which, amounts, tenors):
        return _scenarios(rid_a if which == "a" else rid_b, a if which == "a" else b, amounts, tenors or S.MARKET_TENORS, st, policy, 0.0, chosen)

    res = day_compare.compare(a, b, amt, ten, policy, st, chosen, run)
    label = label_for(amt)
    return clean(
        dict(
            res,
            moves=res["moves"][:200],
            n_moves=len(res["moves"]),
            dates=dict(date_from=d1, date_to=d2, stored=days),
            selected=dict(amount=amt, band=label, tenor=ten, period=fmt_day(ten)),
            chart=day_compare.chart(res, f"Rates on two days: {label}, {fmt_day(ten)}", d1, d2),
        )
    )


class Ask(BaseModel):
    question: str
    scope: str = "dashboard"  # chart | dashboard
    chart: dict | None = None
    amount: float = 10
    tenor: int = 90
    mode: str = "live"
    policy: str = "callable"
    statuses: str | None = None
    banks: str | None = None
    amounts: str | None = None
    tenors: str | None = None
    adj_bps: float = 0.0  # pricing simulator: the same rate change the page shows
    position: str | None = None  # the same scenario filters as the page (overview / heatmap)
    severity: str | None = None
    group: str | None = None
    date: str | None = None  # historical day (YYYY-MM-DD); None = today


@router.post("/ask")
def ask(b: Ask):
    q = b.question.strip()
    if not q or len(q) > 600:
        raise HTTPException(422, "question must be 1-600 characters")
    c = ctx(b.mode, b.policy, b.statuses, b.banks, b.amounts, b.tenors, b.adj_bps, b.amount, b.date)  # same filters (and simulator change) as the page
    amount, tenor = c.pick(b.amount, b.tenor)
    scen = M.filter_scen(c.grid, b.position, b.severity, b.group)
    scen = scen if len(scen) else c.grid  # same fallback as the overview page
    sel = M.filter_scen(c.scen, b.position, b.severity, b.group)
    sel = sel if len(sel) else c.scen  # the selected amount (exact or a bucket) for the headline
    if b.scope == "chart":
        if not b.chart or "series" not in b.chart:
            raise HTTPException(422, "chart is required for scope=chart")
        context = market_qa.chart_context(
            b.chart, c.filters(), dict(selected=dict(amount=amount, band=c.band(amount), tenor=fmt_day(tenor)), headline=clean(M.headline(sel, amount, tenor)))
        )
    else:
        compact = web._records(
            scen[
                [
                    "scenario_id",
                    "sb_rate",
                    "sb_rank",
                    "ranked",
                    "peer_median",
                    "peer_max",
                    "best_peer_bank",
                    "position",
                    "gap_median_bps",
                    "bps_to_lead",
                    "severity",
                ]
            ],
            80,
        )
        context = dict(
            scope="dashboard",
            filters=dict(c.filters(), position=b.position, severity=b.severity, group=b.group),
            headline=clean(M.headline(sel, amount, tenor)),
            findings=_with_note(MC.findings(scen), M.slab_note(c.rows, amount, tenor)),
            scenarios=compact,
        )
    if c.adj:  # pricing simulator: the before/after numbers the page shows
        one = c.scen[(c.scen.amount == amount) & (c.scen.tenor_days == tenor)]
        sim_cols = [
            "scenario_id",
            "sb_rate",
            "sb_rate_adj",
            "sb_rank",
            "proj_rank",
            "ranked",
            "gap_median_bps",
            "adj_gap_median_bps",
            "adj_cost_lakh",
            "cost_to_lead_lakh",
        ]
        context["simulation"] = dict(
            change_bps=c.adj,
            note="sb_rate = today, sb_rate_adj = after the change; sb_rank = today, proj_rank = after; costs in Rs lakh",
            selected=web._records(one[sim_cols])[0] if len(one) else None,
            scenarios=web._records(c.scen[c.scen.amount == amount][sim_cols], 40),
        )
    res = market_qa.answer(web.svc.llm, q, context)
    return clean(dict(question=q, scope=b.scope, **res))
