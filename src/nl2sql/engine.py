"""The question engine.
Tier 1/2  a reviewed query from config/semantic_layer.yaml, chosen by clear key words, parameters read from the question. No language model.
Tier 3    GigaChat chooses a reviewed query, or writes SQL on the approved views (only when NL2SQL_GENERATED_SQL is on).
Otherwise ask the person to be more specific, or refuse politely. Every SQL string goes through validator.check before it runs, and runs only in sandbox.run.
The sentence the person reads is checked against the returned rows (same figure check as the dashboard Q&A)."""

import json
import re
import time
import uuid
from collections import defaultdict, deque

import pandas as pd

from src.agent.guardrails import unverified_numbers
from src.agent.planner import extract_json
from src.config import settings as S
from src.config.logging_config import get_logger
from src.domain.periods import band_of
from src.nl2sql import audit, charting, sandbox, semantic, validator
from src.nl2sql import params as P
from src.nl2sql.sandbox import QueryFailed
from src.nl2sql.validator import SqlRejected

log = get_logger(__name__)
_HITS = defaultdict(deque)
SHAPE_WORDS = re.compile(
    r"\b(count|how many|number of|average|avg|mean|sum|total|each|per|across|every|all tenors|all amounts|more than|less than|"
    r"above|below|between|at least|at most|over|under|greater|lower than|higher than)\b",
    re.I,
)
ROUTER = (
    "You answer questions about corporate fixed-deposit rates for the Sberbank India relationship-management team. You never answer from memory. "
    "Reply with ONE JSON object and nothing else:\n"
    '  {"action":"tool","id":"<reviewed query id>","params":{"amount":10,"tenor":365,"bank":"HDFC Bank","n":10}}   (only when that reviewed query answers exactly what is asked, with the same filters)\n'
    '  {"action":"sql","sql":"SELECT ..."}   (when no reviewed query answers it exactly, e.g. a filter or count the reviewed queries do not have)\n'
    '  {"action":"clarify","question":"<one short question>"}   (when amount, tenor or bank is unclear)\n'
    '  {"action":"refuse","reason":"<short reason>"}   (not about these rates, or asks to change data)\n'
    "SQL rules: DuckDB dialect, one SELECT only, use ONLY the views and columns listed, no comments, no joins without ON, aggregate or LIMIT large results. "
    "Amounts are Rs crore, tenors are days, gaps are bps."
)
SUMMARY = (
    "Write the answer in simple English, at most 4 short sentences, using ONLY numbers and names in RESULT. Rates are % p.a.; gaps are bps. "
    "If RESULT is empty say that no data matches. Do not give investment advice. "
    "gap_to_sberbank_bps / gap_bps = Sberbank's rate minus that bank's rate: NEGATIVE means the bank pays MORE than Sberbank, positive means it pays less. "
    "QUERY is the SQL that produced RESULT: its WHERE filters (e.g. amount_cr = 10, tenor_days = 365) are already applied, so every row matches them - "
    "never say the data lacks the amount or tenor the question asked for. If the question asked for something QUERY did not compute (e.g. an average), "
    "say in a few words what is shown instead. Never use the words QUERY, RESULT, SQL or row in the answer."
)


def _render(sql: str, values: dict[str, object]) -> str:
    """Put checked parameter values into a reviewed query as literals ($name). Numbers are floats/ints; a bank must already be a known bank name."""

    def lit(m):
        v = values[m.group(1)]
        return "'" + v.replace("'", "''") + "'" if isinstance(v, str) else repr(int(v) if float(v).is_integer() else float(v))

    return re.sub(r"\$(\w+)", lit, sql)


def _rate_limit(user: str):
    now = time.time()
    for k in [k for k, d in _HITS.items() if not d or now - d[-1] > 60]:  # forget idle users (keeps the dict small)
        _HITS.pop(k, None)
    q = _HITS[user or "local"]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= S.NL2SQL_PER_MINUTE:
        raise PermissionError(f"too many questions - limit is {S.NL2SQL_PER_MINUTE} per minute")
    q.append(now)


class Engine:
    def __init__(self, llm, sem: semantic.Semantic | None = None, summarize: bool = True):
        self.llm, self.sem = llm, sem or semantic.load()
        self.summarize = summarize  # False when another agent writes the explanation (saves one AI call)
        self.schema = self.sem.schema()

    # ---------- public ----------
    def ask(self, question: str, tables: dict[str, pd.DataFrame], user: str = "", context: dict | None = None, builder=None) -> dict:
        """builder(extra_amounts) -> tables: used when the question names an exact amount that the tables do not hold yet."""
        self.builder = builder or getattr(tables, "rebuild", None)
        q = re.sub(r"[\x00-\x1f]+", " ", question or "").strip()
        if not q or len(q) > 600:
            raise ValueError("question must be 1-600 characters")
        _rate_limit(user)
        rid, t0 = uuid.uuid4().hex[:10], time.time()
        out = dict(
            request_id=rid,
            question=q,
            tier="refused",
            title="",
            sql="",
            columns=[],
            rows=[],
            truncated=False,
            answer="",
            engine="rules",
            note="",
            suggestions=[],
            used_llm=False,
            chart=None,
        )
        try:
            self._route(q, tables, out)
        except Exception as e:  # never leak a stack trace to the screen
            log.exception("nl2sql failed")
            out.update(tier="refused", answer="Something went wrong while answering. Please try again or rephrase.", note=f"{type(e).__name__}")
        if out["rows"] and out["tier"] in ("verified", "generated"):
            try:  # a chart from the result's shape (fixed rules, no AI code); never breaks the answer
                out["chart"] = charting.suggest(out["columns"], out["rows"], q, name_hint=str((out.get("params") or {}).get("bank") or ""))
            except Exception:
                log.exception("nl2sql chart failed")
        out["ms"] = int((time.time() - t0) * 1000)
        audit.record(
            id=rid,
            user=user or "local",
            question=q,
            tier=out["tier"],
            title=out["title"],
            sql=out["sql"],
            rows=len(out["rows"]),
            ms=out["ms"],
            llm=out["used_llm"],
            note=out["note"],
            **(context or {}),
        )
        return out

    # ---------- routing ----------
    def _route(self, q: str, tables, out):
        banks = sorted(set(tables["bank_rates"].bank.dropna()))
        found = P.extract(q, banks)
        tables = self._exact(tables, found.get("amount"), found.get("tenor"))  # exact amount / period asked: each bank's exact published rate for it
        pick, tie = self._match(q, found)
        llm_on = self.llm is not None and not getattr(self.llm, "is_offline", True)
        if pick and llm_on and SHAPE_WORDS.search(q):
            pick = None  # counts / averages / 'across' / thresholds: a keyword match is often the wrong shape - let the router decide
        if pick:
            try:
                return self._run_tool(pick, found, tables, out, "verified")
            except (SqlRejected, QueryFailed) as e:
                return out.update(
                    tier="clarify", answer=f"I could not run that: {e}. Please include what is missing, or pick one of these:", suggestions=self._suggestions()
                )
        if self.llm is not None and not getattr(self.llm, "is_offline", True):
            return self._llm_route(q, found, banks, tables, out)
        out.update(
            tier="clarify",
            answer=("I could not match that to a reviewed question. " if not tie else "That could mean several things. ")
            + "Please be more specific, for example pick one of these:",
            suggestions=self._suggestions(tie or None),
            note="AI engine is offline - only reviewed questions are available.",
        )
        return None

    def _match(self, q: str, found: dict):
        low, scored = q.lower(), []
        for vq in self.sem.queries.values():
            if any(n not in found for n in vq.needs):
                continue
            s = sum(len(t.split()) for t in vq.triggers if re.search(r"(?<![a-z0-9])" + re.escape(t) + (r"" if " " not in t and len(t) >= 3 else r"(?![a-z0-9])"), low))
            s *= vq.weight  # a phrase of several words is a stronger sign than one word
            if s and "bank" in vq.needs and "bank" in found:
                s += 1
            if s and "date" in vq.needs and "date" in found:
                s += 2  # a question that names a day belongs to the date-wise queries
            if s:
                scored.append((s, vq.id))
        scored.sort(key=lambda x: -x[0])
        if not scored:
            return None, []
        if len(scored) > 1 and scored[0][0] == scored[1][0]:
            return None, [i for s, i in scored if s == scored[0][0]]
        return scored[0][1], []

    def _exact(self, tables, amount=None, tenor=None):
        """The views with this exact amount and period added when they are not there yet (12 Cr, 365 days ...)."""
        build, scen = getattr(tables, "rebuild", None) or getattr(self, "builder", None), tables["scenarios"]  # from the CURRENT views: keeps what was added before
        more = [float(amount)] if amount and float(amount) not in set(scen.amount_cr) else []
        days = [int(tenor)] if tenor and int(tenor) not in set(scen.tenor_days) else []
        if not build or not (more or days):
            return tables
        return build(more, days) if days else build(more)

    def _suggestions(self, ids=None) -> list[str]:
        vqs = [self.sem.queries[i] for i in (ids or self.sem.queries)]
        return [v.title for v in vqs][:8]

    def _values(self, vq: semantic.VerifiedQuery, found: dict, supplied: dict | None = None) -> dict:
        want = set(re.findall(r"\$(\w+)", vq.sql))
        vals = {}
        for k in want:
            v = (supplied or {}).get(k, found.get(k, vq.params.get(k)))
            if k == "date_from" and not v:
                v = found.get("date")  # "since 3 Dec": that day against the latest snapshot
            if v is None and k in ("date", "date_from", "date_to"):
                v = ""  # filled from the stored snapshots below
            if v is None:
                raise SqlRejected(f"the question needs a value for '{k}'")
            if k in ("date", "date_from", "date_to"):
                v = self._snap_date(k, v, found, supplied, vals)
            if k in ("amount", "tenor", "n"):
                try:
                    v = float(v)
                except (TypeError, ValueError):
                    raise SqlRejected(f"'{k}' must be a number") from None
                if not 0 < v <= (50 if k == "n" else 10000 if k == "amount" else 3650):
                    raise SqlRejected(f"'{k}' is outside the allowed range")
                if k == "tenor" and k not in found and k not in (supplied or {}) and (band := band_of(v)):
                    v = float(band.at)  # no period in the question: the default period, read at its band's compare-at day like every screen
            vals[k] = v
        return vals

    def _snap_date(self, key, v, found, supplied, vals):
        """A stored snapshot day for a date the person asked about. No snapshot that exact day -> the latest one before it (said in the answer);
        nothing before it -> refused. Never a day that was not stored, never an invented rate."""
        days = list(getattr(self, "_dates", []))
        if len(days) < 1:
            raise SqlRejected("no earlier daily snapshots are stored yet, so a date-wise comparison is not possible")
        asked = str(v or "")
        if key == "date_to" and not asked:
            asked = days[-1]
        if key == "date" and not asked:
            asked = days[-1]
        if key == "date_from" and not asked:
            later = vals.get("date_to") or days[-1]
            before = [d for d in days if d < later]
            if not before:
                raise SqlRejected(f"only one daily snapshot is stored ({days[-1]}), so there is nothing earlier to compare with")
            asked = before[-1]
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", asked):
            raise SqlRejected(f"'{asked}' is not a date (use YYYY-MM-DD)")
        if asked in days:
            return asked
        earlier = [d for d in days if d < asked]
        if not earlier:
            raise SqlRejected(f"there is no stored snapshot on or before {asked}; stored days run from {days[0]} to {days[-1]}")
        self._date_notes.append(f"No snapshot was stored on {asked}; the latest one before it, {earlier[-1]}, is used.")
        return earlier[-1]

    def _run_tool(self, qid: str, found: dict, tables, out, tier, supplied=None):
        vq = self.sem.queries.get(qid)
        if not vq:
            raise SqlRejected("unknown reviewed query")
        self._dates, self._date_notes = list(getattr(tables, "dates", [])), []
        if "rate_history" in vq.sql or "$date" in vq.sql:
            need = 2 if ("$date_from" in vq.sql or "$date" not in vq.sql) else 1  # a trend or a change needs two days, one chosen day needs one
            if len(self._dates) < need:
                raise SqlRejected(
                    f"history needs at least {need} stored daily snapshot{'s' if need > 1 else ''}; "
                    + (f"only {len(self._dates)} stored ({self._dates[-1]})" if self._dates else "none are stored")
                    + " - history builds up as each day's refresh is approved"
                )
        vals = self._values(vq, found, supplied)
        if "rate_history" in vq.sql and hasattr(tables, "with_history"):
            tables = tables.with_history(float(vals.get("amount", 10)), int(vals.get("tenor", 365)))  # exact amount and tenor, from every stored snapshot
        else:
            tables = self._exact(tables, vals.get("amount"), vals.get("tenor"))  # defaulted or AI-supplied values: matched exactly too
        if "bank" in vals and vals["bank"] not in set(tables["bank_rates"].bank.dropna()):
            raise SqlRejected(f"'{vals['bank']}' is not a bank in this data set")
        checked = validator.check(_render(vq.sql, vals), self.schema)
        self._execute(checked.sql, tables, out)
        out.update(tier=tier, title=vq.title, sql=checked.sql, params=vals)
        used = {**found, **(supplied or {})}
        if "date" in used:
            used.setdefault("date_from", used["date"])  # "since 3 Dec": the person named the start day
        guessed = [f"{k} {vals[k]:g}" if isinstance(vals[k], float) else f"{k} {vals[k]}" for k in vals if k not in used and k != "n"]
        self._finish(out, tables)
        if self._date_notes:
            out["date_note"] = " ".join(dict.fromkeys(self._date_notes))
            out["answer"] = out["date_note"] + " " + out["answer"]
        if guessed:
            out["assumed"] = guessed
            out["answer"] = f"Assuming {', '.join(guessed)} (not stated in your question; amount in Rs crore, tenor in days). " + out["answer"]

    def _execute(self, sql, tables, out):
        r = sandbox.run(tables, sql)
        out.update(columns=r.columns, rows=r.rows, truncated=r.truncated, ms_query=r.ms)

    # ---------- language model ----------
    def _llm_route(self, q, found, banks, tables, out):
        def _params(sql):  # kept out of the f-string: backslashes there need Python 3.12+
            return ", ".join(re.findall(r"\$(\w+)", sql)) or "none"

        menu = "\n".join(f"- {v.id}: {v.title}; parameters: {_params(v.sql)}" for v in self.sem.queries.values())
        facts = f"Banks in the data: {', '.join(banks)}\nAmounts (Rs crore): {sorted(set(tables['scenarios'].amount_cr.dropna()))}\nValues read from the question: {json.dumps(found)}"
        msgs = [
            {"role": "system", "content": ROUTER},
            {"role": "user", "content": f"{self.sem.prompt_text()}\n\nREVIEWED QUERIES:\n{menu}\n\n{facts}\n\nQUESTION: {q}"},
        ]
        out["used_llm"] = True
        try:
            reply = extract_json(self.llm.chat(msgs, task="nl2sql", temperature=0)) or {}
        except Exception as e:
            out.update(
                tier="clarify",
                answer="The AI engine is not available right now. You can still use these reviewed questions:",
                suggestions=self._suggestions(),
                note=f"AI engine unavailable ({str(e)[:60]})",
                engine="rules",
            )
            return None
        act = str(reply.get("action", "")).lower()
        out["engine"] = "llm"
        if act == "clarify":
            return out.update(
                tier="clarify", answer=str(reply.get("question") or "Could you give the amount, tenor or bank?")[:300], suggestions=self._suggestions()
            )
        if act == "refuse" or act not in ("tool", "sql"):
            return out.update(
                tier="refused",
                answer=str(reply.get("reason") or "I can only answer questions about the FD rates in this data set.")[:300],
                suggestions=self._suggestions(),
            )
        if act == "tool":
            sup = reply.get("params") if isinstance(reply.get("params"), dict) else {}
            try:
                return self._run_tool(
                    str(reply.get("id")), found, tables, out, "verified", supplied={k: v for k, v in sup.items() if k in ("amount", "tenor", "bank", "n")}
                )
            except (SqlRejected, QueryFailed) as e:
                return out.update(tier="clarify", answer=f"I could not run that: {e}", suggestions=self._suggestions())
        if not S.NL2SQL_GENERATED_SQL:
            return out.update(
                tier="clarify",
                answer="That needs a custom query, which is switched off. Please pick a reviewed question:",
                suggestions=self._suggestions(),
                note="Generated SQL is off (NL2SQL_GENERATED_SQL=false).",
            )
        self._generated(q, str(reply.get("sql") or ""), msgs, tables, out)
        return None

    def _generated(self, q, sql, msgs, tables, out):
        last = ""
        for attempt in range(S.NL2SQL_REPAIR_TRIES + 1):
            try:
                checked = validator.check(sql, self.schema)
                self._execute(checked.sql, tables, out)
                out.update(tier="generated", title="Custom query written by the AI engine", sql=checked.sql, note="Review the SQL shown before relying on it.")
                return self._finish(out, tables)
            except (SqlRejected, QueryFailed) as e:
                last = str(e)
                if attempt >= S.NL2SQL_REPAIR_TRIES:
                    break
                try:
                    fix = (
                        extract_json(
                            self.llm.chat(
                                msgs
                                + [
                                    {"role": "assistant", "content": json.dumps(dict(action="sql", sql=sql))},
                                    {
                                        "role": "user",
                                        "content": f"That SQL was refused: {last}\nReturn the corrected JSON with action sql, using only the approved views and columns.",
                                    },
                                ],
                                task="repair",
                                temperature=0,
                            )
                        )
                        or {}
                    )
                    sql = str(fix.get("sql") or "")
                except Exception:
                    break
        out.update(
            tier="clarify",
            answer="I could not turn that into a safe query. Please rephrase, or pick a reviewed question:",
            suggestions=self._suggestions(),
            note=f"Refused: {last}"[:300],
        )
        return None

    # ---------- the sentence ----------
    def _finish(self, out, tables):
        rows, cols = out["rows"], out["columns"]
        if not rows:
            amts = ", ".join(f"{a:g}" for a in sorted(set(tables["scenarios"].amount_cr.dropna())))
            out["answer"] = f"No data matches this question. Amounts in this data set (Rs crore): {amts}."
            return
        facts = self._facts(cols, rows)
        out["answer"], out["engine"] = facts, "rules"  # becomes "llm" only if the AI sentence passes the figure check
        if not self.summarize:
            return
        if self.llm is None or getattr(self.llm, "is_offline", True):
            out["note"] = (out["note"] + " " if out["note"] else "") + "AI engine is offline - the summary is built directly from the rows."
            return
        data = json.dumps(dict(columns=cols, rows=rows[:30]), ensure_ascii=False, default=str, separators=(",", ":"))
        try:
            text = self.llm.chat(
                [
                    {"role": "system", "content": SUMMARY},
                    {"role": "user", "content": f"QUERY:\n{out.get('sql', '')}\n\nRESULT:\n{data}\n\nQUESTION: {out['question']}"},
                ],
                task="market_qa",
                temperature=0.1,
            ).strip()
            allowed = [data, out["question"], str(out.get("sql", ""))]
            bad = unverified_numbers(text, allowed)
            if bad:
                text = self.llm.chat(
                    [
                        {"role": "system", "content": "Rewrite the ANSWER so every number appears in RESULT. Remove each number in UNVERIFIED. Keep it short."},
                        {"role": "user", "content": f"ANSWER:\n{text}\n\nRESULT:\n{data}\n\nUNVERIFIED: {bad}"},
                    ],
                    task="repair",
                    temperature=0,
                ).strip()
                bad = unverified_numbers(text, allowed)
            if not bad and text:
                out.update(answer=text, engine="llm", used_llm=True)
            else:
                out["note"] = (
                    out["note"] + " " if out["note"] else ""
                ) + "The AI summary contained figures not in the rows, so the rows are summarised directly."
        except Exception:
            out["note"] = (out["note"] + " " if out["note"] else "") + "AI summary unavailable - summarised directly from the rows."

    @staticmethod
    def _facts(cols, rows) -> str:
        def cell(v):
            return "-" if v is None else f"{v:g}" if isinstance(v, float) else str(v)

        head = f"{len(rows)} row{'s' if len(rows) != 1 else ''}. "
        shown = [" , ".join(f"{c} {cell(v)}" for c, v in zip(cols, r)).replace(" ,", ",") for r in rows[:3]]
        return head + ("First: " if len(rows) == 1 else "Top rows: ") + " | ".join(shown) + "."
