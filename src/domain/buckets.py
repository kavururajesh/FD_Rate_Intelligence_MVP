"""Fixed deposit-amount buckets for dashboards and comparisons (config/amount_buckets.yaml).

Why fixed buckets: banks cut deposit amounts differently (HDFC Rs 5-10 Cr, Axis Rs 5-7.5 and Rs 7.5-10 Cr ...). Cutting a common grid at
every bank's boundary is exact but produces dozens of tiny ranges. Instead, every view uses the 12 standard slabs
(< 3, 3-5, 5-10, 10-12.5, 12.5-15, 15-20, 20-25, 25-30, 30-50, 50-75, 75-100, 100+ Cr) and each slab has a typical deposit amount.

How a bank is compared in a bucket - never averaged, never the highest of several slabs:
  * value  = the bank's EXACT published rate for a deposit of the representative amount (its original slab that contains it);
  * range  = every distinct rate the bank publishes for amounts inside the bucket; if there is more than one, the exact sub-ranges
             are kept (subranges_in_bucket) and shown on every chart, table and AI answer - never hidden behind one number.
A specific amount (e.g. Rs 12 Cr typed or asked) is always matched EXACTLY against each bank's original slabs - not via a bucket.
The original slabs and exact rates are kept unchanged in the backend (standard data, atomic grid, exports)."""

import math
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from src.config import settings as S

EPS_CR = 0.01  # Rs 1 lakh: a bank slab must overlap a bucket by more than this to count ("up to 25 Cr" encoded as 25.000000001)
DEFAULT = [
    (0, 3, 2),
    (3, 5, 4.25),
    (5, 10, 7.25),
    (10, 12.5, 11.5),
    (12.5, 15, 13.75),
    (15, 20, 17.5),
    (20, 25, 22.5),  # used only if the
    (25, 30, 28.5),
    (30, 50, 45),
    (50, 75, 65),
    (75, 100, 85),
    (100, math.inf, 175),
]  # yaml file is missing


@dataclass(frozen=True)
class Bucket:
    lo: float  # included, Rs crore
    hi: float  # excluded, Rs crore (math.inf = and above)
    rep: float  # representative deposit amount, strictly inside the bucket

    @property
    def label(self) -> str:
        if math.isinf(self.hi):
            return f"₹{self.lo:g} Cr+"
        if self.lo == 0:
            return f"< ₹{self.hi:g} Cr"
        return f"₹{self.lo:g}–{self.hi:g} Cr"

    @property
    def probe(self) -> float:  # the amount each bank's rate is read at
        return self.rep

    def contains(self, amount: float) -> bool:
        return self.lo <= amount < self.hi


@lru_cache(maxsize=4)
def _load(path: str) -> tuple[Bucket, ...]:
    try:
        raw = (yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}).get("buckets") or []
        rows = [(float(b["from"]), math.inf if b.get("to") in (None, "") else float(b["to"]), float(b["at"])) for b in raw]
    except FileNotFoundError:
        rows = DEFAULT
    out = tuple(Bucket(lo, hi, rep) for lo, hi, rep in sorted(rows))
    for a, b in zip(out, out[1:]):
        if a.hi != b.lo:
            raise ValueError(f"amount buckets must be contiguous: {a.label} is followed by {b.label}")
    for b in out:
        if not b.lo < b.rep < b.hi:
            raise ValueError(f"representative amount {b.rep:g} Cr must be strictly inside {b.label}")
    return out


def amount_buckets(df=None, statuses: Iterable[str] | None = None) -> list[Bucket]:
    """The fixed dashboard buckets (the same for every data set, so views stay comparable over time)."""
    return list(_load(str(S.AMOUNT_BUCKETS_FILE)))


def bucket_for(buckets: list[Bucket], amount: float) -> Bucket | None:
    """The bucket an amount falls in (lo <= amount < hi)."""
    if not buckets:
        return None
    return next((k for k in buckets if k.contains(amount)), buckets[0] if amount < buckets[0].lo else buckets[-1])


def label_for(amount: float, buckets: list[Bucket] | None = None) -> str:
    """'₹5–10 Cr' when `amount` is a bucket's representative amount, otherwise the exact amount ('₹12 Cr')."""
    k = next((b for b in (buckets or amount_buckets()) if b.rep == amount), None)
    return k.label if k else f"₹{amount:g} Cr"


def rates_in_bucket(lo, hi, rates, bucket: Bucket) -> list[float]:
    """Distinct rates of the slabs (lo/hi/rates arrays, already filtered to one bank and tenor) that overlap the bucket by more than
    Rs 1 lakh - i.e. every rate the bank publishes for some amount inside the bucket."""
    top = 1e12 if math.isinf(bucket.hi) else bucket.hi
    return sorted({round(float(r), 4) for a, b, r in zip(lo, hi, rates) if min(float(b), top) - max(float(a), bucket.lo) > EPS_CR})


def subranges_in_bucket(lo, hi, rates, bucket: Bucket) -> list[tuple[float, float, float]]:
    """The bank's own slabs cut to the bucket: [(from, to, rate)], in amount order.
    Next pieces with the same rate are joined. Used to show the exact sub-ranges when a bank pays more than one rate in a bucket."""
    top = 1e12 if math.isinf(bucket.hi) else bucket.hi
    parts = sorted(
        (max(float(a), bucket.lo), min(float(b), top), round(float(r), 4))
        for a, b, r in zip(lo, hi, rates)
        if min(float(b), top) - max(float(a), bucket.lo) > EPS_CR
    )
    out: list[tuple[float, float, float]] = []
    for a, b, r in parts:
        if out and out[-1][2] == r and a <= out[-1][1] + EPS_CR:  # same rate, touching: one piece
            out[-1] = (out[-1][0], max(out[-1][1], b), r)
        else:
            out.append((a, b, r))
    return out


def describe_subranges(parts: list[tuple[float, float, float]]) -> str:
    """'₹20–24.75 Cr 5.5% · ₹24.75–25 Cr 4%' (open top shown as '₹100 Cr+')."""

    def cr(x):
        return f"{round(x, 2):g}"

    return " · ".join((f"₹{cr(a)} Cr+" if b >= 1e11 else f"₹{cr(a)}–{cr(b)} Cr") + f" {r:g}%" for a, b, r in parts)
