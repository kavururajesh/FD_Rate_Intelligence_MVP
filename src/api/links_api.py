"""Bank connection check (optional add-on): can this computer reach every bank page in config/banks.yaml right now?

It runs the connection check in src/tools/preflight.py (the same check the full application uses before a refresh):
one plain GET per distinct page, the same browser User-Agent the scrapers use, TLS verification always on. Behind a corporate
proxy it retries with the Windows certificate store (truststore); verification is never switched off.
Each row: id, bank, product, url, ok, code, message.

Self-contained so it can be removed later: delete this file and web/src/components/LinkCheck.jsx, or set LINK_CHECK=false in .env.
"""

import time
from datetime import datetime

from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool

from src.api.security import require_viewer
from src.config import settings as S
from src.tools import preflight
from src.tools.sources import load_sources

router = APIRouter(prefix="/api/links", dependencies=[Depends(require_viewer)])


def targets() -> list[dict]:
    """The pages the check opens - the same list preflight.check_all() uses: every enabled source, one row per distinct URL."""
    seen, out = set(), []
    for s in load_sources(S.BANKS_FILE):
        if s.url not in seen:
            seen.add(s.url)
            out.append(dict(id=s.id, bank=s.bank, product=s.product, url=s.url))
    return out


def check_all() -> dict:
    t0 = time.perf_counter()
    rows = preflight.check_all()  # the shared connection check, unchanged
    rows.sort(key=lambda r: (r["ok"], r["bank"], r["product"]))  # problems first
    return dict(
        checked_at=datetime.now().isoformat(timespec="seconds"),
        seconds=round(time.perf_counter() - t0, 1),
        rows=rows,
        ok=sum(r["ok"] for r in rows),
        total=len(rows),
    )


@router.get("/targets")
def list_targets():
    rows = targets()
    return dict(total=len(rows), rows=rows)


@router.post("/check")
async def check():
    return await run_in_threadpool(check_all)  # blocking requests run off the event loop
