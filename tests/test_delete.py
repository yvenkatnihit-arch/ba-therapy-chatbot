"""Delete-my-data: rows gone, other users untouched, and no residue in the raw DB or WAL bytes (PLAN 4.4)."""
import json
import sqlite3
from datetime import date, datetime

import pytest

from app import auth, db, logs, privacy
from app.clock import Clock
from app.config import Settings
from app.llm import LLM, FakeBackend
from app.memory import sessions as S
from app.memory.facts import apply_fact_ops
from app.types import FactOp

SECRETS = ["zephyrquartz-diary-line", "mandrake-planting-fact", "obsidian-summary-text", "wombat_username_77",
           "quokka-assistant-reply"]
KEEP = "other-user-keeps-this-sentence"


class Fixed(Clock):
    def now(self):
        return datetime(2026, 12, 10, 10, 0, 0) + self._offset


@pytest.fixture()
def dbpath(tmp_path):
    return tmp_path / "del.db"


def build(dbpath):
    conn = db.connect(dbpath)
    db.init_schema(conn)
    clock = Fixed("2026-12-10")
    st = Settings(llm_fake=True, log_hmac_salt="salt")
    llm = LLM(st, backend=FakeBackend(lambda s, c, sch: "obsidian-summary-text was discussed"), clock=clock)
    victim = auth.create_user(conn, SECRETS[3], "victim-password")
    other = auth.create_user(conn, "other_user", "other-password")
    ids = {}
    for uid, texts in ((victim, [SECRETS[0], SECRETS[1]]), (other, [KEEP])):
        s = S.ensure_session(conn, uid, clock, st)
        for i, t in enumerate(texts):
            mid = S.save_user_message(conn, s.id, uid, t, f"{uid}-{i}", clock)
            vec = llm.embed([t], conn=conn)[0]
            S.attach_embedding(conn, mid, vec, "fake", user_id=uid)
            ids[(uid, i)] = mid
        S.save_assistant_message(conn, s.id, uid, SECRETS[4] if uid == victim else "other reply", clock,
                                 rendered_json=[{"text": SECRETS[4], "labels": []}] if uid == victim else None,
                                 route="coaching", run_id=f"run-{uid}")
        conn.execute("INSERT INTO agent_runs(run_id,user_id,session_id,started_at) VALUES(?,?,?,?)",
                     (f"run-{uid}", uid, s.id, "2026-12-10T10:00:00"))
    apply_fact_ops(conn, victim, [FactOp(op="new", fact_type="value", value_text=SECRETS[1])],
                   today=date(2026, 12, 10), reported_at=datetime(2026, 12, 10, 10), source_message_id=ids[(victim, 1)])
    apply_fact_ops(conn, other, [FactOp(op="new", fact_type="value", value_text="gardening")],
                   today=date(2026, 12, 10), reported_at=datetime(2026, 12, 10, 10))
    S.ensure_session(conn, victim, clock, st, force_new=True)
    old = conn.execute("SELECT id FROM sessions WHERE user_id=? ORDER BY id LIMIT 1", (victim,)).fetchone()[0]
    assert S.summarise_session(conn, llm, old) == "done"
    llm.generate(step="analyzer", tier="small", contents="x", conn=conn, run_id=f"run-{victim}", user_id=victim)
    return conn, clock, victim, other


def raw_bytes(dbpath):
    out = b""
    for suffix in ("", "-wal"):
        p = type(dbpath)(str(dbpath) + suffix)
        if p.exists():
            out += p.read_bytes()
    return out


def test_delete_removes_everything_and_leaves_no_residue(dbpath):
    conn, clock, victim, other = build(dbpath)
    blob = raw_bytes(dbpath)
    assert all(s.encode() in blob for s in SECRETS), "precondition: the secrets are really in the DB/WAL"
    n_cache_other = conn.execute("SELECT count(*) FROM embed_cache WHERE text_hash=?", (S.text_hash(KEEP),)).fetchone()[0]

    counts = privacy.delete_user_data(conn, victim, clock, "salt")
    assert counts["messages"] == 3 and counts["facts"] == 1 and counts["users"] == 1

    for table in ("messages", "facts", "sessions", "agent_runs", "llm_calls"):
        assert conn.execute(f"SELECT count(*) FROM {table} WHERE user_id=?", (victim,)).fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM users WHERE id=?", (victim,)).fetchone()[0] == 0
    for t in SECRETS[:2]:
        assert conn.execute("SELECT count(*) FROM embed_cache WHERE text_hash=?", (S.text_hash(t),)).fetchone()[0] == 0
    audit = conn.execute("SELECT user_hash, action, detail FROM audit_log").fetchall()
    assert len(audit) == 1 and audit[0]["action"] == "delete_user_data"
    assert audit[0]["user_hash"] == logs.hash_id(victim) or len(audit[0]["user_hash"]) == 12
    assert not any(s in json.dumps(dict(audit[0])) for s in SECRETS)

    # the other user is untouched
    assert conn.execute("SELECT count(*) FROM messages WHERE user_id=?", (other,)).fetchone()[0] == 2
    assert conn.execute("SELECT count(*) FROM facts WHERE user_id=?", (other,)).fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM embed_cache WHERE text_hash=?", (S.text_hash(KEEP),)).fetchone()[0] == n_cache_other

    conn.close()
    blob = raw_bytes(dbpath)
    for s in SECRETS:
        assert s.encode() not in blob, f"residue found: {s}"
    assert KEEP.encode() in blob                                    # control: other users' data is still there


def test_wal_is_truncated_after_delete(dbpath):
    conn, clock, victim, _ = build(dbpath)
    privacy.delete_user_data(conn, victim, clock, "salt")
    wal = type(dbpath)(str(dbpath) + "-wal")
    assert not wal.exists() or wal.stat().st_size == 0
    conn.close()


def test_delete_is_atomic_on_failure(dbpath):
    conn, clock, victim, _ = build(dbpath)
    conn.execute("CREATE TRIGGER boom BEFORE DELETE ON users BEGIN SELECT RAISE(ABORT,'nope'); END")
    with pytest.raises(sqlite3.DatabaseError):
        privacy.delete_user_data(conn, victim, clock, "salt")
    assert conn.execute("SELECT count(*) FROM messages WHERE user_id=?", (victim,)).fetchone()[0] == 3
    assert conn.execute("SELECT count(*) FROM audit_log").fetchone()[0] == 0
    conn.close()


def test_delete_unknown_user_is_harmless(dbpath):
    conn, clock, victim, other = build(dbpath)
    counts = privacy.delete_user_data(conn, 9999, clock, "salt")
    assert counts["users"] == 0 and counts["messages"] == 0
    assert conn.execute("SELECT count(*) FROM messages").fetchone()[0] > 0
    conn.close()


def test_export_contains_history_and_no_embeddings_or_hash(dbpath):
    conn, clock, victim, other = build(dbpath)
    data = privacy.export_user(conn, victim)
    text = json.dumps(data)
    assert data["user"]["username"] == SECRETS[3] and "password" not in text and "embedding" not in text
    assert len(data["messages"]) == 3 and len(data["sessions"]) == 2 and len(data["facts"]) == 1
    assert data["messages"][-1]["rendered"] == [{"text": SECRETS[4], "labels": []}]
    assert KEEP not in text                                          # nothing from other users
    assert privacy.export_user(conn, 9999) == {}
    conn.close()
