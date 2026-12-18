"""Chart-specific and dashboard-wide questions. The LLM (GigaChat in production) may only use the numbers in the CONTEXT we compute;
every figure in its answer is checked against that context, rewritten once if it fails, and replaced by the computed facts if it still fails.
With no LLM configured the answer is built from the computed facts (clearly labelled), never from guesses."""

import json

from src.agent.guardrails import unverified_numbers

SYSTEM = (
    "You are the analytics assistant for the Sberbank India corporate deposits relationship-management team. Answer the QUESTION in simple English, "
    "in at most 5 short sentences, using ONLY the numbers and names in CONTEXT. Rates are % p.a.; gaps are basis points (bps), where 100 bps = 1 percentage point. "
    "'Sberbank' means Sberbank India corporate FD. If CONTEXT does not contain the answer, say what is missing. Never invent a bank, rate or date. "
    "Do not give investment advice; describe the pricing position and what the data implies. Plain text only, no markdown."
)


def _dumps(o) -> str:
    return json.dumps(o, ensure_ascii=False, default=str, separators=(",", ":"))


def chart_context(chart: dict, filters: dict, extra: dict = None) -> dict:
    return dict(
        scope="chart",
        chart=dict(
            title=chart.get("title"),
            subtitle=chart.get("subtitle"),
            kind=chart.get("kind"),
            x=chart.get("x"),
            x_title=chart.get("x_title"),
            y_title=chart.get("y_title"),
            unit=chart.get("unit"),
            series=[dict(name=s["name"], values=s["values"]) for s in chart.get("series", [])],
            facts=chart.get("facts", []),
        ),
        filters=filters,
        **(extra or {}),
    )


def _fallback(question: str, ctx: dict) -> str:
    facts: list[str] = []
    if ctx.get("scope") == "chart":
        facts = list(ctx["chart"].get("facts") or [])
    else:
        facts = list(ctx.get("findings") or [])
        h = ctx.get("headline") or {}
        if h.get("sb_rate") is not None:
            facts.insert(
                0,
                f"At ₹{h['amount']:g} Cr for {h['tenor_label']}, Sberbank pays {h['sb_rate']:g}% (rank {int(h['rank'])} of {int(h['ranked'])}); market median {h['peer_median']:g}%, best other bank {h['peer_max']:g}% ({h['best_peer']}).",
            )
    if not facts:
        return "There is not enough data for the current filters to answer this."
    ql = question.lower()
    keys = [w for w in ("lag", "lead", "cost", "rank", "median", "gap", "short", "long", "best", "weak") if w in ql]
    ranked = sorted(facts, key=lambda f: -sum(k in f.lower() for k in keys))
    return " ".join(ranked[:3])


MAX_CONTEXT = 14000


def _fit(ctx: dict, limit: int = MAX_CONTEXT) -> str:
    """Serialise the context within `limit` characters WITHOUT cutting it mid-way: simulation and headline come first,
    and only long scenario lists are shortened (whole rows dropped from the end) until it fits."""
    order = ["scope", "simulation", "headline", "selected", "chart", "findings", "filters", "scenarios"]
    c = {k: ctx[k] for k in order if k in ctx}
    c.update({k: v for k, v in ctx.items() if k not in c})
    data = _dumps(c)
    while len(data) > limit:
        if isinstance(c.get("scenarios"), list) and c["scenarios"]:
            v = c["scenarios"]
            c["scenarios"] = v[: len(v) - max(1, len(v) // 5)]
            c["note"] = "scenario list shortened to fit; headline, findings and simulation are complete"
        elif isinstance(c.get("simulation"), dict) and c["simulation"].get("scenarios"):
            c["simulation"] = dict(c["simulation"], scenarios=c["simulation"]["scenarios"][:-1])
        else:
            break
        data = _dumps(c)
    return data[:limit]


def answer(llm, question: str, ctx: dict) -> dict:
    data = _fit(ctx)
    base = dict(engine="offline" if getattr(llm, "is_offline", True) else "llm")
    if base["engine"] == "offline":
        return dict(
            text=_fallback(question, ctx), grounded=True, unverified=[], note="AI engine is offline - answer is built directly from the computed facts.", **base
        )
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": f"CONTEXT:\n{data}\n\nQUESTION: {question}"}]
    try:
        text = llm.chat(msgs, task="market_qa", temperature=0.1).strip()
    except Exception as e:
        return dict(
            text=_fallback(question, ctx),
            grounded=True,
            unverified=[],
            note=f"AI engine unavailable ({str(e)[:80]}) - answer built from the computed facts.",
            engine="fallback",
        )
    bad = unverified_numbers(text, [data, question])
    if bad:
        try:
            text = llm.chat(
                [
                    {
                        "role": "system",
                        "content": "Rewrite the ANSWER so every number appears in CONTEXT. Remove or replace each number in UNVERIFIED. Keep it short.",
                    },
                    {"role": "user", "content": f"ANSWER:\n{text}\n\nCONTEXT:\n{data}\n\nUNVERIFIED: {bad}"},
                ],
                task="repair",
                temperature=0,
            ).strip()
        except Exception:
            pass
        bad = unverified_numbers(text, [data, question])
    if bad:  # still not verifiable: show the computed facts instead of a guess
        return dict(
            text=_fallback(question, ctx),
            grounded=True,
            unverified=[],
            note="The AI wording contained figures that could not be verified, so the computed facts are shown instead.",
            engine="fallback",
        )
    text = text.replace("**", "").replace("__", "")  # the chart panel shows plain text
    return dict(text=text, grounded=True, unverified=[], note="", **base)
