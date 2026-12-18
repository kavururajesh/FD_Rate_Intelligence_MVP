"""Builds the three approved views from the dataset the person is looking at (live or raw). Nothing else is ever visible to a question.
All numbers come from src/domain/market.py, so a question and the dashboard can never disagree."""

from collections import OrderedDict

import pandas as pd

from src.config import settings as S
from src.domain import market as M
from src.domain.buckets import amount_buckets
from src.domain.periods import band_of
from src.domain.periods import label_for as fmt_day

SCEN = {
    "scenario_id": "scenario_id",
    "amount": "amount_cr",
    "amount_band": "amount_band",
    "peers_varying_in_bucket": "peers_varying_in_bucket",
    "tenor_days": "tenor_days",
    "tenor_label": "tenor_label",
    "tenor_group": "tenor_group",
    "sb_rate": "sberbank_rate_pct",
    "sb_rank": "sberbank_rank",
    "ranked": "banks_ranked",
    "peer_count": "peer_count",
    "peer_median": "peer_median_pct",
    "peer_max": "peer_max_pct",
    "peer_min": "peer_min_pct",
    "best_peer_bank": "best_peer_bank",
    "position": "position",
    "gap_median_bps": "gap_to_median_bps",
    "gap_best_bps": "gap_to_best_bps",
    "bps_to_median": "bps_to_median",
    "bps_to_lead": "bps_to_lead",
    "severity": "severity",
    "cost_to_lead_lakh": "cost_to_lead_lakh",
}
BANK = {
    "bank": "bank",
    "product": "product",
    "amount": "amount_cr",
    "amount_band": "amount_band",
    "tenor_days": "tenor_days",
    "tenor_label": "tenor_label",
    "rate": "rate_pct",
    "bucket_rate_min": "bucket_rate_min_pct",
    "bucket_rate_max": "bucket_rate_max_pct",
    "bucket_detail": "bucket_subranges",
    "gap_bps": "gap_to_sberbank_bps",
    "rate_tier": "rate_tier",
    "match_quality": "match_quality",
    "freshness": "freshness",
    "days_old": "days_old",
    "effective": "effective",
    "product_note": "product_note",
}
RATES = {
    "bank": "bank",
    "product": "product",
    "status": "status",
    "effective": "effective",
    "amt_label": "amt_label",
    "tenor_label": "tenor_label",
    "amt_lo": "amount_from_cr",
    "amt_hi": "amount_to_cr",
    "d_lo": "tenor_from_days",
    "d_hi": "tenor_to_days",
    "rate": "rate_pct",
}


HISTORY = ["snapshot_date", "bank", "amount_cr", "tenor_days", "tenor_label", "rate_pct", "gap_to_sberbank_bps"]
DEFAULT_HISTORY_AMOUNTS = (10.0,)  # used when a question about history names no amount
DEFAULT_HISTORY_TENORS = (365,)  # ... and no tenor
_TABLES: OrderedDict = OrderedDict()  # the last few table sets: the next question about the same deposit is answered at once
_HISTORY_CACHE: dict = {}  # a stored snapshot never changes, so its answers are computed once per (snapshot, amount, tenor)


def _cell(df: pd.DataFrame, run_id: str, amount: float, day: int, statuses) -> list:
    """Every bank's rate for one amount and tenor in one snapshot: [(bank, rate)]. Records that disagree for the same cell are left out, never averaged."""
    key = (run_id, amount, day, tuple(statuses))
    if key not in _HISTORY_CACHE:
        d = df[df.status.isin(statuses)]
        m = d[(d.amt_lo <= amount) & (amount < d.amt_hi) & (d.d_lo <= day) & (day <= d.d_hi)]
        out = []
        for bank, b in m.groupby("bank"):  # one rate per bank: its callable product when it has one (the dashboard's default), else the other
            g = b[b["product"] == "callable"] if (b["product"] == "callable").any() else b[b["product"] == sorted(set(b["product"]))[0]]
            if g.rate.round(4).nunique() == 1:  # records that disagree for the same cell are left out, never averaged
                out.append((str(bank), float(g.rate.iloc[0])))
        _HISTORY_CACHE[key] = out
        if len(_HISTORY_CACHE) > 200000:
            _HISTORY_CACHE.clear()
    return _HISTORY_CACHE[key]


def history_view(snapshots: list, amounts=None, tenors=None, statuses=None) -> pd.DataFrame:
    """One row per snapshot date, bank, amount and tenor - the table behind every 'how did the rate change' question.
    snapshots = [(snapshot_date, run_id, rates DataFrame)]. Same rate-picking rules as the dashboard; a day with no snapshot simply has no rows."""
    statuses = statuses or S.DEFAULT_STATUSES
    rows = []
    for date, run_id, df in snapshots:
        for amount in amounts or DEFAULT_HISTORY_AMOUNTS:
            for tenor in tenors or DEFAULT_HISTORY_TENORS:
                band = band_of(tenor)
                # a period the question names is read at that very day; only the built-in default uses its band's compare-at day
                day = int(tenor) if tenors else int(band.at) if band else int(tenor)
                name = band.label if band and day == band.at else fmt_day(day)
                cell = _cell(df, run_id, float(amount), day, statuses)
                sber = next((r for b, r in cell if b == "Sberbank"), None)
                for bank, rate in cell:
                    gap = None if sber is None or bank == "Sberbank" else round((sber - rate) * 100, 1)
                    rows.append((str(date)[:10], bank, float(amount), day, name, rate, gap))
    return pd.DataFrame(rows, columns=HISTORY)


def _pick(df: pd.DataFrame, mapping: dict[str, str]) -> pd.DataFrame:
    out = df.reindex(columns=list(mapping)).rename(columns=mapping)
    return out.replace([float("inf"), float("-inf")], pd.NA) if len(out) else out


class Tables(dict):
    """The approved views, plus how to rebuild them with an exact amount a question asks about (so '12 Cr' is matched exactly),
    the stored snapshot dates, and a quick way to fill rate_history for one amount and tenor."""

    def __init__(self, views, rebuild=None, snapshots=None, statuses=None):
        super().__init__(views)
        self.rebuild = rebuild
        self.snapshots = snapshots or []
        self.dates = sorted({str(d)[:10] for d, _, _ in self.snapshots})
        self._statuses = statuses

    def with_history(self, amount: float, tenor: int) -> "Tables":
        """A copy whose rate_history holds every stored snapshot at this exact amount and tenor (the other views are shared, not rebuilt)."""
        t = Tables(dict(self), self.rebuild, self.snapshots, self._statuses)
        t["rate_history"] = history_view(self.snapshots, [amount], [tenor], self._statuses)
        return t


def cached(df: pd.DataFrame, snapshots: list, **kw) -> "Tables":
    """build(), remembered by the content of the data and every option. A new refresh has other content, so nothing old is ever reused."""
    key = (int(pd.util.hash_pandas_object(df, index=False).sum()), tuple((d, r, len(x)) for d, r, x in snapshots), repr(sorted(kw.items())))
    if key not in _TABLES:
        _TABLES[key] = build(df, snapshots=snapshots, **kw)
        while len(_TABLES) > 8:
            _TABLES.popitem(last=False)
    _TABLES.move_to_end(key)
    return _TABLES[key]


def build(
    df: pd.DataFrame,
    policy: str = "callable",
    statuses: list | None = None,
    banks: list | None = None,
    extra_amounts: list | None = None,
    snapshots: list | None = None,
    extra_tenors: list | None = None,
) -> dict[str, pd.DataFrame]:
    """{'scenarios','bank_rates','rates','rate_history'} for one dataset. The bank column shows 'Sberbank' for the Sberbank series, like the market pages.
    Amounts: every fixed bucket at its representative amount, plus any exact amount a question asks about (extra_amounts).
    snapshots = [(date, run_id, rates)] of the stored daily snapshots: they fill rate_history (empty when there is only the current data set)."""
    statuses = statuses or S.DEFAULT_STATUSES
    amounts = [b.rep for b in amount_buckets()] + [float(a) for a in (extra_amounts or [])]
    days = list(dict.fromkeys(list(S.MARKET_TENORS) + [int(t) for t in (extra_tenors or [])]))  # plus the exact period a question names
    r = M.scenarios(df, amounts, days, statuses, policy, 0.0, banks)
    scen, rows = r["scen"], r["rows"]
    rates = df[df.status.isin(statuses or S.DEFAULT_STATUSES)] if "status" in df else df
    hist = history_view(snapshots or [], [float(a) for a in (extra_amounts or [])] or None, extra_tenors or None, statuses)
    snaps = pd.DataFrame(
        [(str(d)[:10], len(set(x.series)), len(x)) for d, _, x in (snapshots or [])], columns=["snapshot_date", "banks", "rate_rows"]
    )
    return Tables(
        dict(scenarios=_pick(scen, SCEN), bank_rates=_pick(rows, BANK), rates=_pick(rates, RATES), rate_history=hist, snapshots=snaps),
        rebuild=lambda more, tenors=None: build(df, policy, statuses, banks, list(extra_amounts or []) + list(more), snapshots, list(extra_tenors or []) + list(tenors or [])),
        snapshots=snapshots,
        statuses=statuses,
    )
