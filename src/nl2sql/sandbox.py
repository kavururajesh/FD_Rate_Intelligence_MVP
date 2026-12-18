"""Runs checked SQL in a throw-away in-memory DuckDB that holds ONLY the approved views for this one request.
After the data is loaded the connection is locked: no file or network access, no extensions, settings cannot be changed,
memory is capped and a timer interrupts any query that runs too long."""

import os
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass

import duckdb
import pandas as pd

from src.config import settings as S


class QueryFailed(Exception):
    """Execution failed; the message is short and safe to show (no paths, no stack)."""


@dataclass
class Result:
    columns: list[str]
    rows: list[list]
    truncated: bool
    ms: int


def _open(tables: dict[str, pd.DataFrame], folder: str) -> duckdb.DuckDBPyConnection:
    """The views are written to a private temporary database, which is then re-opened READ-ONLY: even a query that got past every check cannot change data."""
    path = os.path.join(folder, "views.duckdb")
    w = duckdb.connect(path)
    for name, df in tables.items():
        w.register("_src", df)
        w.execute(f'CREATE TABLE "{name}" AS SELECT * FROM _src')
        w.unregister("_src")
    w.close()
    con = duckdb.connect(path, read_only=True)
    con.execute(f"SET memory_limit='{int(S.NL2SQL_MEMORY_MB)}MB'")
    con.execute("SET threads=2")
    con.execute("SET autoinstall_known_extensions=false")
    con.execute("SET autoload_known_extensions=false")
    con.execute("SET enable_external_access=false")
    con.execute("SET lock_configuration=true")  # nothing can be switched back on after this line
    return con


def run(tables: dict[str, pd.DataFrame], sql: str, params: dict[str, object] = None, timeout_s: float = None, max_rows: int = None) -> Result:
    timeout_s, max_rows = timeout_s or S.NL2SQL_TIMEOUT_S, max_rows or S.NL2SQL_MAX_ROWS
    folder = tempfile.mkdtemp(prefix="nl2sql_")
    con = _open(tables, folder)
    timer = threading.Timer(timeout_s, con.interrupt)
    t0 = time.time()
    try:
        timer.start()
        cur = con.execute(sql, params or {})
        rows = cur.fetchmany(max_rows + 1)
        cols = [d[0] for d in cur.description]
    except duckdb.InterruptException:
        raise QueryFailed(f"the query took longer than {timeout_s:g} seconds and was stopped") from None
    except duckdb.Error as e:
        raise QueryFailed(str(e).splitlines()[0][:200]) from e
    finally:
        timer.cancel()
        con.close()
        shutil.rmtree(folder, ignore_errors=True)
    clean = [[None if (isinstance(v, float) and v != v) else (v.item() if hasattr(v, "item") else v) for v in r] for r in rows[:max_rows]]
    return Result(cols, clean, len(rows) > max_rows, int((time.time() - t0) * 1000))
