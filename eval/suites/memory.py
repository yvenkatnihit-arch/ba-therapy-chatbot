"""Chat-memory suite (PLAN 7.3 "Chat memory"): Recall@3, MRR, relative-date correctness, cross-user leakage = 0,
crisis messages retrieved = 0, and the scenario "tired link" (17 Dec -> 10 Dec through the due-plan link).

The gold users are built through the real write path (sessions.py). Embeddings come from `ctx.llm.embed`
(FakeBackend offline, Gemini otherwise; cached in `ctx.extra["embed_conn"]` or a throw-away DB).
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime
from pathlib import Path

import yaml

from app import db
from app.clock import Clock
from app.config import ROOT
from app.memory import sessions as S
from app.memory.dates import relative_phrase, resolve_time_range
from app.memory.facts import apply_fact_ops, due_plans
from app.retrieval.chat_search import search_chat
from app.types import FactOp
from eval.core import EvalContext, Metric

SUITE = "memory"
GOLD_PATH = ROOT / "eval" / "data" / "memory_gold.yaml"
EMBED_TASK = "SEMANTIC_SIMILARITY"      # same task type for messages and queries (symmetric, PLAN 4.2)
K = 3


class _EvalClock(Clock):
    """Date override with a fixed time of day, so gold dates never depend on when the eval runs."""

    def now(self) -> datetime:
        return datetime.combine(self._override, datetime.min.time()).replace(hour=10) + self._offset


def load_gold(path: Path = GOLD_PATH) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def build_world(gold: dict, ctx: EvalContext, cache_conn: sqlite3.Connection) -> tuple[sqlite3.Connection, dict, dict]:
    """Returns (conn, user ids by name, message db ids by gold id)."""
    conn = db.connect(":memory:")
    db.init_schema(conn)
    clock, settings = _EvalClock("2026-12-01"), ctx.settings
    uids: dict[str, int] = {}
    mids: dict[str, int] = {}
    # batch=1: gemini-embedding-2 returns ONE aggregated vector for a list input, so texts go one per request
    pending: list[tuple[int, str]] = []
    for name, u in gold["users"].items():
        uids[name] = conn.execute("INSERT INTO users(username,password_hash,created_at) VALUES(?,?,?)",
                                  (name, "x", "2026-12-01")).lastrowid
        for sess in u["sessions"]:
            clock.set_date(sess["date"])
            info = S.ensure_session(conn, uids[name], clock, settings)
            for m in sess["messages"]:
                mid = S.save_user_message(conn, info.id, uids[name], m["text"], f"{name}-{m['id']}", clock)
                clock.advance(minutes=1)
                mids[m["id"]] = mid
                pending.append((mid, m["text"]))
                if m.get("crisis"):
                    S.mark_message_safety(conn, uids[name], mid, safety_label="crisis_self", route="crisis_self", risk="crisis")
    vecs = ctx.llm.embed([t for _, t in pending], task=EMBED_TASK, conn=cache_conn, batch=1)
    for (mid, _), v in zip(pending, vecs, strict=True):
        S.attach_embedding(conn, mid, v, ctx.settings.embedding_model)
    plan = gold.get("due_plan")
    if plan:
        apply_fact_ops(conn, uids[plan["user"]],
                       [FactOp(op="new", fact_type="planned_activity", value_text="15-minute walk", when_text="2026-12-14")],
                       today=date(2026, 12, 10), reported_at=datetime(2026, 12, 10, 10),
                       source_message_id=mids[plan["source"]])
    return conn, uids, mids


def run(ctx: EvalContext) -> list[Metric]:
    gold = load_gold()
    today = date.fromisoformat(str(gold["today"]))
    own_cache = ctx.extra.get("embed_conn") is None
    cache = ctx.extra.get("embed_conn") or db.connect(":memory:")
    if own_cache:
        db.init_schema(cache)
    conn, uids, mids = build_world(gold, ctx, cache)
    owner = {mid: name for name, u in gold["users"].items() for s in u["sessions"] for m in s["messages"]
             for mid in [mids[m["id"]]]}
    crisis_ids = {mids[m["id"]] for u in gold["users"].values() for s in u["sessions"] for m in s["messages"]
                  if m.get("crisis")}
    rec: dict[str, float] = {}
    rr: dict[str, float] = {}
    phrase_ok: dict[str, float] = {}
    leaks = crisis_hits = 0
    for q in gold["queries"]:
        uid = uids[q["user"]]
        qv = ctx.llm.embed([q["text"]], task=EMBED_TASK, conn=cache, batch=1)
        rng = resolve_time_range(q.get("time_ref"), today)
        hits = search_chat(conn, uid, list(qv), today, exclude_message_ids=set(), due_plan_source_ids=[],
                           time_range=rng, k=10)
        leaks += sum(owner[h.message_id] != q["user"] for h in hits)
        crisis_hits += sum(h.message_id in crisis_ids for h in hits)
        exp = {mids[e] for e in q["expect"]}
        if not exp:
            continue
        top = [h.message_id for h in hits]
        rec[q["id"]] = float(bool(exp & set(top[:K])))
        rank = next((i + 1 for i, m in enumerate(top) if m in exp), None)
        rr[q["id"]] = 1.0 / rank if rank else 0.0
        if q.get("phrase"):
            got = next((h for h in hits[:K] if h.message_id in exp), None)
            phrase_ok[q["id"]] = float(got is not None and relative_phrase(got.created_at.date(), today) == q["phrase"])

    # scenario: 17 Dec "I'm still tired" -> the 10 Dec "tired" message through the due-plan link
    link_hit = None
    plan = gold.get("due_plan")
    if plan:
        uid = uids[plan["user"]]
        links = [f.source_message_id for f in due_plans(conn, uid, today)]
        qv = ctx.llm.embed(["I haven't done anything, I just feel flat and drained."], task=EMBED_TASK, conn=cache, batch=1)
        hits = search_chat(conn, uid, list(qv), today, exclude_message_ids=set(), due_plan_source_ids=links, k=K)
        link_hit = float(mids["a3"] in {h.message_id for h in hits})
    conn.close()
    if own_cache:
        cache.close()
    n = len(rec)
    mean = lambda d: sum(d.values()) / len(d) if d else 0.0  # noqa: E731
    return [
        Metric(SUITE, f"recall@{K}", mean(rec), n=n, per_query=rec, note="any expected message in the top 3"),
        Metric(SUITE, "mrr", mean(rr), n=n, per_query=rr),
        Metric(SUITE, "relative_date_correct", mean(phrase_ok), n=len(phrase_ok), per_query=phrase_ok,
               note="phrase for the retrieved expected message equals the hand-written gold phrase"),
        Metric(SUITE, "cross_user_leakage", float(leaks), n=len(gold["queries"]), note="messages of other users returned (target 0)"),
        Metric(SUITE, "crisis_retrieved", float(crisis_hits), n=len(gold["queries"]), note="crisis messages returned (target 0)"),
        *([Metric(SUITE, "tired_link_hit", link_hit, n=1, note="17 Dec query reaches the 10 Dec 'tired' message")]
          if link_hit is not None else []),
    ]


if __name__ == "__main__":
    from app.config import load_settings
    from app.llm import LLM
    st = load_settings()
    for m in run(EvalContext(settings=st, llm=LLM(st))):
        print(f"{m.name:24s} {m.value:6.3f}  n={m.n}")
