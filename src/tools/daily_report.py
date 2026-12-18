"""The daily e-mail report: one self-contained HTML page (plus a plain-text copy) built from the latest approved snapshot.

    python -m src.main daily-report            ->  exports/daily_report_<date>/FD_Rate_Daily_Report_<date>.html (+ .txt)
    python -m src.main daily-report --send     ->  the same, and e-mailed to REPORT_TO (needs the SMTP_* settings in .env)

It only reads stored data - every number comes from the same code as the dashboard (src/domain/market.py), so the mail and the
screen can never disagree. The page uses tables and inline styles only (no scripts, no external images), so Outlook, Gmail and a
browser show it the same way."""

from __future__ import annotations

import html
import smtplib
from datetime import date
from email.message import EmailMessage
from pathlib import Path

import pandas as pd

from src.config import settings as S
from src.memory.store import Store
from src.nl2sql import datasets

GREEN, INK, MUTED, LINE = "#1F6B45", "#1B2A3A", "#6B7A89", "#E3E8EE"
CHIP = {"Leader": ("#E3F4E8", "#1B7A3E"), "Competitive": ("#FFF3D6", "#9A6A00"), "Lagging": ("#FBE4E4", "#B3261E"), "Not comparable": ("#EEF1F4", "#6B7A89")}
# the amounts (Rs crore, one per kind of deposit size) and tenors (days, one per period band) shown in the tables
AMOUNTS = [(4.25, "₹3–5 Cr"), (11.5, "₹10–12.5 Cr"), (22.5, "₹20–25 Cr"), (175.0, "₹100 Cr+")]
TENORS = [(66, "31–90 days"), (135, "91–180 days"), (300, "241 days–<1 yr"), (450, "1–<2 years")]


def _esc(x) -> str:
    return html.escape("" if x is None else str(x))


def _num(v, nd=2, suffix="") -> str:
    return "–" if v is None or (isinstance(v, float) and v != v) else f"{v:.{nd}f}".rstrip("0").rstrip(".") + suffix


def _chip(pos: str) -> str:
    bg, fg = CHIP.get(pos, CHIP["Not comparable"])
    return f'<span style="background:{bg};color:{fg};padding:2px 8px;border-radius:10px;font-size:12px;font-weight:600">{_esc(pos)}</span>'


def _td(content, align="left", bold=False, color=INK, bg=None) -> str:
    st = f"padding:7px 10px;border-bottom:1px solid {LINE};text-align:{align};color:{color};font-size:13px;" + ("font-weight:700;" if bold else "") + (f"background:{bg};" if bg else "")
    return f'<td style="{st}">{content}</td>'


def _th(content, align="left") -> str:
    return f'<th style="padding:8px 10px;background:{GREEN};color:#fff;font-size:12px;text-align:{align};font-weight:600">{_esc(content)}</th>'


def _bars(rows: list[tuple[str, float, bool]]) -> str:
    """Horizontal bars as table cells (works in every mail program): (label, rate, is_sberbank)."""
    top = max((r for _, r, _ in rows), default=1) or 1
    out = []
    for name, rate, sber in rows:
        w = max(2, int(round(100 * rate / top)))
        col = GREEN if sber else "#9FB3C8"
        out.append(
            f'<tr><td style="padding:3px 8px 3px 0;font-size:12px;color:{INK};width:130px;{"font-weight:700;" if sber else ""}">{_esc(name)}</td>'
            f'<td style="padding:3px 0"><table cellspacing="0" cellpadding="0" style="width:100%"><tr>'
            f'<td style="width:{w}%;background:{col};height:14px;font-size:1px;line-height:14px;border-radius:3px">&nbsp;</td>'
            f'<td style="padding-left:8px;font-size:12px;color:{INK};{"font-weight:700;" if sber else ""}white-space:nowrap">{rate:g}%</td><td></td></tr></table></td></tr>'
        )
    return '<table cellspacing="0" cellpadding="0" style="width:100%">' + "".join(out) + "</table>"


def _section(title: str, body: str, note: str = "") -> str:
    return (
        f'<tr><td style="padding:22px 28px 0"><div style="font-size:16px;font-weight:700;color:{INK};border-left:4px solid {GREEN};padding-left:10px">{_esc(title)}</div>'
        + (f'<div style="font-size:12px;color:{MUTED};margin:4px 0 0 14px">{_esc(note)}</div>' if note else "")
        + f'<div style="margin-top:10px">{body}</div></td></tr>'
    )


def _kpi(label: str, value: str, sub: str = "") -> str:
    return (
        f'<td style="width:25%;padding:0 6px"><div style="background:#F4F8F5;border:1px solid {LINE};border-radius:8px;padding:12px 14px">'
        f'<div style="font-size:11px;color:{MUTED};text-transform:uppercase;letter-spacing:.5px">{_esc(label)}</div>'
        f'<div style="font-size:24px;font-weight:700;color:{INK};margin-top:2px">{value}</div>'
        f'<div style="font-size:12px;color:{MUTED}">{_esc(sub)}</div></div></td>'
    )


def gather(store: Store | None = None, day: str | None = None) -> dict:
    """Everything the report shows, as plain data (so it can be tested without HTML)."""
    store = store or Store()
    days = store.snapshot_days()
    if not days:
        raise RuntimeError("no approved snapshot is stored yet - run a refresh and approve it first")
    cur = next((d for d in days if d["date"] == day), None) if day else days[0]
    if cur is None:
        raise RuntimeError(f"no approved snapshot for {day}; stored days: {', '.join(d['date'] for d in days[:10])}")
    older = [d for d in days if d["date"] < cur["date"]]
    prev = older[0] if older else None
    df = store.load_rates(cur["run_id"])
    run = store.get_run(cur["run_id"]) or {}
    snaps = [(cur["date"], cur["run_id"], df)] + ([(prev["date"], prev["run_id"], store.load_rates(prev["run_id"]))] if prev else [])
    tables = datasets.build(df, extra_amounts=[a for a, _ in AMOUNTS], snapshots=sorted(snaps))
    scen = tables["scenarios"]
    grid = scen[scen.amount_cr.isin([a for a, _ in AMOUNTS]) & scen.tenor_days.isin([t for t, _ in TENORS])]
    allpos = scen[scen.position.isin(["Leader", "Competitive", "Lagging"])]
    changes = _changes(df, store.load_rates(prev["run_id"]), prev["date"], cur["date"]) if prev else None
    banks = tables["bank_rates"]
    return dict(
        date=cur["date"], snapshot_id=cur["snapshot_id"], run_id=cur["run_id"], extracted_at=cur["created"], prev=prev, run=run,
        banks=sorted(set(df.bank)), n_rates=len(df), grid=grid, positions=allpos.position.value_counts().to_dict(), n_scenarios=len(allpos),
        median_gap=float(allpos.gap_to_median_bps.median()) if len(allpos) else None, changes=changes,
        sources=_sources(store, cur["run_id"], df), bank_rates=banks, stored_days=len(days),
    )


def _changes(cur_df: pd.DataFrame, prev_df: pd.DataFrame, prev_date: str, cur_date: str) -> dict:
    """Rate moves between the two latest snapshots, at the report's amounts and tenors (same picking rules as the dashboard)."""
    amounts, tenors = [a for a, _ in AMOUNTS], [t for t, _ in TENORS]
    h = datasets.history_view([(prev_date, "prev", prev_df), (cur_date, "cur", cur_df)], amounts, tenors)
    a = h[h.snapshot_date == prev_date].set_index(["bank", "amount_cr", "tenor_days"]).rate_pct
    b = h[h.snapshot_date == cur_date].set_index(["bank", "amount_cr", "tenor_days"]).rate_pct
    both = pd.concat([a.rename("was"), b.rename("now")], axis=1).dropna().reset_index()
    both["change"] = (both.now - both.was).round(2)
    moved = both[both.change != 0].copy()
    moved["abs"] = moved.change.abs()
    return dict(compared=len(both), moved=moved.sort_values(["abs", "bank"], ascending=[False, True]).head(10), up=int((moved.change > 0).sum()), down=int((moved.change < 0).sum()))


def _sources(store: Store, run_id: str, df: pd.DataFrame) -> list[dict]:
    """One line per bank: was it read today, and how old are its rates."""
    status = df.groupby("bank").status.agg(lambda s: "stale" if (s == "stale").all() else "proxy" if (s == "proxy").any() else "current")
    eff = df.groupby("bank").effective.max()
    run = store.get_run(run_id) or {}
    owner = df.drop_duplicates("source_id").set_index("source_id").bank.to_dict()
    failed = {owner.get(s["source_id"]) for s in run.get("sources", []) if not s["ok"]}  # banks whose page could not be read in this run
    out = []
    for bank in sorted(status.index):
        st = status[bank]
        out.append(dict(bank=bank, status=st, effective=eff.get(bank, ""), read_today=bank not in failed and st != "stale", confirmed=bank in failed and st == "current"))
    return out


def render(data: dict) -> str:
    d = data
    pos = d["positions"]
    n = max(d["n_scenarios"], 1)
    lead, comp, lag = (pos.get(k, 0) for k in ("Leader", "Competitive", "Lagging"))
    qa = (d["run"].get("qa") or {}) if isinstance(d["run"], dict) else {}
    needs = [s for s in d["sources"] if s["status"] != "current" or not s["read_today"]]
    verdict = "All banks read today" if not needs else f"{len(needs)} bank{'s' if len(needs) > 1 else ''} need attention"
    parts = []
    # headline numbers
    kpis = (
        _kpi("Banks in today's data", str(len(d["banks"])), f"{d['n_rates']:,} rates · snapshot {d['snapshot_id']}")
        + _kpi("Sberbank leads", f"{round(100 * lead / n)}%", f"{lead} of {n} amount × tenor points")
        + _kpi("Sberbank lags", f"{round(100 * lag / n)}%", f"{lag} points more than 0.25 pp below the peer median")
        + _kpi("Median gap to peers", _num(d["median_gap"], 0, " bps"), "negative = Sberbank pays less")
    )
    parts.append(f'<tr><td style="padding:18px 22px 0"><table cellspacing="0" cellpadding="0" style="width:100%"><tr>{kpis}</tr></table></td></tr>')
    # position table
    g = d["grid"]
    rows = []
    for amt, alabel in AMOUNTS:
        for ten, tlabel in TENORS:
            r = g[(g.amount_cr == amt) & (g.tenor_days == ten)]
            if r.empty:
                continue
            r = r.iloc[0]
            gap = r.gap_to_best_bps
            rows.append(
                "<tr>" + _td(_esc(alabel), bold=True) + _td(_esc(tlabel))
                + _td(_num(r.sberbank_rate_pct, 2, "%"), "right", True, GREEN) + _td(_num(r.peer_median_pct, 2, "%"), "right")
                + _td(f"{_num(r.peer_max_pct, 2, '%')} <span style='color:{MUTED}'>{_esc(r.best_peer_bank)}</span>", "right")
                + _td(_num(gap, 0, " bps"), "right", color="#B3261E" if gap is not None and gap < 0 else INK)
                + _td(f"{int(r.sberbank_rank)} of {int(r.banks_ranked)}" if r.sberbank_rank == r.sberbank_rank else "–", "center") + _td(_chip(r.position), "center") + "</tr>"
            )
    head = "".join(_th(h, a) for h, a in (("Deposit size", "left"), ("Period", "left"), ("Sberbank", "right"), ("Peer median", "right"), ("Best peer", "right"), ("Gap to best", "right"), ("Rank", "center"), ("Position", "center")))
    parts.append(_section("Where Sberbank stands today", f'<table cellspacing="0" cellpadding="0" style="width:100%;border:1px solid {LINE};border-collapse:collapse"><tr>{head}</tr>{"".join(rows)}</table>', "Rate % p.a.; callable deposits, official corporate rates. Gap = Sberbank minus the best peer (basis points)."))
    # bars at one amount and tenor
    bk = d["bank_rates"]
    sel = bk[(bk.amount_cr == 11.5) & (bk.tenor_days == 300) & bk.rate_pct.notna()].sort_values("rate_pct", ascending=False)
    if len(sel):
        every = [(b, float(r), b == "Sberbank") for b, r in zip(sel.bank, sel.rate_pct)]
        bars = _bars(every[:11] + [x for x in every[11:] if x[2]])  # the top banks, and Sberbank wherever it ranks
        parts.append(_section("Every bank at ₹10–12.5 Cr for 241 days–<1 year", bars, "Highest rate first; Sberbank in green wherever it ranks."))
    # changes
    ch = d["changes"]
    if ch is None:
        body = f'<div style="font-size:13px;color:{MUTED}">This is the first stored snapshot, so there is nothing earlier to compare with. Changes appear from the next approved day.</div>'
    elif ch["moved"].empty:
        body = f'<div style="font-size:13px;color:{INK}">No rate moved since {_esc(d["prev"]["date"])} across {ch["compared"]} bank × amount × period points.</div>'
    else:
        rws = "".join(
            "<tr>" + _td(_esc(r.bank), bold=True) + _td(_esc(dict(AMOUNTS).get(r.amount_cr, r.amount_cr))) + _td(_esc(dict(TENORS).get(int(r.tenor_days), r.tenor_days)))
            + _td(f"{r.was:g}%", "right") + _td(f"{r.now:g}%", "right")
            + _td(f"{r.change:+g} pp", "right", True, GREEN if r.change > 0 else "#B3261E") + "</tr>"
            for r in ch["moved"].itertuples()
        )
        hd = "".join(_th(h, a) for h, a in (("Bank", "left"), ("Deposit size", "left"), ("Period", "left"), ("Was", "right"), ("Now", "right"), ("Change", "right")))
        body = f'<table cellspacing="0" cellpadding="0" style="width:100%;border:1px solid {LINE};border-collapse:collapse"><tr>{hd}</tr>{rws}</table>'
    note = "" if ch is None else f"Compared with the snapshot of {d['prev']['date']}: {ch['up']} rates up, {ch['down']} down (of {ch['compared']} compared). Largest moves shown."
    parts.append(_section("What changed since the last snapshot", body, note))
    # data quality
    rws = "".join(
        "<tr>" + _td(_esc(s["bank"]), bold=True) + _td("Confirmed by business (page not readable)" if s.get("confirmed") else {"current": "Official rate", "proxy": "Proxy table", "stale": "Older rate carried forward"}.get(s["status"], s["status"]))
        + _td(_esc(s["effective"]), "center") + _td("Yes" if s["read_today"] else "No", "center", True, GREEN if s["read_today"] else "#B3261E") + "</tr>"
        for s in d["sources"]
    )
    hd = "".join(_th(h, a) for h, a in (("Bank", "left"), ("Rate type", "left"), ("Rates apply from", "center"), ("Read today", "center")))
    warns = "".join(f'<li style="margin:2px 0">{_esc(w)}</li>' for w in (qa.get("warnings") or [])[:6])
    parts.append(_section("Data quality", f'<table cellspacing="0" cellpadding="0" style="width:100%;border:1px solid {LINE};border-collapse:collapse"><tr>{hd}</tr>{rws}</table>'
                          + (f'<ul style="font-size:12px;color:{MUTED};margin:10px 0 0 18px;padding:0">{warns}</ul>' if warns else ""), verdict))
    body = "".join(parts)
    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>FD Rate Daily Report {_esc(d['date'])}</title></head>"
        f'<body style="margin:0;background:#EEF2F0;font-family:Segoe UI,Calibri,Arial,sans-serif"><table cellspacing="0" cellpadding="0" style="width:100%"><tr><td align="center" style="padding:20px 10px">'
        f'<table cellspacing="0" cellpadding="0" style="width:760px;max-width:100%;background:#fff;border-radius:10px;overflow:hidden;border:1px solid {LINE}">'
        f'<tr><td style="background:{GREEN};padding:22px 28px;color:#fff"><div style="font-size:12px;letter-spacing:1px;text-transform:uppercase;opacity:.85">Sberbank India · Corporate FD rate intelligence</div>'
        f'<div style="font-size:24px;font-weight:700;margin-top:4px">Daily rate report · {_esc(d["date"])}</div>'
        f'<div style="font-size:12px;opacity:.9;margin-top:4px">Snapshot {_esc(d["snapshot_id"])} · extracted {_esc(str(d["extracted_at"]).replace("T", " "))} · {_esc(verdict)}</div></td></tr>'
        + body
        + f'<tr><td style="padding:22px 28px;font-size:11px;color:{MUTED}">Rates are the banks\' published corporate fixed-deposit rates, % p.a. Acceptance of bulk deposits above ₹25 Cr is at each bank\'s discretion. '
        f"Nothing here is averaged or estimated; a bank that could not be read shows its older rate marked as such. {d['stored_days']} daily snapshot(s) stored. Generated automatically.</td></tr>"
        "</table></td></tr></table></body></html>"
    )


def text_copy(d: dict) -> str:
    """Plain-text version for mail programs that do not show HTML."""
    pos, n = d["positions"], max(d["n_scenarios"], 1)
    lines = [
        f"FD rate daily report - {d['date']} (snapshot {d['snapshot_id']})",
        f"{len(d['banks'])} banks, {d['n_rates']:,} rates. Sberbank leads at {pos.get('Leader', 0)} of {n} points, lags at {pos.get('Lagging', 0)}.",
    ]
    for r in d["grid"].itertuples():
        lines.append(f"  {r.amount_band} / {r.tenor_label}: Sberbank {_num(r.sberbank_rate_pct, 2)}%, median {_num(r.peer_median_pct, 2)}%, best {_num(r.peer_max_pct, 2)}% ({r.best_peer_bank}) - {r.position}")
    ch = d["changes"]
    lines.append("No earlier snapshot to compare with." if ch is None else f"Since {d['prev']['date']}: {ch['up']} rates up, {ch['down']} down.")
    return "\n".join(lines)


def build(out_root: Path | None = None, store: Store | None = None, day: str | None = None) -> dict:
    """Writes the HTML and text files; returns their paths and the data."""
    data = gather(store, day)
    stamp = data["date"].replace("-", "")
    folder = Path(out_root or S.ROOT / "exports") / f"daily_report_{stamp}"
    folder.mkdir(parents=True, exist_ok=True)
    page, txt = folder / f"FD_Rate_Daily_Report_{stamp}.html", folder / f"FD_Rate_Daily_Report_{stamp}.txt"
    page.write_text(render(data), encoding="utf-8")
    txt.write_text(text_copy(data), encoding="utf-8")
    return dict(html=str(page), text=str(txt), data=data)


def send(res: dict) -> str:
    """E-mails the report. Settings come from .env (SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, REPORT_FROM, REPORT_TO); nothing is sent without them."""
    need = {k: getattr(S, k) for k in ("SMTP_HOST", "REPORT_FROM", "REPORT_TO")}
    missing = [k for k, v in need.items() if not v]
    if missing:
        raise RuntimeError("cannot send: set " + ", ".join(missing) + " in .env")
    d = res["data"]
    msg = EmailMessage()
    msg["Subject"] = f"FD rate daily report {d['date']} - Sberbank leads at {d['positions'].get('Leader', 0)} of {d['n_scenarios']} points"
    msg["From"], msg["To"] = S.REPORT_FROM, S.REPORT_TO
    msg.set_content(Path(res["text"]).read_text(encoding="utf-8"))
    msg.add_alternative(Path(res["html"]).read_text(encoding="utf-8"), subtype="html")
    with smtplib.SMTP(S.SMTP_HOST, S.SMTP_PORT, timeout=30) as smtp:
        smtp.starttls()
        if S.SMTP_USER:
            smtp.login(S.SMTP_USER, S.SMTP_PASSWORD)
        smtp.send_message(msg)
    return S.REPORT_TO
