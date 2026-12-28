"""Long-term memory (SQLite): datasets per run, per-source results + evidence, layout specs, agent traces."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from src.config.settings import DB_PATH, KEEP_RUNS, SNAPSHOT_RETENTION_DAYS
from src.domain.schema import COLUMNS
from src.utils.helpers import dumps, now_iso

# Data model (plain SQL that SQLite and PostgreSQL both accept - only the column types would be renamed on a move):
#   runs              one row per refresh run (= extraction): run_id, created (extraction time), status, review notes
#   rates             the standard FD rate rows of every run, never overwritten: one table for today AND history
#   daily_snapshots   one approved snapshot per calendar day: snapshot_id, snapshot_date, run_id -> the dashboard reads "latest" or "a chosen day" from here
#   source_results    per run and bank: did the read work, by which method (source status)
#   source_documents  per run and bank: the page / PDF the rates came from, with a content hash
#   validation_results per run: every check message (error, warning, review reason)
RATES_TABLE = """
CREATE TABLE IF NOT EXISTS rates(
  run_id TEXT NOT NULL, source_id TEXT NOT NULL, bank TEXT NOT NULL, product TEXT NOT NULL, series TEXT NOT NULL, status TEXT NOT NULL, effective TEXT,
  amt_label TEXT, tenor_label TEXT, amt_lo REAL NOT NULL, amt_hi REAL NOT NULL, d_lo INTEGER NOT NULL, d_hi INTEGER NOT NULL, rate REAL NOT NULL,
  CHECK (rate >= 0 AND rate <= 25), CHECK (amt_lo >= 0 AND amt_lo < amt_hi), CHECK (d_lo >= 0 AND d_lo <= d_hi)
)
"""
SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(run_id TEXT PRIMARY KEY, created TEXT, status TEXT, mode TEXT, reasons TEXT, qa TEXT, brief TEXT, decided_by TEXT, decided_at TEXT);
CREATE INDEX IF NOT EXISTS idx_runs_status_created ON runs(status, created);
CREATE TABLE IF NOT EXISTS daily_snapshots(
  snapshot_id TEXT PRIMARY KEY, snapshot_date TEXT NOT NULL UNIQUE, run_id TEXT NOT NULL, published_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'approved' CHECK (status IN ('approved', 'withdrawn'))
);
CREATE TABLE IF NOT EXISTS source_results(run_id TEXT, source_id TEXT, ok INTEGER, method TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS source_documents(run_id TEXT NOT NULL, source_id TEXT NOT NULL, url TEXT, doc_type TEXT, fetched_at TEXT, sha256 TEXT);
CREATE INDEX IF NOT EXISTS idx_docs_run ON source_documents(run_id, source_id);
CREATE TABLE IF NOT EXISTS validation_results(run_id TEXT NOT NULL, level TEXT NOT NULL CHECK (level IN ('error', 'warning', 'review')), message TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_validation_run ON validation_results(run_id);
CREATE INDEX IF NOT EXISTS idx_results_run ON source_results(run_id, source_id);
CREATE TABLE IF NOT EXISTS specs(id INTEGER PRIMARY KEY AUTOINCREMENT, source_id TEXT, spec TEXT, origin TEXT, run_id TEXT, created TEXT, approved INTEGER DEFAULT 0, approved_at TEXT);
CREATE TABLE IF NOT EXISTS traces(id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, ts TEXT, agent TEXT, kind TEXT, text TEXT, data TEXT);
CREATE INDEX IF NOT EXISTS idx_traces_run ON traces(run_id);
"""


class Store:
    def __init__(self, path=None):
        self.path = Path(path or DB_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._conn()) as con, con:
            con.executescript(SCHEMA)
            self._upgrade_rates(con)
            self._sync_snapshots(con)

    @staticmethod
    def _upgrade_rates(con):
        """Creates the rates table with its checks and indexes. A database made before the checks existed is rebuilt once, keeping every valid row."""
        old = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='rates'").fetchone()
        if old and "CHECK" not in (old["sql"] or ""):
            con.execute("ALTER TABLE rates RENAME TO rates_old")
            con.execute("DROP INDEX IF EXISTS idx_rates_run")
            con.executescript(RATES_TABLE)
            cols = "run_id,source_id,bank,product,series,status,effective,amt_label,tenor_label,amt_lo,amt_hi,d_lo,d_hi,rate"
            con.execute(  # rows that break a check cannot be kept; there should be none
                f"INSERT INTO rates({cols}) SELECT {cols} FROM rates_old WHERE rate BETWEEN 0 AND 25 AND amt_lo >= 0 AND amt_lo < amt_hi AND d_lo >= 0 AND d_lo <= d_hi"
            )
            con.execute("DROP TABLE rates_old")
        else:
            con.executescript(RATES_TABLE)
        con.execute("CREATE INDEX IF NOT EXISTS idx_rates_run_source ON rates(run_id, source_id)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_rates_series ON rates(series, run_id)")

    @staticmethod
    def _sync_snapshots(con):
        """daily_snapshots = for each calendar day, the LAST published run of that day. Rebuilt from runs, so it can never disagree with them."""
        rows = con.execute("SELECT run_id, created FROM runs WHERE status='published' ORDER BY created ASC").fetchall()
        by_day = {str(r["created"])[:10]: r for r in rows}
        con.execute("DELETE FROM daily_snapshots")
        for day, r in by_day.items():
            con.execute(
                "INSERT INTO daily_snapshots(snapshot_id, snapshot_date, run_id, published_at, status) VALUES(?,?,?,?, 'approved')",
                ("SNAP-" + day.replace("-", ""), day, r["run_id"], r["created"]),
            )

    def _conn(self):
        con = sqlite3.connect(self.path, timeout=30)
        con.row_factory = sqlite3.Row
        return con

    # ------------- runs -------------
    def save_run(self, run_id, status, mode, df, source_results, reasons=None, qa=None, brief=None):
        with closing(self._conn()) as con, con:
            con.execute(
                "INSERT OR REPLACE INTO runs(run_id,created,status,mode,reasons,qa,brief) VALUES(?,?,?,?,?,?,?)",
                (run_id, now_iso(), status, mode, dumps(reasons or []), dumps(qa or {}), brief),
            )
            con.execute("DELETE FROM rates WHERE run_id=?", (run_id,))
            con.execute("DELETE FROM source_results WHERE run_id=?", (run_id,))
            if df is not None and len(df):
                df[COLUMNS].assign(run_id=run_id).to_sql("rates", con, if_exists="append", index=False)
            con.execute("DELETE FROM source_documents WHERE run_id=?", (run_id,))
            con.execute("DELETE FROM validation_results WHERE run_id=?", (run_id,))
            for r in source_results:
                con.execute(
                    "INSERT INTO source_results(run_id,source_id,ok,method,detail) VALUES(?,?,?,?,?)",
                    (run_id, r["source_id"], int(r["ok"]), r["method"], dumps(r.get("detail", {}))),
                )
                d = r.get("detail") or {}
                doc = d.get("url") or d.get("file") or (d.get("evidence") or {}).get("url") if isinstance(d, dict) else None
                if doc:
                    con.execute(
                        "INSERT INTO source_documents(run_id,source_id,url,doc_type,fetched_at,sha256) VALUES(?,?,?,?,?,?)",
                        (run_id, r["source_id"], str(doc), r.get("method"), now_iso(), d.get("sha256")),
                    )
            for level, items in (("error", (qa or {}).get("errors")), ("warning", (qa or {}).get("warnings")), ("review", reasons)):
                for msg in items or []:
                    con.execute("INSERT INTO validation_results(run_id,level,message) VALUES(?,?,?)", (run_id, level, str(msg)))
            self._sync_snapshots(con)
        self.prune()

    def get_run(self, run_id):
        with closing(self._conn()) as con:
            row = con.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                return None
            run = dict(row)
            for k in ("reasons", "qa"):
                run[k] = json.loads(run[k] or "null")
            run["sources"] = [dict(r, detail=json.loads(r["detail"] or "{}")) for r in con.execute("SELECT * FROM source_results WHERE run_id=?", (run_id,))]
            return run

    def list_runs(self, limit=30):
        with closing(self._conn()) as con:
            return pd.read_sql("SELECT run_id, created, status, mode, decided_by, decided_at FROM runs ORDER BY created DESC LIMIT ?", con, params=[limit])

    def load_rates(self, run_id):
        with closing(self._conn()) as con:
            df = pd.read_sql("SELECT * FROM rates WHERE run_id=?", con, params=[run_id])
        return df.drop(columns="run_id")

    def published_ids(self):
        with closing(self._conn()) as con:
            return [r["run_id"] for r in con.execute("SELECT run_id FROM runs WHERE status='published' ORDER BY created DESC")]

    def published(self, offset=0):
        """(run_id, rates DataFrame) of the offset-th latest published run, or (None, None)."""
        ids = self.published_ids()
        if len(ids) <= offset:
            return None, None
        return ids[offset], self.load_rates(ids[offset])

    def set_status(self, run_id, status, by="system"):
        with closing(self._conn()) as con, con:
            con.execute("UPDATE runs SET status=?, decided_by=?, decided_at=? WHERE run_id=?", (status, by, now_iso(), run_id))
            self._sync_snapshots(con)

    def supersede_pending(self, except_run):
        """A newer dataset went live: older runs still waiting for review can no longer be approved."""
        with closing(self._conn()) as con, con:
            con.execute("UPDATE runs SET status='superseded' WHERE status IN ('pending_review') AND run_id<>?", (except_run,))

    def history(self, limit=60):
        """[(run_id, created, DataFrame)] of published runs, oldest first - for trend charts."""
        ids = self.published_ids()[:limit][::-1]
        with closing(self._conn()) as con:
            created = {r["run_id"]: r["created"] for r in con.execute("SELECT run_id, created FROM runs")}
        return [(i, created.get(i), self.load_rates(i)) for i in ids]

    def snapshot_days(self):
        """The daily snapshots: [{date, run_id, created, snapshot_id}], newest first - one approved run per calendar day.
        Added to, never overwritten: a day's snapshot stays until the retention period (SNAPSHOT_RETENTION_DAYS) says otherwise."""
        with closing(self._conn()) as con, con:
            self._sync_snapshots(con)  # runs can be changed from outside (status, date): the table is always brought up to date before it is read
            rows = con.execute("SELECT snapshot_id, snapshot_date, run_id, published_at FROM daily_snapshots WHERE status='approved' ORDER BY snapshot_date DESC").fetchall()
        return [dict(date=r["snapshot_date"], run_id=r["run_id"], created=r["published_at"], snapshot_id=r["snapshot_id"]) for r in rows]

    def snapshot_on(self, day: str):
        """(run_id, rates) of the approved snapshot of one calendar day, or (None, None). Exactly that day - never a neighbour."""
        for d in self.snapshot_days():
            if d["date"] == day:
                return d["run_id"], self.load_rates(d["run_id"])
        return None, None

    def rate_history(self, since: str | None = None, until: str | None = None, limit: int = 400) -> pd.DataFrame:
        """Every stored snapshot's standard rows in one table with a snapshot_date column - the basis of every date-wise comparison."""
        days = [d for d in self.snapshot_days() if (not since or d["date"] >= since) and (not until or d["date"] <= until)][:limit]
        frames = [self.load_rates(d["run_id"]).assign(snapshot_date=d["date"], snapshot_id=d["snapshot_id"]) for d in days]
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=COLUMNS + ["snapshot_date", "snapshot_id"])

    def import_days(self, other: str | Path) -> list[dict]:
        """Adds the stored days of another copy of this database (for example from a second laptop) that are missing here.
        A day that already exists here is left exactly as it is; nothing is overwritten or deleted. Returns the days added, oldest first."""
        other = Path(other)
        if not other.is_file():
            raise FileNotFoundError(f"no database at {other}")
        if other.resolve() == self.path.resolve():
            raise ValueError("that is this application's own database")
        src, have, added = Store(other), {d["date"] for d in self.snapshot_days()}, []
        for d in reversed(src.snapshot_days()):
            if d["date"] in have or self.get_run(d["run_id"]):
                continue
            run = src.get_run(d["run_id"])
            self.save_run(run["run_id"], "published", run["mode"], src.load_rates(d["run_id"]), run["sources"], run["reasons"], run["qa"], run["brief"])
            with closing(self._conn()) as con, con:  # keep the real day and who approved it
                con.execute("UPDATE runs SET created=?, decided_by=?, decided_at=? WHERE run_id=?", (run["created"], run["decided_by"], run["decided_at"], run["run_id"]))
                self._sync_snapshots(con)
            added.append(d)
        return added

    def prune(self, keep=KEEP_RUNS, retention_days=None):
        """Drops old working runs (blocked / rejected / duplicates of the same day) but NEVER a day's approved snapshot.
        Snapshots older than SNAPSHOT_RETENTION_DAYS (default 30; 0 = keep for ever) are removed, except the newest published one."""
        retention_days = SNAPSHOT_RETENTION_DAYS if retention_days is None else retention_days
        with closing(self._conn()) as con, con:
            if retention_days and retention_days > 0:
                limit = (datetime.now() - timedelta(days=retention_days)).date().isoformat()
                newest = con.execute("SELECT run_id FROM runs WHERE status='published' ORDER BY created DESC LIMIT 1").fetchone()
                con.execute(  # every run of an old day, but never the newest published one (it is what the screens show)
                    "UPDATE runs SET status='expired' WHERE status='published' AND substr(created, 1, 10) < ? AND run_id <> ?",
                    (limit, newest[0] if newest else ""),
                )
                self._sync_snapshots(con)
            ids = [r["run_id"] for r in con.execute("SELECT run_id FROM runs ORDER BY created DESC")]
            keep_ids = set(ids[:keep]) | {r["run_id"] for r in con.execute("SELECT run_id FROM daily_snapshots")}
            for rid in ids:
                if rid not in keep_ids:
                    for tbl in ("runs", "rates", "source_results", "source_documents", "validation_results", "traces"):
                        con.execute(f"DELETE FROM {tbl} WHERE run_id=?", (rid,))

    # ------------- layout specs -------------
    def save_spec(self, source_id, spec, origin, run_id, approved=False):
        with closing(self._conn()) as con, con:
            con.execute(
                "INSERT INTO specs(source_id,spec,origin,run_id,created,approved,approved_at) VALUES(?,?,?,?,?,?,?)",
                (source_id, json.dumps(spec), origin, run_id, now_iso(), int(approved), now_iso() if approved else None),
            )

    def get_spec(self, source_id):
        """Latest APPROVED layout spec for a source, or None."""
        with closing(self._conn()) as con:
            row = con.execute("SELECT spec FROM specs WHERE source_id=? AND approved=1 ORDER BY id DESC LIMIT 1", (source_id,)).fetchone()
        return json.loads(row["spec"]) if row else None

    def approve_specs(self, run_id):
        with closing(self._conn()) as con, con:
            con.execute("UPDATE specs SET approved=1, approved_at=? WHERE run_id=? AND approved=0", (now_iso(), run_id))

    # ------------- traces -------------
    def add_trace(self, run_id, agent, kind, text, data=None):
        with closing(self._conn()) as con, con:
            con.execute(
                "INSERT INTO traces(run_id,ts,agent,kind,text,data) VALUES(?,?,?,?,?,?)",
                (run_id, now_iso(), agent, kind, text, dumps(data) if data is not None else None),
            )
