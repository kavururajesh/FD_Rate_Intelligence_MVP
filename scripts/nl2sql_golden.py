"""Measures the question engine on evals/nl2sql_golden.yaml, using the Raw workbook and whatever AI engine is configured.
Decide whether to switch on AI-written SQL (NL2SQL_GENERATED_SQL=true) from this report. Exit code 1 if any case fails.
  python scripts/nl2sql_golden.py [--mode raw|live]"""

import argparse
import sys
import tempfile
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.config import settings as S  # noqa: E402
from src.domain import raw_workbook  # noqa: E402
from src.llm.factory import get_llm  # noqa: E402
from src.nl2sql import datasets  # noqa: E402
from src.nl2sql.engine import Engine  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="raw", choices=["raw", "live"])
    a = ap.parse_args()
    S.NL2SQL_AUDIT_FILE = Path(tempfile.mkdtemp()) / "golden_audit.jsonl"
    S.NL2SQL_PER_MINUTE = 10_000
    if a.mode == "raw":
        df = raw_workbook.load()[1]
    else:
        from src.datastore.files import FileStore
        from src.memory.store import Store
        from src.service import FDService

        rid, df, _ = FDService(Store(S.DATA_DIR / "memory.db"), get_llm(), FileStore(S.DATA_DIR)).data(None, "live")
        if df is None or df.empty:
            sys.exit("no live data yet - run a refresh first")
    tables = datasets.build(df)
    llm = get_llm()
    online = not getattr(llm, "is_offline", True)
    eng = Engine(llm)
    cases = yaml.safe_load((S.ROOT / "evals" / "nl2sql_golden.yaml").read_text(encoding="utf-8"))
    ran = failed = skipped = bad_runs = 0
    print(
        f"AI engine: {'online (' + getattr(llm, 'name', '?') + ')' if online else 'offline - AI-only cases are skipped'}; AI-written SQL flag: {S.NL2SQL_GENERATED_SQL}\n"
    )
    for c in cases:
        if c.get("needs_llm") and not online:
            skipped += 1
            print(f"SKIP  {c['q']}")
            continue
        out = eng.ask(c["q"], tables, "golden")
        tiers = c["expect_tier"] if isinstance(c["expect_tier"], list) else [c["expect_tier"]]
        problems = []
        if out["tier"] not in tiers:
            problems.append(f"tier {out['tier']} not in {tiers}")
        if len(out["rows"]) < c.get("min_rows", 0):
            problems.append(f"{len(out['rows'])} rows < {c['min_rows']}")
        miss = [m for m in c.get("must_have", []) if m not in out["columns"]]
        if miss:
            problems.append(f"missing columns {miss}")
        if c.get("check_sql") == "no_sql" and (out["sql"] or out["rows"]):
            problems.append("something ran but nothing should have")
            bad_runs += 1
        ran += 1
        failed += bool(problems)
        print(("FAIL  " if problems else "PASS  ") + c["q"] + (f"   <- {'; '.join(problems)}" if problems else f"   [{out['tier']}, {out['ms']} ms]"))
    print(f"\n{ran - failed}/{ran} passed, {skipped} skipped. Requests that should have run nothing but did: {bad_runs}.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
