"""Generation-eval adapter: `python -m eval.run --suite generation --pipeline eval.gen_pipeline:eval_reply`.

Each case runs in an isolated COPY of the app DB (so BA chunks are available) with the demo users freshly seeded.
Seeded states (case["setup"]):
  scenario: "17dec"  demo_alex with his 10 Dec history (planned 15-minute walk Mon 14 Dec, mood 4/10, "tired" message)
  history: [...]     a brand-new user with extra synthetic sessions in the data/seed/demo.json shape
                     ({date, time, messages: [{role, text, fact_ops?}]}); fact ops may change an earlier slot
  (neither)          a brand-new user with no history
Chat sources get a stable ref `seed:<session date>:<message index>` (e.g. seed:2026-12-10:0 = the "tired" message)
instead of the database id, so gold labels survive re-seeding.
"""
from __future__ import annotations

import shutil
import tempfile
import uuid
from datetime import date
from pathlib import Path

from app import auth, db, seed, vectorstore
from app.clock import Clock
from app.config import load_settings
from app.llm import LLM
from app.pipeline import Pipeline
from app.seed import _At, load_vectors, seed_sessions

_STATE: dict = {}


def _llm(settings) -> LLM:
    # the eval harness swaps in the cached backend by patching this hook (set_llm); default is the live one
    return _STATE.get("llm") or LLM(settings)


def set_llm(llm: LLM) -> None:
    _STATE["llm"] = llm


def eval_reply(case: dict, *, ba_search=None, base_db: Path | None = None) -> dict:
    settings = load_settings()
    src = Path(base_db) if base_db else settings.path(settings.sqlite_path)
    tmp = Path(tempfile.mkdtemp(prefix="gen_eval_"))
    dbp = tmp / "case.db"
    if src.exists():
        vectorstore.copy_database(src, dbp)        # the SQLite file and its Chroma folder
    conn = db.connect(dbp)
    db.init_schema(conn)
    clock = Clock(case["today"])
    llm = _llm(settings)
    seed.seed_demo(conn, llm, "fixture", Clock("2026-12-10"))
    scenario = (case.get("setup") or {}).get("scenario")
    if scenario == "17dec":
        uid = conn.execute("SELECT id FROM users WHERE username='demo_alex'").fetchone()["id"]
    else:
        uid = auth.create_user(conn, f"eval_{uuid.uuid4().hex[:8]}", "Eval#Pass12345", "IN")
        history = (case.get("setup") or {}).get("history")
        if history:
            seed_sessions(conn, uid, history, llm, load_vectors(), _At())
    pipe = Pipeline(settings, llm, clock, db_path=str(dbp), ba_search=ba_search)
    turn = pipe.handle_turn(conn, uid, case["user_message"], f"eval-{case['id']}")
    run = conn.execute("SELECT llm_calls, embed_calls, tokens_in, tokens_out, tokens_thinking, tokens_cached, "
                       "est_cost_usd, latency_ms FROM agent_runs WHERE run_id=?", (turn.run_id,)).fetchone()
    sources = {k: dict(v) for k, v in turn.debug.get("sources", {}).items()}
    for v in sources.values():
        if v["kind"] == "chat":
            v["ref"] = _stable_chat_ref(conn, int(v["ref"]), v["ref"])
    conn.close()
    vectorstore.close_paths(dbp)                    # release this case's Chroma files (open handles pile up otherwise)
    shutil.rmtree(tmp, ignore_errors=True)
    usage = {k: run[k] for k in run.keys()} if run else {"llm_calls": 0}
    return {"route": turn.route, "segments": turn.segments, "reply_text": turn.reply_text,
            "nothing_found": bool(turn.debug.get("nothing_found")), "sources": sources, "usage": usage,
            "date": date.fromisoformat(case["today"]).isoformat()}


def _stable_chat_ref(conn, message_id: int, fallback: str) -> str:
    """`seed-<uid>-<date>-<i>` client turn ids (set by the seeder) become `seed:<date>:<i>`."""
    row = conn.execute("SELECT client_turn_id FROM messages WHERE id=?", (message_id,)).fetchone()
    parts = (row["client_turn_id"] or "").split("-") if row else []
    if len(parts) == 6 and parts[0] == "seed":          # seed-<uid>-<YYYY>-<MM>-<DD>-<i>
        return f"seed:{parts[2]}-{parts[3]}-{parts[4]}:{parts[5]}"
    return fallback
