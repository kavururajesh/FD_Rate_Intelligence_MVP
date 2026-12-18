"""Returns calculator: what one deposit (exact amount, exact number of days) earns at every bank that publishes a rate for it.

Rules
  * the rate is each bank's EXACT published rate for this very amount and day count (the bank's own slab: from <= amount < to) - never averaged,
    never the compare-at amount or day of a standard slab;
  * a bank is eligible only when it publishes such a rate for the chosen deposit type. Every other bank is listed with the reason;
  * interest is simple, actual/365 - the method of Sberbank's own website calculator for its example (Rs 1 Cr, 7 days, 0.25%: interest 479,
    TDS 48, net gain 431). 'quarterly' compounds every completed quarter for deposits over 180 days; up to 180 days both give the same result;
  * amounts are whole rupees, rounded half up; TDS is 10% of the interest. It is an estimate, not a quotation."""

from decimal import ROUND_HALF_UP, Decimal

import pandas as pd

from src.config import settings as S
from src.domain import market as M
from src.domain.buckets import amount_buckets, bucket_for, rates_in_bucket

CR = 10_000_000  # rupees in one crore
TDS_PCT = Decimal("10")
METHODS = ("simple", "quarterly")
MIN_RUPEES, MAX_RUPEES = 100_000, 10_000 * CR  # Rs 1 lakh .. Rs 10,000 Cr
MIN_DAYS, MAX_DAYS = 7, 3650
SIMPLE_UP_TO_DAYS = 180


def _rupees(x: Decimal) -> int:
    return int(x.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def earnings(rupees: int, rate_pct: float, days: int, method: str = "simple") -> dict:
    """Interest, TDS, net gain and maturity amount in whole rupees. The parts always add up."""
    if method not in METHODS:
        raise ValueError(f"method must be one of {METHODS}")
    p, r, d = Decimal(int(rupees)), Decimal(str(rate_pct)), Decimal(int(days))
    if method == "quarterly" and days > SIMPLE_UP_TO_DAYS:
        quarters = int(d * 4 / 365)
        rest = d - Decimal(quarters) * Decimal(365) / 4
        gross = p * (1 + r / 400) ** quarters * (1 + r * rest / 36500) - p
    else:
        gross = p * r * d / 36500
    interest, tds = _rupees(gross), _rupees(gross * TDS_PCT / 100)
    return dict(interest=interest, tds=tds, net=interest - tds, maturity=int(rupees) + interest - tds)


WHY_NOT = {
    "Conflicting overlap": "The bank's page shows two different rates for this amount and period",
    "Not offered": "Does not publish this deposit type",
}


def _outside(g: pd.DataFrame, amount: float, days: int) -> str:
    """Why a bank that has rates has none for this deposit, in words: below / above its table, or a period it does not list."""
    if g.empty:
        return "No published rate for this amount and period"
    if amount < g.amt_lo.min():
        return f"Its table here is for deposits of Rs {g.amt_lo.min():g} crore and above"
    if amount >= g.amt_hi.max():
        return f"Its published table ends at Rs {round(g.amt_hi.max(), 2):g} crore"
    return "No published rate for this amount and period"


def calculate(df: pd.DataFrame, rupees: int, days: int, policy: str = "callable", statuses=None, banks=None, method: str = "simple") -> dict:
    """{'eligible': [...best first], 'not_eligible': [{bank, reason}], 'sberbank': {...} or None, 'amount': ..., 'slab': ...}"""
    if not MIN_RUPEES <= rupees <= MAX_RUPEES:
        raise ValueError("the deposit amount must be between Rs 1 lakh and Rs 10,000 crore")
    if not MIN_DAYS <= days <= MAX_DAYS:
        raise ValueError("the period must be between 7 days and 10 years (3650 days)")
    statuses = list(statuses or S.DEFAULT_STATUSES)
    amount = rupees / CR
    rows = M.scenarios(df, [amount], [days], statuses, policy, 0.0, banks)["rows"]
    slab = bucket_for(amount_buckets(), amount)
    ok, no = [], []
    for r in rows.to_dict("records"):
        if r["rate"] is None or pd.isna(r["rate"]):
            own = df[(df.series == r["series"]) & (df.source_id == r["source_id"]) & (df.status == r["status"])]
            no.append(dict(bank=r["bank"], reason=WHY_NOT.get(r["match_quality"]) or _outside(own, amount, days)))
            continue
        t = df[(df.series == r["series"]) & (df.source_id == r["source_id"]) & (df.status == r["status"]) & (df.d_lo <= days) & (days <= df.d_hi)]
        hit = t[(t.amt_lo <= amount) & (amount < t.amt_hi)].iloc[0]
        inside = rates_in_bucket(t.amt_lo.to_numpy(float), t.amt_hi.to_numpy(float), t.rate.to_numpy(float), slab) or [float(r["rate"])]
        ok.append(
            dict(
                bank=r["bank"],
                product=r["product"],
                status=r["status"],
                effective=r["effective"],
                rate=float(r["rate"]),
                bank_slab=str(hit.amt_label),  # exactly as the bank publishes it
                bank_period=str(hit.tenor_label),
                slab_min=min(inside),  # lowest and highest rate this bank pays anywhere inside the standard slab, same period
                slab_max=max(inside),
                **earnings(rupees, float(r["rate"]), days, method),
            )
        )
    known = {r["bank"] for r in rows.to_dict("records")}
    for b in sorted(set(df.bank) - known):  # only older, carried-forward rates: never mixed with today's
        if not banks or b in banks or b == "Sberbank":
            no.append(dict(bank=b, reason="Could not be read in this check; only older rates exist"))
    ok.sort(key=lambda x: (-x["rate"], x["bank"] != "Sberbank", x["bank"]))
    sber = next((x for x in ok if x["bank"] == "Sberbank"), None)
    for x in ok:
        x["rank"] = 1 + sum(y["rate"] > x["rate"] for y in ok)
        x["vs_sberbank"] = None if sber is None else x["net"] - sber["net"]
    return dict(
        rupees=int(rupees),
        amount_cr=amount,
        days=int(days),
        method=method,
        tds_pct=float(TDS_PCT),
        slab=slab.label,
        sberbank=sber,
        sberbank_reason=None if sber else next((x["reason"] for x in no if x["bank"] == "Sberbank"), "No Sberbank rate in this data"),
        eligible=ok,
        not_eligible=sorted(no, key=lambda x: (x["bank"] != "Sberbank", x["bank"])),
    )
