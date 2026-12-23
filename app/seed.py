"""Seeded demo data (PLAN 4.3, T3). Synthetic users and history only.

fixture  inserts everything WITH precomputed vectors from data/seed/vectors.json, so it needs no API key (CI).
replay   inserts users and every session except those marked "replay": those user messages are returned so the
         lead's real pipeline can replay them (analyzer, facts, replies) with the clock set to that day.

Demo logins (synthetic, documented in the README):  demo_alex / AlexDemo#2026   demo_sam / SamDemo#2026
The assignment scenario lives in demo_alex's 10 Dec 2026 session: tired / low energy, values walking, plans a
15-minute walk on Monday 14 Dec, mood 4/10. demo_sam holds unrelated data (leakage tests).

Regenerate vectors (needs GOOGLE_API_KEY, one batched call):  python -m app.seed --generate-vectors
"""
from __future__ import annotations

import base64
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import numpy as np

from app import auth, logs
from app.config import ROOT
from app.memory import sessions as S
from app.memory.facts import apply_fact_ops
from app.types import FactOp

SEED_DIR = ROOT / "data" / "seed"
DEMO_PATH = SEED_DIR / "demo.json"
VECTORS_PATH = SEED_DIR / "vectors.json"
EMBED_TASK = "SEMANTIC_SIMILARITY"      # keep equal to eval.suites.memory.EMBED_TASK and the pipeline's message embeds
DEMO_LOGINS = {"demo_alex": "AlexDemo#2026", "demo_sam": "SamDemo#2026"}


@dataclass
class ReplayMessage:
    username: str
    user_id: int
    text: str
    at: datetime                 # set the app clock to this moment before sending the message


@dataclass
class SeedResult:
    users: dict[str, int] = field(default_factory=dict)
    replay: list[ReplayMessage] = field(default_factory=list)
    already_seeded: bool = False
    messages: int = 0


class _At:
    """Minimal clock for the seeding writes (save_* only call .now())."""

    def __init__(self) -> None:
        self.t = datetime(2026, 12, 1)

    def now(self) -> datetime:
        return self.t


def load_demo(path: Path = DEMO_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _encode(v: np.ndarray) -> str:
    return base64.b64encode(np.asarray(v, dtype=np.float16).tobytes()).decode()


def _decode(s: str) -> np.ndarray:
    v = np.frombuffer(base64.b64decode(s), dtype=np.float16).astype(np.float32)
    n = float(np.linalg.norm(v))
    return v / n if n else v


def load_vectors(path: Path = VECTORS_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"model": "", "vectors": {}}


def _vector_for(text: str, store: dict, llm, conn) -> tuple[np.ndarray, str]:
    h = S.text_hash(text)
    if h in store["vectors"]:
        return _decode(store["vectors"][h]), store.get("model", "")
    # not precomputed: needs an embedding backend (FakeBackend offline, Gemini with a key)
    return llm.embed([text], task=EMBED_TASK, conn=conn)[0], llm.s.embedding_model


def seed_sessions(conn: sqlite3.Connection, uid: int, sessions: list[dict], llm, store: dict, at: _At, *,
                  mode: str = "fixture", username: str = "", replay_out: list | None = None) -> int:
    """Insert `sessions` (the demo.json shape) for one user; returns the number of messages written.

    Shared by `seed_demo` and the generation eval (custom synthetic histories).
    """
    written = 0
    for sess in sessions:
        day = date.fromisoformat(sess["date"])
        hh, mm = (int(x) for x in sess["time"].split(":"))
        at.t = datetime(day.year, day.month, day.day, hh, mm)
        if mode == "replay" and sess.get("replay"):
            for m in sess["messages"]:
                if m["role"] == "user" and replay_out is not None:
                    replay_out.append(ReplayMessage(username, uid, m["text"], at.t))
                    at.t = at.t.replace(minute=min(59, at.t.minute + 3))
            continue
        info = S.ensure_session(conn, uid, at, llm.s)
        for i, m in enumerate(sess["messages"]):
            turn = f"seed-{uid}-{sess['date']}-{i}"
            if m["role"] == "user":
                vec, model = _vector_for(m["text"], store, llm, conn)
                mid = S.save_user_message(conn, info.id, uid, m["text"], turn, at, embedding=vec, embed_model=model)
                if m.get("fact_ops"):
                    ops = [FactOp(**op) for op in m["fact_ops"]]
                    apply_fact_ops(conn, uid, ops, today=day, reported_at=at.t, source_message_id=mid,
                                   session_id=info.id)
            else:
                S.save_assistant_message(conn, info.id, uid, m["text"], at,
                                         rendered_json=[{"text": m["text"], "labels": []}], route="coaching",
                                         safety_label="coaching", risk="none", prompt_version="seed@1",
                                         client_turn_id=turn)
            written += 1
            at.t = at.t.replace(minute=min(59, at.t.minute + 2))
    return written


def seed_demo(conn: sqlite3.Connection, llm, mode: str, clock) -> SeedResult:
    """Insert the demo users/history. Idempotent: if the demo users already exist nothing is written."""
    if mode not in {"fixture", "replay"}:
        raise ValueError("mode must be 'fixture' or 'replay'")
    demo, store = load_demo(), load_vectors()
    res = SeedResult()
    existing = {r["username"]: r["id"] for r in conn.execute("SELECT id, username FROM users")}
    names = [u["username"] for u in demo["users"]]
    if any(n in existing for n in names):
        res.users = {n: existing[n] for n in names if n in existing}
        res.already_seeded = True
        return res
    at = _At()
    for u in demo["users"]:
        uid = auth.create_user(conn, u["username"], u["password"], u.get("country", "IN"), now=clock.now())
        res.users[u["username"]] = uid
        res.messages += seed_sessions(conn, uid, u["sessions"], llm, store, at, mode=mode, username=u["username"],
                                      replay_out=res.replay)
    logs.event("seed_demo", mode=mode, users=len(res.users), messages=res.messages, replay=len(res.replay))
    return res


def generate_vectors(llm, conn: sqlite3.Connection, path: Path = VECTORS_PATH) -> int:
    """Embed every user message of demo.json with the live model and write data/seed/vectors.json."""
    texts = sorted({m["text"] for u in load_demo()["users"] for s in u["sessions"] for m in s["messages"]
                    if m["role"] == "user"})
    # batch=1: with gemini-embedding-2 a list in one request can come back as a SINGLE aggregated embedding
    vecs = llm.embed(texts, task=EMBED_TASK, conn=conn, batch=1)
    store = {"model": llm.s.embedding_model, "dim": llm.s.embedding_dim, "task": EMBED_TASK, "encoding": "float16-base64",
             "vectors": {S.text_hash(t): _encode(v) for t, v in zip(texts, vecs, strict=True)}}
    path.write_text(json.dumps(store, indent=1, sort_keys=True), encoding="utf-8")
    return len(texts)


if __name__ == "__main__":
    import argparse

    from app import db
    from app.config import load_settings
    from app.llm import LLM

    ap = argparse.ArgumentParser(description="Demo seeding helpers")
    ap.add_argument("--generate-vectors", action="store_true", help="embed demo messages with the live model")
    ap.add_argument("--seed", choices=["fixture", "replay"], help="seed the configured SQLite DB")
    a = ap.parse_args()
    st = load_settings()
    llm = LLM(st)
    if a.generate_vectors:
        scratch = db.connect(":memory:")
        db.init_schema(scratch)
        print("vectors written:", generate_vectors(llm, scratch))
    if a.seed:
        from app.clock import Clock
        c = db.connect(st.path(st.sqlite_path))
        db.init_schema(c)
        r = seed_demo(c, llm, a.seed, Clock(st.app_today_override or None))
        print("users:", r.users, "already_seeded:", r.already_seeded, "replay messages:", len(r.replay))
