"""Bank registry (config/banks.yaml) joined with the source list: what is approved, what is enabled, what is verified. Used by discovery (allowed
domains) and by the admin Sources page."""

from functools import lru_cache

from src.config import settings as S
from src.tools import sources as src


@lru_cache(maxsize=1)
def _banks() -> list[dict]:
    return src.load_banks(S.BANKS_FILE)


def banks() -> list[dict]:
    return [dict(b) for b in _banks()]


def allowed_domains() -> list[str]:
    """Domains discovery may contact: every registered bank's domains plus hosts of administrator-added sources' bank entries."""
    out = [d for b in _banks() for d in (b.get("domains") or [])]
    out += [d for b in src.read_overrides().get("banks", []) for d in b.get("domains", [])]
    return sorted(set(out))


def overview() -> list[dict]:
    """One row per registered institution with its sources and whether data for it exists."""
    allsrc = src.load_sources(include_disabled=True)
    rows = []
    for b in banks() + [dict(x) for x in src.read_overrides().get("banks", [])]:
        mine = [s for s in allsrc if s.bank.lower() == b["name"].lower()]
        rows.append(
            dict(
                b,
                sources=[
                    dict(
                        id=s.id,
                        product=s.product,
                        kind=s.kind,
                        enabled=s.enabled,
                        status=s.status,
                        url=s.url,
                        discover_from=s.discover_from,
                        pinned_url=s.pinned_url,
                        note=s.note,
                    )
                    for s in mine
                ],
                enabled=any(s.enabled for s in mine),
            )
        )
    return rows
