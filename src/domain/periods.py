"""Standard deposit-period bands (config/period_bands.yaml): '91-180 days' instead of a bare '180d'.

Every bank is compared at the band's `at` day: its EXACT published rate for that tenor (never averaged or interpolated).
The bands follow Sberbank's published tenor ranges and must be contiguous with no gaps and no overlap."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

FILE = Path(__file__).resolve().parents[2] / "config" / "period_bands.yaml"


@dataclass(frozen=True)
class Band:
    lo: int
    hi: int
    at: int
    label: str


@lru_cache(maxsize=2)
def _load(path: str) -> tuple[Band, ...]:
    raw = (yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}).get("bands") or []
    out = tuple(sorted((Band(int(b["from"]), int(b.get("to") or b["from"]), int(b["at"]), str(b["label"])) for b in raw), key=lambda b: b.lo))
    for a, b in zip(out, out[1:]):
        if b.lo != a.hi + 1:
            raise ValueError(f"deposit-period bands must be contiguous: '{a.label}' ends at day {a.hi} but '{b.label}' starts at day {b.lo}")
    for b in out:
        if not b.lo <= b.at <= b.hi:
            raise ValueError(f"'at' day {b.at} must be inside '{b.label}' ({b.lo}-{b.hi})")
    return out


def bands() -> list[Band]:
    return list(_load(str(FILE)))


def representative_days() -> list[int]:
    return [b.at for b in bands()]


def label_for(day) -> str:
    """The band label when `day` is a band's compare-at day; otherwise the exact day ('90d', '2y')."""
    d = int(day)
    k = next((b for b in bands() if b.at == d), None)
    if k:
        return k.label
    return f"{d // 365}y" if d >= 365 and d % 365 == 0 else f"{d}d"


def band_of(day) -> Band | None:
    d = int(day)
    return next((b for b in bands() if b.lo <= d <= b.hi), None)
