"""Generation-eval adapter: `python -m eval.run --suite generation --pipeline eval.gen_pipeline:eval_reply`.

Each case runs in an isolated COPY of the app DB (so BA chunks are available) with the demo users freshly seeded.
setup.scenario: "17dec" -> demo_alex with the 10 Dec history; anything else -> a brand-new empty user.
"""
from __future__ import annotations

import shutil
import tempfile
import uuid
from datetime import date
from pathlib import Path

from app import auth, db, seed
from app.clock import Clock
from app.config import load_settings
from app.llm import LLM
from app.pipeline import Pipeline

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
        shutil.copy(src, dbp)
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
    pipe = Pipeline(settings, llm, clock, db_path=str(dbp), ba_search=ba_search)
    turn = pipe.handle_turn(conn, uid, case["user_message"], f"eval-{case['id']}")
    calls = conn.execute("SELECT llm_calls FROM agent_runs WHERE run_id=?", (turn.run_id,)).fetchone()
    conn.close()
    shutil.rmtree(tmp, ignore_errors=True)
    return {"route": turn.route, "segments": turn.segments, "reply_text": turn.reply_text,
            "nothing_found": bool(turn.debug.get("nothing_found")), "sources": turn.debug.get("sources", {}),
            "usage": {"llm_calls": calls["llm_calls"] if calls else 0},
            "date": date.fromisoformat(case["today"]).isoformat()}
