"""Command line: python -m src.main <command>
web             start the web app (React) at http://localhost:8000
api             start the REST API (same server)
refresh         run the data agents once (prints the live trace)
approve RUN_ID|latest  approve a staged run (latest = the newest one waiting for review)
import-history FILE  add the stored days of another copy of data/fd_agent.db that are missing here (nothing is overwritten)
audit-slabs [raw|live|RUN_ID]  prove every published rate is read exactly at every amount/period boundary; lists each bank's bands by deposit type
new-bank ID "Name" URL [html|pdf]  create the scraper file and a switched-off config entry for a new bank (see docs/Adding_A_Bank.md)
verify-sources [RUN_ID] [SOURCE_ID,..]  re-open every bank page / PDF and check each stored rate against it (Sberbank excluded; callable and non-callable separately)
export-matrix [RUN_ID]  one Excel workbook: every bank, Callable / Non-Callable, 12 amount slabs x deposit periods (for manual checking)
raw-update [RUN_ID] [--workbook-only]  refresh the Raw data of ALL banks from a Live check (Sberbank keeps its own Raw table); previous file backed up
confirm-rates ID NAME  a person checked the stored table (config/confirmed) against the official page today: stamp it (used only if the page cannot be read)
daily-report [--send] [YYYY-MM-DD]  the daily e-mail report (HTML + text) of the latest approved snapshot; --send mails it to REPORT_TO
export-raw          Excel + CSV of the Raw data of every bank (Sberbank included) for checking -> exports/raw_data_<date>/
ask "question"  ask the analyst
check SOURCE_ID open one source and show its tables (use before enabling a live source)
check-all [N]  open EVERY source in parallel (N workers, default from .env) and report which ones are reachable and have tables
serve-fixtures  serve the local bank-page snapshots
simulate-drift on|off  testing aid: change the layout of the local Sberbank snapshot
eval            run the offline evaluations"""

import subprocess
import sys

from src.config import settings as S


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd in ("web", "api"):
        import threading

        import uvicorn

        from src.api import market_api
        from src.api.routes import create_app

        if cmd == "web":
            import webbrowser

            threading.Timer(1.5, lambda: webbrowser.open("http://localhost:8000")).start()
        app = create_app()
        threading.Thread(target=market_api.warm, daemon=True).start()
        uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")
        return 0
    if cmd == "serve-fixtures":
        import threading

        from src.localsite import fixture_server

        print(fixture_server.start(), "- Ctrl+C to stop")
        threading.Event().wait()
    if cmd == "simulate-drift":
        from src.localsite import fixture_server

        fixture_server.set_drift(bool(rest) and rest[0] == "on")
        print("layout change", "ON" if fixture_server.drift_enabled() else "OFF")
        return 0
    if cmd == "eval":
        return subprocess.call([sys.executable, "-m", "evals.evaluate_agent"])
    from src.service import FDService

    svc = FDService()
    if cmd == "refresh":
        print("LLM:", svc.llm_label, "| mode:", S.SOURCE_MODE)
        ctx = svc.refresh(callback=lambda e: print(f"[{e.agent}] {e.kind}: {e.text[:200]}"))
        print(f"\nRun {ctx.run_id}: {ctx.status}\n{ctx.brief}")
        return 2 if ctx.status == "blocked" else 0  # non-zero exit lets a scheduler flag a failed refresh
    if cmd == "audit-slabs":
        import pandas as pd

        from src.domain import raw_workbook, slab_audit

        which = rest[0] if rest else "live"
        if which == "raw":
            df = raw_workbook.load()[1]
        elif which == "live":
            df = svc.data(None, "live")[1]
        else:  # a run id: also works for a blocked run that is not published
            df = svc.store.load_rates(which)
        if df is None or df.empty:
            print(f"no {which} data to audit")
            return 1
        summary, finds = slab_audit.audit(df)
        pd.set_option("display.width", 220)
        pd.set_option("display.max_colwidth", 160)
        print(f"Slab audit of the {which} data: {len(df)} rates, {len(summary)} tables (each bank and deposit type on its own)\n")
        print(summary.to_string(index=False))
        print("\nAmount bands each bank publishes (callable and non-callable kept apart):\n")
        print(slab_audit.bands_report(df)[["bank", "deposit_type", "n_bands", "bands"]].to_string(index=False))
        print("\nFINDINGS:", "none - every published rate is read back exactly at every boundary" if finds.empty else "")
        if not finds.empty:
            print(finds.to_string(index=False))
        return 0 if finds.empty else 3
    if cmd == "new-bank":
        from src.tools import scaffold

        if len(rest) < 3:
            print('usage: python -m src.main new-bank ID "Bank name" URL [html|pdf]')
            return 1
        made = scaffold.new_bank(rest[0], rest[1], rest[2], rest[3] if len(rest) > 3 else "html")
        print(f"created {made['scraper']}\nadded a switched-off entry to {made['config']}")
        print(
            f"next: write collect() in the new file, test it with  python -m src.main check {rest[0]}_callable,\nthen set enabled: true. Guide: docs/Adding_A_Bank.md"
        )
        return 0
    if cmd == "verify-sources":
        from src.tools import source_verify

        rid = rest[0] if rest else next((r for r in svc.store.list_runs(50).query("mode == 'live'").run_id), None)
        only = rest[1].split(",") if len(rest) > 1 else None
        if not rid:
            print("no Live check found - run run_refresh.bat first")
            return 1
        results = source_verify.verify(svc.store.load_rates(rid), source_verify.specs_from_config(), only)
        print(f"Source check of run {rid} (Sberbank excluded)", end="\n\n")
        print(source_verify.report(results).to_string(index=False))
        for r in results:
            for u in r.unmatched[:5]:
                print(f"  {r.source_id}: not found in the source -> {u}")
        bad = [r for r in results if not r.ok]
        print()
        print("RESULT:", "every stored rate was found in its bank's page / PDF" if not bad else f"{len(bad)} source(s) need a look")
        return 0 if not bad else 3
    if cmd == "raw-update":
        from src.domain import raw_workbook

        args = [a for a in rest if not a.startswith("--")]
        rid = args[0] if args else next((r for r in svc.store.list_runs(50).query("mode == 'live'").run_id), None)
        if not rid:
            print("no Live check found - run run_refresh.bat first")
            return 1
        res = raw_workbook.update_from_live(svc.store.load_rates(rid), all_banks="--workbook-only" not in rest)
        print(f"Raw data updated from Live check {rid}: {res['rows']} rates")
        if res.get("added_stale"):
            print("  added as older (stale) rates, not read fresh:", ", ".join(res["added_stale"]))
        print("  refreshed:", ", ".join(res["updated"]) or "none")
        print("  kept from the previous Raw data (not read fresh in that check):", ", ".join(res["kept"]) or "none")
        print("  file:", res["file"], "| backup:", res["backup"] or "-")
        if res["file"] != res["active"]:
            print("  note: the app reads", res["active"], "- an uploaded Raw file takes precedence")
        return 0
    if cmd == "confirm-rates":
        from src.domain import confirmed_rates

        if len(rest) < 2:
            print('usage: confirm-rates SOURCE_ID "your name" ["evidence, e.g. page checked 2026-12-09"]')
            return 1
        meta = confirmed_rates.confirm(rest[0], rest[1], " ".join(rest[2:]))
        print(f"{rest[0]}: confirmed on {meta['confirmed_on']} by {meta['confirmed_by']} - valid for {S.CONFIRMED_MAX_AGE_DAYS} day(s)")
        return 0
    if cmd == "daily-report":
        from src.tools import daily_report

        day = next((a for a in rest if a[:2] == "20"), None)
        res = daily_report.build(day=day)
        print("Daily report:", res["html"])
        if "--send" in rest:
            print("Sent to", daily_report.send(res))
        return 0
    if cmd == "export-raw":
        from src.tools import export_raw

        res = export_raw.build()
        print(f"Raw data of every bank ({res['banks']} banks, {res['rows']} rates): {res['workbook']}")
        print("  CSV:", res["csv"])
        print(res["summary"].to_string(index=False))
        return 0
    if cmd == "export-matrix":
        from src.tools import export_matrix

        res = export_matrix.build(rest[0] if rest else None)
        print(f"Standardized rate matrix of every bank ({res['sheets']} sheets): {res['workbook']}")
        print("  ", res["note"])
        print(res["summary"].to_string(index=False))
        return 0
    if cmd == "approve" and rest:
        rid = rest[0]
        if rid == "latest":
            runs = svc.store.list_runs(1)
            rid = runs.run_id.iloc[0] if len(runs) and runs.status.iloc[0] == "pending_review" else None
            if not rid:
                print("nothing is waiting for review: the newest run is", runs.status.iloc[0] if len(runs) else "missing")
                return 1
        for why in (svc.store.get_run(rid) or {}).get("reasons") or []:
            print("  reviewed:", why)
        svc.approve(rid)
        print("published", rid)
        return 0
    if cmd == "import-history" and rest:
        days = svc.import_history(" ".join(rest))
        print("added stored days:", ", ".join(days) or "none (every day is already here)")
        print("stored days now:", ", ".join(d["date"] for d in svc.store.snapshot_days()))
        return 0
    if cmd == "ask" and rest:
        a = svc.ask(" ".join(rest))
        print(a.text, "\n\n[grounded]" if a.grounded else f"\n\n[UNVERIFIED figures: {a.unverified}]")
        return 0
    if cmd == "check-all":
        from src.agent.parallel import ParallelCollector
        from src.agent.state import Trace
        from src.tools.browser import BrowserManager

        workers = int(rest[0]) if rest else None
        pc = ParallelCollector(
            svc.llm, svc.store, Trace("probe", None, lambda e: print("  ", e.text)), S.STAGING_DIR, browser_factory=BrowserManager, workers=workers
        )
        b = BrowserManager()
        try:
            out = pc.probe(svc.sources(), browser=b)
        finally:
            b.close()
        print(f"\n{'source':26}{'bank':24}{'kind':8}{'result':10}{'tables':8}{'date on page':14}{'sec':6} note")
        for s in svc.sources():
            r = out[s.id]
            print(
                f"{r['id']:26}{r['bank'][:22]:24}{r['kind']:8}{'OK' if r['ok'] else 'PROBLEM':10}{r['tables']:<8}{r['effective']:14}{r['seconds']:<6} {r['error']}"
            )
        print(
            f"\n{sum(r['ok'] for r in out.values())}/{len(out)} sources opened with at least one table. For each PROBLEM: check the URL in a browser, then update config/banks.yaml."
        )
        return 0
    if cmd == "check" and rest:
        from src.domain.layout import preview, suggest_layout
        from src.tools.acquire import SourceSession
        from src.tools.browser import BrowserManager

        src = next((s for s in svc.sources() if s.id == rest[0]), None)
        if not src:
            sys.exit(f"unknown source id. Available: {[s.id for s in svc.sources()]}")
        b = BrowserManager()
        try:
            sess = SourceSession(src, b)
            print(sess.open())
            for i, t in enumerate(sess.tables):
                s = suggest_layout(t)
                print(f"\n--- table {i} shape={t.shape} suggested={'yes (score ' + str(s['_score']) + ')' if s else 'no'}")
                for row in preview(t, 4, 6):
                    print("   ", row)
            sess.close()
        finally:
            b.close()
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())
